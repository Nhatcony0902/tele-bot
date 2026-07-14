# Phase 6c — `/medications`, `med:delete:` callback, `/editmed` handlers

**File owned:** `bot/handlers/medications.py` (replace the stub docstring entirely).

## Module skeleton

```python
"""`/medications` list + `/editmed` edit + delete-callback (Phase 6).

Lets a user list their active (confirmed-prescription) medications, edit a medication's dosage
text or one dose time (rescheduling the APScheduler job), and deactivate (soft-delete) a
medication via an inline button. Mirrors the ownership-check pattern of confirm.py/dose_log.py
(neutral not-available message on both not-found AND ownership mismatch) because both /editmed
and the med: callback carry a caller-suppliable foreign id -- unlike /stats, which carries none.

Non-goals (enforced): no hard delete (plan D1: soft-delete only, avoids the DoseLog FK integrity
risk), no add-medication flow (that's the vision-extraction path), no rename/add/remove of dose
times (only editing an EXISTING dose time's time_of_day), no conversation-state edit UI (plan D2:
command-args only, mirrors stats.py's arg-parsing style).
"""

import logging
from datetime import time as time_

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.db.repository import (
    deactivate_medication,
    get_active_medications_for_user,
    get_medication_with_owner,
    get_or_create_user,
    update_dose_time,
    update_medication_dosage,
)
from bot.db.session import AsyncSessionLocal
from bot.services.scheduler_service import cancel_medication_reminders, schedule_medication_reminders

logger = logging.getLogger(__name__)

# --- callback_data wire format (SSOT). Telegram caps callback_data at 64 bytes. ---
_CB_PREFIX = "med"
_ACTION_DELETE = "delete"
# format: f"{_CB_PREFIX}:{_ACTION_DELETE}:{medication_id}"  e.g. "med:delete:5"

_NOT_AVAILABLE = "This medication isn't available."  # not-found, ownership mismatch, AND not-confirmed/inactive (neutral, no oracle)
_DELETED_MARKER = "🗑️ Removed"
_ERROR = "Something went wrong. Please try again."
_NO_MEDS = "You have no active medications."
_EDIT_USAGE = (
    "Usage:\n"
    "/editmed <id> dosage <text>\n"
    "/editmed <id> time <dose_time_id> <HH:MM>"
)
```

## `build_delete_keyboard` + list formatter

```python
def build_delete_keyboard(medication_id: int) -> InlineKeyboardMarkup:
    """Single "🗑️ Delete" inline button for one /medications list item. callback_data carries
    the medication_id so the CallbackQueryHandler can route it."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🗑️ Delete", callback_data=f"{_CB_PREFIX}:{_ACTION_DELETE}:{medication_id}"),
    ]])


def _format_medication(medication) -> str:
    """Render one medication's id, name, dosage, meal relation, and dose times (each tagged with
    its DoseTime id, needed by /editmed's `time <dose_time_id>` argument)."""
    lines = [f"#{medication.id} {medication.name}"]
    if medication.dosage:
        lines.append(f"  Dosage: {medication.dosage}")
    if medication.meal_relation:
        lines.append(f"  {medication.meal_relation}")
    sorted_times = sorted(medication.dose_times, key=lambda dt: dt.time_of_day)
    times = ", ".join(f"[{dt.id}] {dt.time_of_day.strftime('%H:%M')}" for dt in sorted_times)
    lines.append(f"  Times: {times}" if times else "  Times: (none)")
    return "\n".join(lines)
```

## `/medications` command

```python
async def medications(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle `/medications`: list the caller's active, confirmed-prescription medications, one
    reply per medication with a Delete button each. Replies `_NO_MEDS` if the list is empty."""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, update.effective_chat.id)
        meds = await get_active_medications_for_user(session, user.id)

    if not meds:
        await update.message.reply_text(_NO_MEDS)
        return

    for medication in meds:
        await update.message.reply_text(
            _format_medication(medication),
            reply_markup=build_delete_keyboard(medication.id),
        )
```

## `_safe_edit` (identical shape to confirm.py/dose_log.py)

```python
async def _safe_edit(query, text: str) -> None:
    try:
        await query.edit_message_text(text)  # no reply_markup => keyboard gone
    except BadRequest as exc:
        logger.warning("edit_message_text failed (%s); state change already applied", exc)


def _is_manageable(medication) -> bool:
    """True iff this medication may be listed/edited/deleted right now: is_active AND its
    prescription is confirmed (plan R3 -- is_active alone is true before Confirm/Discard too)."""
    return bool(
        medication.is_active
        and medication.prescription is not None
        and medication.prescription.status == "confirmed"
    )
```

## `med:delete:` callback

```python
async def handle_medication_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Route a Delete tap on a /medications list item. Never raises out of the handler.

    Flow: parse callback_data -> load medication (eager owner/prescription/dose_times) ->
    not-found / ownership mismatch / not-manageable (D2-neutral, no oracle) -> cancel scheduler
    jobs -> soft-delete -> edit the message (keyboard removed) + answer."""
    query = update.callback_query
    try:
        prefix, action, raw_id = query.data.split(":")
        medication_id = int(raw_id)
    except (ValueError, AttributeError):
        await query.answer(_ERROR)
        return

    try:
        if action != _ACTION_DELETE:
            await query.answer(_ERROR)
            return

        async with AsyncSessionLocal() as session:
            medication = await get_medication_with_owner(session, medication_id)

            if medication is None:
                await query.answer(_NOT_AVAILABLE)
                return

            if medication.user.telegram_chat_id != update.effective_chat.id:
                await query.answer(_NOT_AVAILABLE)
                return

            if not _is_manageable(medication):
                await query.answer(_NOT_AVAILABLE)  # covers not-confirmed AND already-deleted (idempotent, R7)
                return

            await cancel_medication_reminders(session, medication_id)
            await deactivate_medication(session, medication_id)

        await query.answer()
        await _safe_edit(query, f"{query.message.text}\n\n{_DELETED_MARKER}")
    except Exception:  # noqa: BLE001 -- last-resort guard, mirrors confirm.py/dose_log.py
        logger.exception("Unexpected error handling medication callback for chat %s", update.effective_chat.id)
        try:
            await query.answer(_ERROR)
        except Exception:  # noqa: BLE001 -- the fallback answer itself must never escape
            logger.exception("Failed to answer callback query after unexpected error")
```

## `/editmed` command

```python
def _parse_hhmm(raw: str) -> time_ | None:
    """Parse 'HH:MM' into a time, or None on any malformed input (non-numeric, missing colon,
    out-of-range hour/minute -- time()'s own ValueError covers the range check)."""
    try:
        hour_str, minute_str = raw.split(":")
        return time_(int(hour_str), int(minute_str))
    except (ValueError, AttributeError):
        return None


async def editmed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle `/editmed <id> dosage <text>` or `/editmed <id> time <dose_time_id> <HH:MM>`.
    Malformed args, ownership mismatch, and not-manageable medications all reply a usage/neutral
    hint and perform no write (errors-over-silent-fallbacks -- never guesses a default)."""
    args = context.args
    if len(args) < 3:
        await update.message.reply_text(_EDIT_USAGE)
        return

    try:
        medication_id = int(args[0])
    except ValueError:
        await update.message.reply_text(_EDIT_USAGE)
        return

    field = args[1].lower()

    async with AsyncSessionLocal() as session:
        medication = await get_medication_with_owner(session, medication_id)

        if medication is None or medication.user.telegram_chat_id != update.effective_chat.id:
            await update.message.reply_text(_NOT_AVAILABLE)  # neutral: not-found AND ownership mismatch
            return

        if not _is_manageable(medication):
            await update.message.reply_text(_NOT_AVAILABLE)
            return

        if field == "dosage":
            dosage = " ".join(args[2:])
            await update_medication_dosage(session, medication_id, dosage)
            await update.message.reply_text(f"Updated dosage for #{medication_id}.")
            return

        if field == "time":
            if len(args) < 4:
                await update.message.reply_text(_EDIT_USAGE)
                return
            try:
                dose_time_id = int(args[2])
            except ValueError:
                await update.message.reply_text(_EDIT_USAGE)
                return

            # Plan R5: dose_time_id must belong to THIS (already ownership-verified) medication --
            # not just exist somewhere in the DB.
            if dose_time_id not in {dt.id for dt in medication.dose_times}:
                await update.message.reply_text(_NOT_AVAILABLE)
                return

            new_time = _parse_hhmm(args[3])
            if new_time is None:
                await update.message.reply_text(_EDIT_USAGE)
                return

            await update_dose_time(session, dose_time_id, new_time)
            await cancel_medication_reminders(session, medication_id)
            await schedule_medication_reminders(session, medication_id)
            await update.message.reply_text(f"Updated dose time #{dose_time_id} to {args[3]}.")
            return

        await update.message.reply_text(_EDIT_USAGE)
```

## Verify

- Manual trace: every branch of `editmed` and `handle_medication_callback` either returns after a
  reply/answer, or falls through to one. No branch can silently no-op without a user-visible reply
  (errors-over-silent-fallbacks).
- No import of `bot.handlers.confirm`, `bot.handlers.dose_log`, `bot.handlers.stats`, or
  `bot.services.notifier` — Phase 6 is decoupled from those the same way Phase 4/5 decoupled from
  each other.
