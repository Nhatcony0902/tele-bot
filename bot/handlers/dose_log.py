"""The "Đã uống" (Taken) inline-button callback handling (Phase 4).

Wires the "✅ Đã uống" InlineKeyboardMarkup attached to each dose-reminder message
(sent by services/notifier.py) to a CallbackQueryHandler. This module is the SSOT
for the `dl:` callback_data wire format and owns `build_taken_keyboard` (imported by
services/notifier.py), mirroring how handlers/confirm.py owns `rx:` +
`build_confirm_keyboard`.

Non-goals (enforced): imports nothing from bot/handlers/stats.py (Phase 5). The
handler only flips a DoseLog to 'taken'; missed-marking is the scheduler's
check_missed_dose job, not this handler.
"""

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.db.repository import get_dose_log_with_owner, mark_dose_taken  # D1=A
from bot.db.session import AsyncSessionLocal

logger = logging.getLogger(__name__)

# --- callback_data wire format (SSOT). Telegram caps callback_data at 64 bytes. ---
_CB_PREFIX = "dl"
_ACTION_TAKEN = "taken"
# format: f"{_CB_PREFIX}:{_ACTION_TAKEN}:{dose_log_id}"  e.g. "dl:taken:88"  (9 bytes + digits)

_NOT_AVAILABLE = "This reminder isn't available."          # not-found AND ownership mismatch (neutral, no oracle)
_ALREADY = "This dose was already recorded as {status}."   # idempotency: taken / missed
_TAKEN_MARKER = "✅ Đã uống"
_ERROR = "Something went wrong. Please try again."


def build_taken_keyboard(dose_log_id: int) -> InlineKeyboardMarkup:
    """Single "✅ Đã uống" inline button for a fired dose reminder.
    callback_data carries the dose_log_id so the CallbackQueryHandler can route it."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Đã uống", callback_data=f"{_CB_PREFIX}:{_ACTION_TAKEN}:{dose_log_id}"),
    ]])


async def _safe_edit(query, text: str) -> None:
    """edit_message_text with the keyboard removed; swallow 'not modified' BadRequest
    (the state change already committed) so a UI hiccup never surfaces as an error."""
    try:
        await query.edit_message_text(text)  # no reply_markup => keyboard gone
    except BadRequest as exc:
        logger.warning("edit_message_text failed (%s); state change already applied", exc)


async def handle_dose_log_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Route a "Đã uống" (Taken) tap. Never raises out of the handler.

    Flow: parse callback_data -> load DoseLog (eager owner) -> not-found /
    ownership (D1=A, neutral on both) / idempotency (status != 'pending') guards ->
    mark taken -> edit the message (keyboard removed) + answer. `query.answer()` is
    reached on every path so the client's spinner clears.
    """
    query = update.callback_query
    try:
        prefix, action, raw_id = query.data.split(":")
        dose_log_id = int(raw_id)
    except (ValueError, AttributeError):
        await query.answer(_ERROR)
        return

    try:
        if action != _ACTION_TAKEN:
            # Unknown action that still matched the "dl:" registration prefix.
            await query.answer(_ERROR)
            return

        async with AsyncSessionLocal() as session:
            dose_log = await get_dose_log_with_owner(session, dose_log_id)

            if dose_log is None:
                await query.answer(_NOT_AVAILABLE)
                return

            # D1=A (mandatory, R1=15): neutral message on mismatch -- do not reveal
            # whether the id exists so a forged/replayed callback_data can't be used
            # as an id-enumeration or cross-user tamper oracle.
            if dose_log.dose_time.medication.user.telegram_chat_id != update.effective_chat.id:
                await query.answer(_NOT_AVAILABLE)
                return

            if dose_log.status != "pending":
                await query.answer(_ALREADY.format(status=dose_log.status))
                return

            await mark_dose_taken(session, dose_log_id)

        await query.answer()
        await _safe_edit(query, f"{query.message.text}\n\n{_TAKEN_MARKER}")
    except Exception:  # noqa: BLE001 -- last-resort guard (mirrors confirm.py)
        logger.exception("Unexpected error handling dose-log callback for chat %s", update.effective_chat.id)
        try:
            await query.answer(_ERROR)
        except Exception:  # noqa: BLE001 -- the fallback answer itself must never escape
            logger.exception("Failed to answer callback query after unexpected error")
