"""Confirm/Edit/Discard inline-button callback handling.

Wires the Confirm/Edit/Discard `InlineKeyboardMarkup` attached to the Phase-1
photo-handler reply to a `CallbackQueryHandler`. This module is the SSOT for the
`callback_data` wire format and imports NOTHING from `bot.handlers.prescription`
(that one-directional dependency is what prevents a circular import) -- the
message is edited via `query.message.text` (the already-rendered summary)
rather than re-rendering with `format_summary`.

Non-goals (enforced): no import of `bot/services/notifier.py` or
`bot/handlers/stats.py` -- confirm schedules reminder jobs (Phase 3) but does NOT
send the reminder message / "Taken" button (Phase 4) or compute stats (Phase 5).
"""

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.db.repository import (
    confirm_prescription,
    discard_prescription,
    get_prescription_with_medications,
)
from bot.db.session import AsyncSessionLocal
from bot.services.scheduler_service import (
    cancel_prescription_reminders,
    schedule_prescription_reminders,
)

logger = logging.getLogger(__name__)

# --- callback_data wire format (SSOT). Telegram caps callback_data at 64 bytes. ---
_CB_PREFIX = "rx"
_ACTION_CONFIRM = "confirm"
_ACTION_DISCARD = "discard"
_ACTION_EDIT = "edit"
# format: f"{_CB_PREFIX}:{action}:{prescription_id}"  e.g. "rx:confirm:17"

_NOT_AVAILABLE = "This prescription isn't available."  # not-found AND ownership mismatch (D2: neutral)
_ALREADY = "This prescription was already {status}."
_EDIT_PROMPT = "✏️ Send a corrected or clearer photo and I'll read it again."  # D1
_ERROR = "Something went wrong. Please try again."


def build_confirm_keyboard(prescription_id: int) -> InlineKeyboardMarkup:
    """Confirm / Edit / Discard inline keyboard for a pending prescription.
    callback_data carries the prescription_id so the CallbackQueryHandler can route it."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm", callback_data=f"{_CB_PREFIX}:{_ACTION_CONFIRM}:{prescription_id}"),
        InlineKeyboardButton("✏️ Edit", callback_data=f"{_CB_PREFIX}:{_ACTION_EDIT}:{prescription_id}"),
        InlineKeyboardButton("🗑️ Discard", callback_data=f"{_CB_PREFIX}:{_ACTION_DISCARD}:{prescription_id}"),
    ]])


async def _safe_edit(query, text: str) -> None:
    """edit_message_text with the keyboard removed; swallow 'not modified' BadRequest
    (the state change already committed) so a UI hiccup never surfaces as an error."""
    try:
        await query.edit_message_text(text)  # no reply_markup => keyboard gone
    except BadRequest as exc:
        logger.warning("edit_message_text failed (%s); state change already applied", exc)


async def handle_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Route a Confirm/Edit/Discard tap. Never raises out of the handler.

    Flow: parse callback_data -> edit action shortcuts to the resend prompt (D1,
    no DB touch) -> load prescription (eager-loaded user + medications) ->
    not-found / ownership (D2, mandatory, neutral message on both) / idempotency
    guards -> confirm/discard -> edit the message (keyboard removed) + answer.
    `query.answer()` is reached on every path so the client's spinner clears.
    """
    query = update.callback_query
    try:
        prefix, action, raw_id = query.data.split(":")
        prescription_id = int(raw_id)
    except (ValueError, AttributeError):
        await query.answer(_ERROR)
        return

    try:
        if action == _ACTION_EDIT:
            # D1: minimal "resend a corrected photo" re-extract. No DB write --
            # the old prescription stays pending_confirm but inert (nothing
            # schedules against it in Phase 2/3).
            await query.answer()
            await _safe_edit(query, _EDIT_PROMPT)
            return

        async with AsyncSessionLocal() as session:
            prescription = await get_prescription_with_medications(session, prescription_id)

            if prescription is None:
                await query.answer(_NOT_AVAILABLE)
                return

            if prescription.user.telegram_chat_id != update.effective_chat.id:
                # D2 (mandatory): neutral message -- do not reveal whether the id
                # exists so a guessed/replayed callback_data can't be used as an
                # id-enumeration oracle.
                await query.answer(_NOT_AVAILABLE)
                return

            if prescription.status != "pending_confirm":
                await query.answer(_ALREADY.format(status=prescription.status))
                return

            if action == _ACTION_CONFIRM:
                await confirm_prescription(session, prescription_id)
                await schedule_prescription_reminders(session, prescription_id)   # NEW (Phase 3)
                marker = "✅ Confirmed"
            elif action == _ACTION_DISCARD:
                await discard_prescription(session, prescription_id)
                await cancel_prescription_reminders(session, prescription_id)     # NEW (Phase 3)
                marker = "🗑️ Discarded"
            else:
                # Unknown action that still matched the "rx:" registration prefix.
                await query.answer(_ERROR)
                return

        await query.answer()
        await _safe_edit(query, f"{query.message.text}\n\n{marker}")
    except Exception:  # noqa: BLE001 -- last-resort guard, task req #6
        logger.exception("Unexpected error handling confirm callback for chat %s", update.effective_chat.id)
        try:
            await query.answer(_ERROR)
        except Exception:  # noqa: BLE001 -- the fallback answer itself must never escape
            logger.exception("Failed to answer callback query after unexpected error")
