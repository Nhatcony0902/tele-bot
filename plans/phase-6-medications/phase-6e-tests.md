# Phase 6e — Tests

**Files owned:** `tests/test_medications_repository.py` (new), `tests/test_medications_handler.py`
(new), additive cases appended to `tests/test_scheduler_service.py`.

All three reuse `conftest.py`'s temp-file-SQLite `session` fixture (autouse via the `session`
parameter — no explicit import needed beyond what's already implicit in every other test module) and
`tests.test_prescription_handler._SessionLocalStub` for monkeypatching `AsyncSessionLocal` inside a
handler module under test, exactly as `test_dose_log_handler.py` / `test_confirm_handler.py` do.

## `tests/test_medications_repository.py`

```python
from datetime import time

from bot.db.repository import (
    MedicationSpec,
    confirm_prescription,
    create_dose_log,
    create_prescription_with_medications,
    deactivate_medication,
    get_active_medications_for_user,
    get_medication_with_owner,
    get_or_create_user,
    update_dose_time,
    update_medication_dosage,
)


async def _seed_confirmed(session, chat_id=42, name="Amoxicillin", dose_times=(time(8, 0), time(20, 0))):
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name=name, dosage="500mg", dose_times=list(dose_times))],
    )
    await confirm_prescription(session, rx.id)
    return rx.medications[0]
```

Cases:

- `test_list_includes_only_confirmed_active_medications` — seed one confirmed medication (via
  `_seed_confirmed`) and one **unconfirmed** medication (seed via `create_prescription_with_medications`
  WITHOUT calling `confirm_prescription`) for the same user; assert
  `get_active_medications_for_user` returns only the confirmed one (plan R3).
- `test_list_excludes_inactive_medication` — seed confirmed, then `deactivate_medication`; assert it
  no longer appears in the list.
- `test_list_scoped_to_user` — seed a confirmed medication for chat 1 and another for chat 2; assert
  each user's list contains only their own (mirrors Phase 5's R2 cross-user isolation test).
- `test_list_orders_by_name_and_eager_loads_dose_times` — seed two confirmed medications named "Zinc"
  and "Amoxicillin"; assert the returned order is `["Amoxicillin", "Zinc"]` and each has its
  `dose_times` populated without a lazy-load (access `.dose_times` after the session helper returns).
- `test_get_medication_with_owner_loads_user_dose_times_prescription` — seed confirmed; assert the
  loaded medication's `.user.telegram_chat_id`, `.dose_times`, and `.prescription.status` are all
  populated; assert `get_medication_with_owner(session, 999999) is None`.
- `test_deactivate_medication_sets_inactive_and_is_idempotent` — deactivate once (assert
  `is_active is False`), deactivate again (must not raise, still `False`).
- `test_deactivate_preserves_dose_log_history` (plan R1 — the core hard-delete-avoidance proof) —
  seed confirmed, create a `DoseLog` via `create_dose_log` on one of its dose_times, then
  `deactivate_medication`; assert the medication row and its `DoseTime`/`DoseLog` rows all still
  exist (query them back by id) and no exception was raised. This is the regression test that would
  have caught a hard-delete `IntegrityError` under `PRAGMA foreign_keys=ON`.
- `test_deactivate_missing_returns_none` — `deactivate_medication(session, 999999) is None`.
- `test_update_medication_dosage` — update, assert `.dosage` changed; assert `.name` and other fields
  untouched.
- `test_update_dose_time_mutates_in_place` — capture the `DoseTime.id` before and after
  `update_dose_time`; assert the id is unchanged and `.time_of_day` reflects the new value.
- `test_update_dose_time_preserves_dose_log_reference` — create a `DoseLog` against a dose_time, then
  `update_dose_time` on that same id; assert the `DoseLog.dose_time_id` still resolves to the (same)
  updated `DoseTime` row (proves the in-place-mutation claim, not delete+recreate).
- `test_update_dose_time_missing_returns_none` — `update_dose_time(session, 999999, time(9, 0)) is
  None`.

## Additive cases in `tests/test_scheduler_service.py`

Add alongside the existing `# --- Cancel (Phase 3b) ---` section, importing
`cancel_medication_reminders`, `schedule_medication_reminders`, and
`get_medication_for_scheduling` from `bot.db.repository` / `bot.services.scheduler_service` at the
top of the file (extend the existing import blocks — do not re-import).

- `test_schedule_prescription_reminders_unchanged_after_refactor` — **run this first, immediately
  after the 6b Step-1 extraction, before writing any new test.** It IS the existing
  `test_schedule_creates_jobs_and_persists_ids` / `test_schedule_computes_end_date_from_duration` /
  `test_schedule_indefinite_when_duration_none` / `test_schedule_uses_today_when_start_date_none` /
  `test_reschedule_replaces_existing` suite, unmodified — confirms the extraction is behavior-preserving
  (no new test code needed here; this is a checklist item, not a new function).
- `test_schedule_medication_reminders_creates_jobs_for_one_medication` — seed a prescription with TWO
  medications (extend `_seed` or add a local seed helper with two `MedicationSpec`s); call
  `schedule_medication_reminders(session, medications[0].id)` directly (not via the prescription-level
  function); assert jobs exist for medication 0's dose_times and assert **no** job exists yet for
  medication 1's dose_times (proves the scoping is real, not accidentally scheduling the whole
  prescription).
- `test_cancel_medication_reminders_removes_only_that_medications_jobs` — schedule both medications
  (via `schedule_prescription_reminders`), then `cancel_medication_reminders` on medication 0 only;
  assert medication 0's jobs are gone + ids nulled, medication 1's jobs are still present.
- `test_cancel_medication_reminders_safe_when_job_missing` / `test_cancel_medication_reminders_noop_when_never_scheduled`
  — mirror the existing prescription-level equivalents, scoped to one medication.
- `test_schedule_medication_reminders_rebuilds_trigger_with_new_time` (plan R4 — the core
  edit-reschedules-correctly proof) — schedule medication 0, capture the job's original
  `trigger.fields`/hour-minute; call `update_dose_time` directly on one of its dose_times to a new
  `time(hour, minute)`, then `cancel_medication_reminders` + `schedule_medication_reminders`; fetch the
  job again by the SAME job id (`dose:{dose_time.id}`) and assert its `CronTrigger`'s hour/minute now
  match the NEW time, not the old one.
- `test_schedule_medication_reminders_missing_medication_is_noop` — call on a nonexistent
  `medication_id`; must not raise; `test_scheduler.get_jobs() == []`.

## `tests/test_medications_handler.py`

```python
from datetime import time
from unittest.mock import AsyncMock, MagicMock

from bot.db.models import DoseLog
from bot.db.repository import (
    MedicationSpec,
    confirm_prescription,
    create_dose_log,
    create_prescription_with_medications,
    get_or_create_user,
)
from bot.handlers import medications as medications_handler
from tests.test_prescription_handler import _SessionLocalStub


async def _seed_confirmed(session, chat_id=42, dose_times=(time(8, 0),)):
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg", dose_times=list(dose_times))],
    )
    await confirm_prescription(session, rx.id)
    return rx.medications[0]


def _make_message_update(chat_id=42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    update.message.reply_text = AsyncMock()
    return update


def _make_callback_update(data: str, chat_id: int = 42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    q = update.callback_query
    q.data = data
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.message.text = "#1 Amoxicillin\n  Dosage: 500mg\n  Times: [1] 08:00"
    return update


def _make_context(args: list[str] | None = None) -> MagicMock:
    ctx = MagicMock()
    ctx.args = args or []
    return ctx
```

Cases (`/medications`):

- `test_medications_lists_active_meds_with_delete_button` — seed confirmed medication; call
  `medications(update, context)`; assert `reply_text` called once with `reply_markup` containing a
  `med:delete:<id>` callback_data button.
- `test_medications_excludes_unconfirmed` — seed an unconfirmed prescription only; assert
  `reply_text` called once with `_NO_MEDS`.
- `test_medications_empty_when_none` — no seed data; assert `_NO_MEDS` reply.

Cases (`med:delete:` callback):

- `test_delete_deactivates_and_cancels_reminders` — seed + schedule (need a `test_scheduler`
  fixture like `test_scheduler_service.py`'s, or monkeypatch `scheduler_service.scheduler` directly in
  this file — reuse the same `MemoryJobStore` pattern) a confirmed medication; call
  `handle_medication_callback` with `med:delete:{id}`; assert `is_active is False` and the job is gone.
- `test_delete_rejects_wrong_owner` — seed for chat 42; call with `_make_callback_update(...,
  chat_id=99)`; assert `_NOT_AVAILABLE` answer and `is_active` unchanged (mirrors
  `test_dose_log_handler.py`'s ownership-mismatch case).
- `test_delete_rejects_unconfirmed_medication` — seed WITHOUT confirming; call delete; assert
  `_NOT_AVAILABLE` and no state change.
- `test_delete_missing_id_neutral` — call with a nonexistent medication id; assert `_NOT_AVAILABLE`.
- `test_delete_repeat_tap_is_idempotent_noop` (plan R7) — delete once (succeeds), delete again; assert
  the second call also answers `_NOT_AVAILABLE` and does not raise.
- `test_delete_malformed_callback_data_answers_error` — `med:delete:notanumber` → `_ERROR` answer, no
  DB touch.

Cases (`/editmed`):

- `test_editmed_dosage_updates_and_replies` — `_make_context(["<id>", "dosage", "twice", "daily"])` →
  assert dosage becomes `"twice daily"` (multi-word join) and a confirmation reply is sent.
- `test_editmed_time_updates_and_reschedules` — seed + schedule; `_make_context(["<id>", "time",
  "<dose_time_id>", "09:30"])`; assert `DoseTime.time_of_day == time(9, 30)` and the rebuilt job's
  trigger reflects `09:30` (same proof as the scheduler-level R4 test, exercised end-to-end through the
  handler this time).
- `test_editmed_rejects_wrong_owner` — chat-id mismatch on either sub-command → `_NOT_AVAILABLE`, no
  write.
- `test_editmed_rejects_unconfirmed_medication` — same neutral rejection as the delete-callback case.
- `test_editmed_rejects_foreign_dose_time_id` (plan R5 — the core cross-medication-edit-rejection
  proof) — seed TWO medications (possibly for the same user, or two different users) with distinct
  `dose_time_id`s; call `/editmed <own-medication-id> time <the-OTHER-medication's-dose_time_id>
  09:00`; assert `_NOT_AVAILABLE` and the foreign `DoseTime.time_of_day` is unchanged.
- `test_editmed_invalid_time_format_replies_usage` (plan R6) — parametrize over `"25:00"`, `"abc"`,
  `"9"` (no colon), `""`; assert `_EDIT_USAGE` reply and no `DoseTime` mutation for each.
- `test_editmed_missing_args_replies_usage` — `_make_context([])`, `_make_context(["<id>"])`,
  `_make_context(["<id>", "time"])` (missing dose_time_id + HH:MM) → `_EDIT_USAGE`.
- `test_editmed_unknown_field_replies_usage` — `_make_context(["<id>", "frequency", "daily"])` →
  `_EDIT_USAGE`.

## Verify

- `pytest tests/ -v` — every prior suite green **unchanged**, plus all new/extended cases above.
- Explicitly re-run `pytest tests/test_scheduler_service.py -v` alone at least twice during
  implementation: once right after the 6b Step-1 refactor (proving no regression before any new code
  is added) and once at the end (proving the new medication-scoped cases pass alongside the untouched
  prescription-scoped ones).
