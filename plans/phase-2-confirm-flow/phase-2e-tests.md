# Phase 2e — Tests

**Effort:** M · **Blocked by:** 2a, 2b, 2c, 2d

Extends the established mocking pattern for a **`CallbackQuery`** update. Reuses `_SessionLocalStub`
and the MagicMock/AsyncMock style from `tests/test_prescription_handler.py` — do not invent a new pattern.

## File owned

- `tests/test_confirm_handler.py` (new)

## Reuse

```python
from tests.test_prescription_handler import _SessionLocalStub   # reuse, don't re-declare
```

(Lowest-blast-radius choice — leaves `conftest.py` and the Phase-1 test untouched. If a lint rule
forbids cross-test imports, promote `_SessionLocalStub` into `conftest.py` instead; note it in the PR.)

## Callback-update mock (the new bit)

```python
from unittest.mock import AsyncMock, MagicMock

def _make_callback_update(data: str, chat_id: int = 42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    q = update.callback_query
    q.data = data
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.message.text = "Here's what I read from your prescription:\n- Amoxicillin 500mg"
    return update
```

## Seeding helper

Use the repo to seed a `pending_confirm` prescription owned by `chat_id=42`:

```python
from bot.db.repository import MedicationSpec, create_prescription_with_medications, get_or_create_user

async def _seed(session, chat_id=42):
    user = await get_or_create_user(session, chat_id)
    return await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg", dose_times=[time(7, 0)])],
    )
```

## Test matrix (each an explicit assertion)

**Repository-level (Phase 2a):**

| Test | Asserts |
|------|---------|
| `test_confirm_prescription_sets_status` | after `confirm_prescription` → `status == "confirmed"`. |
| `test_discard_prescription_soft_deletes` | after `discard_prescription` → `status == "discarded"` AND every child `Medication.is_active is False`; **rows still exist** (soft-delete, not physical). |
| `test_repo_functions_return_none_for_unknown_id` | `confirm`/`discard`/`get_…` return `None` for a missing id. |
| `test_get_prescription_eager_loads_user_and_meds` | returned prescription exposes `.user` + `.medications` without a lazy-load error. |

**Handler-level (Phase 2b) — via `handle_confirm_callback` with `_SessionLocalStub` + `monkeypatch`:**

| Test | Asserts |
|------|---------|
| `test_confirm_flips_status_and_edits_message` | `rx:confirm:<id>` → DB status `confirmed`; `edit_message_text` called once with text containing `"✅ Confirmed"` and **no** `reply_markup` kwarg (keyboard removed); `query.answer` called. |
| `test_discard_flips_status_and_deactivates` | `rx:discard:<id>` → status `discarded`; child meds `is_active is False`; edit contains `"🗑️ Discarded"`. |
| `test_double_tap_confirm_is_idempotent` | confirm once, then call again → second call: status stays `confirmed`, `answer` called with an "already" message, **no** exception. |
| `test_ownership_mismatch_is_rejected` (D2) | seed owned by chat 42, tap from `chat_id=99` → status stays `pending_confirm`; `answer` called with the neutral "isn't available" message; `edit_message_text` **not** called. |
| `test_unknown_prescription_id_neutral_answer` | `rx:confirm:999999` → `answer` neutral message, no crash, no DB change. |
| `test_malformed_callback_data_answers_error` | `q.data = "garbage"` → `answer` called (error), no crash. |
| `test_edit_action_prompts_resend_and_keeps_status` (D1) | `rx:edit:<id>` → status stays `pending_confirm`; `edit_message_text` called with the resend prompt; no repo confirm/discard call. |
| `test_confirm_does_not_touch_scheduler` (req #6) | monkeypatch/spy `bot.services.scheduler_service` — assert nothing in it is called during confirm. (Or assert `confirm.py` has no scheduler import.) |

Mock the session substitution exactly like Phase 1:

```python
from bot.handlers import confirm as confirm_handler
monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))
```

## Verification

```bash
pytest tests/test_confirm_handler.py -v      # new suite green
pytest tests/ -v                             # whole suite green (Phase-1 unchanged)
```

## Rollback

Delete `tests/test_confirm_handler.py`. No other test touched.
