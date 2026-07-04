# Phase 2b — Callback Handler + Keyboard Builder

**Effort:** M · **Blocked by:** 2a · **Blocks:** 2c, 2d

Replace the `confirm.py` stub docstring with the implementation. **This is the contract hub**
(contract-first): it owns the `callback_data` wire format + `build_confirm_keyboard` (consumed by
2c) and `handle_confirm_callback` (registered by 2d). `confirm.py` imports **nothing** from
`prescription.py` — that one-directional dependency is what prevents a circular import.

## File owned

- `bot/handlers/confirm.py` (replace stub)

## Public surface (pin this before 2c/2d)

```python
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

logger = logging.getLogger(__name__)

# --- callback_data wire format (SSOT). Telegram caps callback_data at 64 bytes. ---
_CB_PREFIX = "rx"
_ACTION_CONFIRM = "confirm"
_ACTION_DISCARD = "discard"
_ACTION_EDIT = "edit"
# format: f"{_CB_PREFIX}:{action}:{prescription_id}"  e.g. "rx:confirm:17"

_NOT_AVAILABLE = "This prescription isn't available."          # not-found AND ownership mismatch (D2: neutral)
_ALREADY = "This prescription was already {status}."
_EDIT_PROMPT = "✏️ Send a corrected or clearer photo and I'll read it again."   # D1
_ERROR = "Something went wrong. Please try again."


def build_confirm_keyboard(prescription_id: int) -> InlineKeyboardMarkup:
    """Confirm / Edit / Discard inline keyboard for a pending prescription.
    callback_data carries the prescription_id so the CallbackQueryHandler can route it."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm", callback_data=f"{_CB_PREFIX}:{_ACTION_CONFIRM}:{prescription_id}"),
        InlineKeyboardButton("✏️ Edit",    callback_data=f"{_CB_PREFIX}:{_ACTION_EDIT}:{prescription_id}"),
        InlineKeyboardButton("🗑️ Discard", callback_data=f"{_CB_PREFIX}:{_ACTION_DISCARD}:{prescription_id}"),
    ]])
```

## `handle_confirm_callback`

```python
async def handle_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Route a Confirm/Edit/Discard tap. Never raises out of the handler."""
```

Flow:

1. `query = update.callback_query`. Parse `query.data`:
   `prefix, action, raw_id = query.data.split(":")` inside try/except → malformed / non-int id →
   `await query.answer(_ERROR)` and return. (Registration `pattern=r"^rx:"` already filters foreign data.)
2. **Edit action (D1)** — before touching the DB:
   `await query.answer()`; edit the message to the resend prompt with the keyboard removed:
   `await _safe_edit(query, _EDIT_PROMPT)`; return. (The resent photo re-enters the Phase-1 handler.)
3. `async with AsyncSessionLocal() as session:`
   - `prescription = await get_prescription_with_medications(session, prescription_id)`.
   - **Not found** → `await query.answer(_NOT_AVAILABLE)`; return.
   - **Ownership (D2, mandatory)** → `if prescription.user.telegram_chat_id != update.effective_chat.id:`
     → `await query.answer(_NOT_AVAILABLE)`; return. (Neutral — no id-enumeration oracle.)
   - **Idempotency guard** → `if prescription.status != "pending_confirm":`
     → `await query.answer(_ALREADY.format(status=prescription.status))`; return. (Double-tap safe.)
   - `if action == _ACTION_CONFIRM:` → `await confirm_prescription(session, prescription_id)`;
     `marker = "✅ Confirmed"`.
   - `elif action == _ACTION_DISCARD:` → `await discard_prescription(session, prescription_id)`;
     `marker = "🗑️ Discarded"`.
   - `else:` (unknown action that still matched the prefix) → `await query.answer(_ERROR)`; return.
4. `await query.answer()`; `await _safe_edit(query, f"{query.message.text}\n\n{marker}")`.
   Passing no `reply_markup` to `edit_message_text` **removes the keyboard**. Using
   `query.message.text` (the already-rendered summary) avoids re-importing `format_summary` and
   breaks the circular import.

### `_safe_edit` helper

```python
async def _safe_edit(query, text: str) -> None:
    """edit_message_text with the keyboard removed; swallow 'not modified' BadRequest
    (the state change already committed) so a UI hiccup never surfaces as an error."""
    try:
        await query.edit_message_text(text)          # no reply_markup => keyboard gone
    except BadRequest as exc:
        logger.warning("edit_message_text failed (%s); state change already applied", exc)
```

### Boundary error guard (mirror Phase 1's discipline)

Wrap the DB/edit body so no exception escapes the handler; on an unexpected error log it and
`await query.answer(_ERROR)`. `query.answer()` MUST be reached on every path so the client's
loading spinner clears.

## Non-goals (enforced)

- **No** import of `bot/services/scheduler_service.py` or `notifier.py` — confirm only flips DB status.
- **No** `format_summary` import from `prescription.py` — edit via `query.message.text`.

## Verification

`tests/test_confirm_handler.py` (Phase 2e). Manual smoke: send a prescription photo, tap each button.

```bash
pytest tests/test_confirm_handler.py -v
```

## Rollback

Revert `confirm.py` to its stub docstring; nothing imports it until 2c/2d land.
