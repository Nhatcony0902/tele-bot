# Phase 4g — Tests

**Effort:** M · **Blocked by:** 4a, 4b, 4c, 4d, 4e, 4f

Three things: (1) a **new** `tests/test_notifier.py`, (2) a **new** `tests/test_dose_log_handler.py`,
and (3) a **required update** to `tests/test_scheduler_service.py` (plan R6) — filling
`fire_dose_reminder` inverts its log-only stub test and its no-notifier-import guard.

Reuses `conftest.py`'s temp-file-SQLite `session` fixture, the `test_scheduler` `MemoryJobStore`-swap
fixture, `_SessionLocalStub` from `tests.test_prescription_handler`, and the `MagicMock`-update /
`AsyncMock`-spy style. **No new test framework / mocking library** beyond the already-present
`pytest` + `pytest-asyncio`.

## Files owned

- `tests/test_notifier.py` (new)
- `tests/test_dose_log_handler.py` (new)
- `tests/test_scheduler_service.py` (update — Phase-3 file, owned here for this phase)

## `tests/test_notifier.py` (new)

Reset the module singleton between tests (`monkeypatch.setattr(notifier, "_bot", None)` in an autouse
fixture) so state never leaks.

| Test | Asserts |
|------|---------|
| `test_get_bot_raises_when_unset` | with `_bot=None`, `get_bot()` raises `RuntimeError` (errors-over-silent-fallbacks, plan R4). |
| `test_set_then_get_bot_returns_handle` | `set_bot(sentinel)` → `get_bot() is sentinel`. |
| `test_format_reminder_text_full` | `format_reminder_text("Amoxicillin","500mg","after") == "⏰ Đến giờ uống: Amoxicillin 500mg (after)"`. |
| `test_format_reminder_text_omits_absent_dosage_and_meal` | `("Vitamin C", None, None)` → `"⏰ Đến giờ uống: Vitamin C"` (no trailing parts). |
| `test_format_reminder_text_omits_meal_none` | `meal_relation="none"` → no `(...)` segment (convention parity with `format_summary`). |
| `test_format_reminder_text_replaces_underscores` | `"empty_stomach"` → `"(empty stomach)"`. |
| `test_send_dose_reminder_success` | `set_bot(AsyncMock bot)`; `send_dose_reminder(42, 7, "hi")` → `True`; `bot.send_message` awaited once with `chat_id=42`, `text="hi"`, and a `reply_markup` whose button `callback_data == "dl:taken:7"`. |
| `test_send_dose_reminder_swallows_telegram_error` | `bot.send_message` raises `telegram.error.TelegramError` (e.g. `RetryAfter(5)`) → `send_dose_reminder` returns `False`, does **not** raise (plan R5). |

## `tests/test_dose_log_handler.py` (new)

Mirror `test_confirm_handler.py`: mock the `Update`/`CallbackQuery` entirely (no real Telegram), reuse
`_SessionLocalStub`. Seed a `DoseTime` + a `DoseLog` via the repo.

```python
from datetime import datetime, time
from unittest.mock import AsyncMock, MagicMock

from bot.db.repository import (
    MedicationSpec, create_dose_log, create_prescription_with_medications, get_or_create_user,
)
from bot.db.models import DoseLog
from bot.handlers import dose_log as dose_log_handler
from tests.test_prescription_handler import _SessionLocalStub


async def _seed_dose_log(session, chat_id=42) -> DoseLog:
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg", dose_times=[time(8, 0)])],
    )
    dt = rx.medications[0].dose_times[0]
    return await create_dose_log(session, dt.id, datetime.now())


def _make_callback_update(data: str, chat_id=42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    q = update.callback_query
    q.data = data
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.message.text = "⏰ Đến giờ uống: Amoxicillin 500mg"
    return update
```

| Test | Asserts |
|------|---------|
| `test_taken_flips_status_and_edits` | pending `DoseLog`, tap `dl:taken:{id}` from the owner chat → `DoseLog.status == "taken"`, `taken_at` set; `edit_message_text` called once with text containing `✅ Đã uống`, no `reply_markup` kwarg; `answer` called. |
| `test_double_tap_taken_is_idempotent` | second `dl:taken:{id}` tap → status stays `taken`, `answer` called with an "already recorded" message, no second edit (plan R9). |
| `test_taken_after_missed_is_neutral` | `DoseLog.status` pre-set to `missed`, tap → neutral "already recorded as missed" answer, status unchanged, no edit. |
| `test_ownership_mismatch_is_rejected` (D1=A) | seed owner `chat_id=42`, tap from `chat_id=99` → status unchanged (`pending`), `answer` called once with `"This reminder isn't available."`, `edit_message_text` not called (plan R1). |
| `test_unknown_dose_log_id_neutral_answer` | `dl:taken:999999` → neutral `_NOT_AVAILABLE` answer, no edit. |
| `test_malformed_callback_data_answers_error` | `data="garbage"` → `answer` called once (error), no edit, no raise. |
| `test_dose_log_has_no_stats_import` | `ast` scan of `dose_log.py` source → no `stats` import (mirrors the confirm/scheduler no-import guards). |

> **D1=B delta:** drop `test_ownership_mismatch_is_rejected` and seed/handler use `get_dose_log`. Under
> the recommended D1=A, keep it — it is the R1 (score 15) regression guard.

## Required update — `tests/test_scheduler_service.py` (plan R6)

`fire_dose_reminder` is no longer log-only, and it now defers-imports `notifier`. Update:

1. **Replace `test_fire_dose_reminder_logs_only`** with fire-body tests. Use the existing
   `test_scheduler` (`MemoryJobStore`) fixture + `session`, seed via the existing `_seed` helper, and
   swap the notifier's send to a spy. Because `fire_dose_reminder` opens its **own** `AsyncSessionLocal`
   and imports `notifier` **inside** the body, monkeypatch both:
   - `monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))`
   - `monkeypatch.setattr("bot.services.notifier.send_dose_reminder", AsyncMock(return_value=True))`
     (patch on the notifier module the deferred import resolves to), plus stub `get_bot` if needed.

   | Test | Asserts |
   |------|---------|
   | `test_fire_creates_dose_log_and_sends` | after `await fire_dose_reminder(dt.id)` → exactly one `DoseLog` row for that `dose_time_id` (status `pending`); the `send_dose_reminder` spy awaited once with `(chat_id, dose_log.id, text)`, `text` starting `"⏰ Đến giờ uống: Amoxicillin"`. |
   | `test_fire_schedules_missed_check` | after fire → `test_scheduler.get_job(f"missed:{dose_log.id}")` exists; its `trigger` is a `DateTrigger` whose `run_date` is ≈ `MISSED_DOSE_GRACE_MINUTES` ahead of now (plan R7). |
   | `test_fire_skips_inactive_medication` | med `is_active=False` (or discarded) → no `DoseLog` created, `send_dose_reminder` **not** awaited, no missed job (defensive guard). |
   | `test_fire_continues_when_send_fails` | `send_dose_reminder` spy returns `False` → the `missed:{id}` job is **still** scheduled (send failure does not abort the job, plan R5). |
   | `test_check_missed_dose_marks_pending_missed` | seed a pending `DoseLog`; `await check_missed_dose(id)` → `status == "missed"`. |
   | `test_check_missed_dose_idempotent_when_taken` | `DoseLog.status` pre-set `taken`; `await check_missed_dose(id)` → stays `taken` (plan R2, the un-take race guard). |
   | `test_check_missed_dose_missing_is_noop` | `check_missed_dose(999999)` → no raise. |
   | `test_missed_job_callback_is_top_level_and_picklable` | schedule a missed job, then `job.func is scheduler_service.check_missed_dose`, `job.args == (dose_log_id,)`, `pickle.dumps(job)` succeeds (plan R3). |

2. **Retarget `test_scheduler_service_has_no_notifier_or_stats_import`** → `test_scheduler_service_defers_notifier_import`:
   parse the module, collect **module-top-level** imports from `tree.body` only (not `ast.walk`), and
   assert **no** `notifier` import at top level; separately `ast.walk` the whole tree and assert **no**
   `stats` import anywhere; optionally assert a `notifier` import **does** appear inside the
   `fire_dose_reminder` function body (proving the deferred seam).

3. The Phase-3 schedule/cancel/loader/end-date/picklability tests are **unchanged** (nothing in their
   code paths changed — `fire_dose_reminder` is still a top-level callback with `args=[dose_time_id]`).

## Verification

```bash
pytest tests/test_notifier.py -v            # new
pytest tests/test_dose_log_handler.py -v    # new
pytest tests/test_scheduler_service.py -v   # updated Phase-3 suite green
pytest tests/ -v                            # whole suite green (Phase-1/2 unchanged; Phase-3 scheduler suite updated)
```

Objective success criterion: `pytest tests/ -v` green including the new notifier + dose-log suites and
the updated scheduler suite, with the Phase-1/2 suites unchanged.

## Rollback

Delete `tests/test_notifier.py` + `tests/test_dose_log_handler.py`; revert
`tests/test_scheduler_service.py` to its Phase-3 state.
