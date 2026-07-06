# Phase 3f — Tests

**Effort:** M · **Blocked by:** 3a, 3b, 3c, 3d, 3e

Two things: (1) a **new** `tests/test_scheduler_service.py`, and (2) a **required update** to the
Phase-2 `tests/test_confirm_handler.py` (plan R2) — wiring the scheduler into `confirm.py` inverts
its scheduler-abstinence test and makes the confirm/discard handler tests touch the scheduler.

Reuses the `conftest.py` temp-file-SQLite `session` fixture + the established pytest-asyncio style.
**No new test framework / mocking library** beyond the already-present `pytest` + `pytest-asyncio`
(APScheduler's own `MemoryJobStore` gives per-test job isolation from `jobs.sqlite`).

## Files owned

- `tests/test_scheduler_service.py` (new)
- `tests/test_confirm_handler.py` (update — Phase-2 file, owned here for this phase)

## Test-scheduler isolation (the new bit)

Do NOT exercise the module singleton's persistent `jobs.sqlite`. Swap in a fresh in-memory scheduler
per test so jobs never leak across tests or into the real store:

```python
import pytest
import pytest_asyncio
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.services import scheduler_service


@pytest_asyncio.fixture
async def test_scheduler(monkeypatch):
    sched = AsyncIOScheduler(jobstores={"default": MemoryJobStore()}, timezone="Asia/Ho_Chi_Minh")
    sched.start(paused=True)                       # running (accepts add_job) but fires nothing
    monkeypatch.setattr(scheduler_service, "scheduler", sched)
    yield sched
    sched.shutdown(wait=False)
```

`paused=True` keeps the scheduler "running" (so `add_job` writes to the store immediately and
`get_job`/`remove_job` behave) while guaranteeing no callback actually fires during the test.

## Seeding helper

Reuse the repo to seed a prescription with medications + dose_times (same pattern as
`test_repository.py`):

```python
from datetime import date, time
from bot.db.repository import MedicationSpec, create_prescription_with_medications, get_or_create_user

async def _seed(session, *, duration_days=None, start_date=None, chat_id=42):
    user = await get_or_create_user(session, chat_id)
    return await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg",
                        duration_days=duration_days, start_date=start_date,
                        dose_times=[time(8, 0), time(20, 0)])],
    )
```

## Test matrix — `test_scheduler_service.py` (each an explicit assertion)

**Repository loader (Phase 3d):**

| Test | Asserts |
|------|---------|
| `test_get_prescription_for_scheduling_loads_tree` | returned prescription exposes `.medications` and each `.dose_times` populated (no lazy-load error); `None` for an unknown id. |

**Schedule (Phase 3b):**

| Test | Asserts |
|------|---------|
| `test_schedule_creates_jobs_and_persists_ids` | after `schedule_prescription_reminders` → `test_scheduler.get_job(f"dose:{dt.id}")` exists for each DoseTime; each `dose_time.apscheduler_job_id == f"dose:{dt.id}"`. |
| `test_schedule_computes_end_date_from_duration` | med `duration_days=5`, `start_date=date(2026,7,6)` → the job's `CronTrigger.end_date.date() == date(2026,7,10)` (start + 4 days; off-by-one, plan R4). |
| `test_schedule_indefinite_when_duration_none` | `duration_days=None` → the job's `CronTrigger.end_date is None`. |
| `test_schedule_uses_today_when_start_date_none` | `start_date=None` → trigger `start_date.date() == date.today()`. |
| `test_reschedule_replaces_existing` | calling `schedule_prescription_reminders` twice → still exactly one job per DoseTime, **no** `ConflictingIdError` (plan R7). |
| `test_job_callback_is_top_level_and_args_picklable` | the stored job's `func` is `scheduler_service.fire_dose_reminder`, `job.args == (dt.id,)`, and `pickle.dumps(job.args)` succeeds (persistence constraint, plan R1). |

**Cancel (Phase 3b):**

| Test | Asserts |
|------|---------|
| `test_cancel_removes_jobs_and_nulls_ids` | schedule then `cancel_prescription_reminders` → `get_job(...)` is `None` for each; every `dose_time.apscheduler_job_id is None`. |
| `test_cancel_is_safe_when_job_missing` | schedule, manually `remove_job` one job, then cancel → **no** `JobLookupError` escapes; all ids nulled (plan R9). |
| `test_cancel_noop_when_never_scheduled` | cancel a prescription whose dose_times have `apscheduler_job_id is None` → no error, no `remove_job` call. |

**Fire stub + seam (Phase 3b, req: decoupling):**

| Test | Asserts |
|------|---------|
| `test_fire_dose_reminder_logs_only` | `await fire_dose_reminder(1)` returns `None`, raises nothing, emits a log record (via `caplog`). |
| `test_scheduler_service_has_no_notifier_or_stats_import` | the module source has **no** reference to `notifier` or `handlers.stats` (mirrors Phase-2's `test_confirm_does_not_touch_scheduler`; `ast`/source scan). |

## Required update — `tests/test_confirm_handler.py` (plan R2)

`confirm.py` now calls the scheduler, so the Phase-2 suite must be updated:

1. **Invert / replace `test_confirm_does_not_touch_scheduler`** → `test_confirm_schedules_reminders`:
   monkeypatch `bot.handlers.confirm.schedule_prescription_reminders` with an `AsyncMock` spy;
   assert it is awaited once with `(session, prescription_id)` on a Confirm tap. Add
   `test_discard_cancels_reminders` (spy on `cancel_prescription_reminders`).
2. **Stub the scheduler in the pre-existing confirm/discard tests** so they don't hit a real
   jobstore: monkeypatch both `schedule_prescription_reminders` and `cancel_prescription_reminders`
   to `AsyncMock()` in those tests (or a shared fixture). The status-flip / message-edit assertions
   are otherwise unchanged.
3. The Edit / ownership / idempotency / malformed-data tests are **unchanged** (they return before
   the schedule/cancel call sites).

## Verification

```bash
pytest tests/test_scheduler_service.py -v    # new suite green
pytest tests/test_confirm_handler.py -v      # updated Phase-2 suite green
pytest tests/ -v                             # whole suite green (Phase-1 unchanged; Phase-2 updated)
```

Objective success criterion: `pytest tests/ -v` green including the new scheduler tests, with the
Phase-1 suite unchanged and the Phase-2 suite updated only for the scheduler wiring.

## Rollback

Delete `tests/test_scheduler_service.py`; revert `tests/test_confirm_handler.py` to its Phase-2 state.
