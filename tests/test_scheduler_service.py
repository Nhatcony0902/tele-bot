"""Scheduler service tests (Phase 3).

Swaps in a fresh in-memory APScheduler (MemoryJobStore) per test via monkeypatch so
jobs never leak across tests or touch the real persistent `jobs.sqlite`. Reuses the
`conftest.py` temp-file-SQLite `session` fixture + repository seeding helper, same
pattern as `tests/test_repository.py`.
"""

import pickle
from datetime import date, datetime, time

import pytest_asyncio
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.db.repository import (
    MedicationSpec,
    create_prescription_with_medications,
    get_or_create_user,
    get_prescription_for_scheduling,
)
from bot.services import scheduler_service
from bot.services.scheduler_service import (
    cancel_prescription_reminders,
    fire_dose_reminder,
    schedule_prescription_reminders,
)


@pytest_asyncio.fixture
async def test_scheduler(monkeypatch):
    sched = AsyncIOScheduler(jobstores={"default": MemoryJobStore()}, timezone="Asia/Ho_Chi_Minh")
    sched.start(paused=True)                       # running (accepts add_job) but fires nothing
    monkeypatch.setattr(scheduler_service, "scheduler", sched)
    yield sched
    sched.shutdown(wait=False)


async def _seed(session, *, duration_days=None, start_date=None, chat_id=42):
    user = await get_or_create_user(session, chat_id)
    return await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg",
                        duration_days=duration_days, start_date=start_date,
                        dose_times=[time(8, 0), time(20, 0)])],
    )


# --- Repository loader (Phase 3d) -------------------------------------------------------


async def test_get_prescription_for_scheduling_loads_tree(session):
    prescription = await _seed(session)
    loaded = await get_prescription_for_scheduling(session, prescription.id)
    assert loaded is not None
    assert len(loaded.medications) == 1
    assert len(loaded.medications[0].dose_times) == 2

    assert await get_prescription_for_scheduling(session, 999999) is None


# --- Schedule (Phase 3b) -----------------------------------------------------------------


async def test_schedule_creates_jobs_and_persists_ids(test_scheduler, session):
    prescription = await _seed(session)
    await schedule_prescription_reminders(session, prescription.id)

    for medication in prescription.medications:
        for dose_time in medication.dose_times:
            job = test_scheduler.get_job(f"dose:{dose_time.id}")
            assert job is not None
            assert dose_time.apscheduler_job_id == f"dose:{dose_time.id}"


async def test_schedule_computes_end_date_from_duration(test_scheduler, session):
    prescription = await _seed(session, duration_days=5, start_date=date(2026, 7, 6))
    await schedule_prescription_reminders(session, prescription.id)

    # dose_times[1] is the 20:00 dose -- the last one due to fire on the final day.
    dose_time = prescription.medications[0].dose_times[1]
    job = test_scheduler.get_job(f"dose:{dose_time.id}")
    tzinfo = job.trigger.end_date.tzinfo
    assert job.trigger.end_date == datetime.combine(date(2026, 7, 10), time.max, tzinfo=tzinfo)

    # Prove end_date's time-of-day component (time.max, not time.min) is load-bearing:
    # the 20:00 dose on day 5 (the last day of a 5-day course starting day 1) must
    # still be reachable. If end_date were computed at time.min instead, this fire
    # would fall AFTER the cutoff and the final day's evening dose would silently
    # never fire -- a regression `.date()`-only assertions would not catch.
    last_fire = job.trigger.get_next_fire_time(None, datetime.combine(date(2026, 7, 10), time(19, 59), tzinfo=tzinfo))
    assert last_fire is not None
    assert last_fire.date() == date(2026, 7, 10)
    assert last_fire.time().replace(second=0, microsecond=0) == time(20, 0)


async def test_schedule_indefinite_when_duration_none(test_scheduler, session):
    prescription = await _seed(session, duration_days=None)
    await schedule_prescription_reminders(session, prescription.id)

    dose_time = prescription.medications[0].dose_times[0]
    job = test_scheduler.get_job(f"dose:{dose_time.id}")
    assert job.trigger.end_date is None


async def test_schedule_uses_today_when_start_date_none(test_scheduler, session):
    prescription = await _seed(session, start_date=None)
    await schedule_prescription_reminders(session, prescription.id)

    dose_time = prescription.medications[0].dose_times[0]
    job = test_scheduler.get_job(f"dose:{dose_time.id}")
    assert job.trigger.start_date.date() == date.today()


async def test_reschedule_replaces_existing(test_scheduler, session):
    prescription = await _seed(session)
    await schedule_prescription_reminders(session, prescription.id)
    await schedule_prescription_reminders(session, prescription.id)   # must not raise

    jobs = test_scheduler.get_jobs()
    dose_time_ids = {dt.id for m in prescription.medications for dt in m.dose_times}
    assert len(jobs) == len(dose_time_ids)


async def test_job_callback_is_top_level_and_args_picklable(test_scheduler, session):
    prescription = await _seed(session)
    await schedule_prescription_reminders(session, prescription.id)

    dose_time = prescription.medications[0].dose_times[0]
    job = test_scheduler.get_job(f"dose:{dose_time.id}")
    assert job.func is scheduler_service.fire_dose_reminder
    assert job.args == (dose_time.id,)
    # Persistence constraint (R1): SQLAlchemyJobStore pickles the whole Job, which in
    # turn resolves `func` via obj_to_ref() -- a lambda/closure/bound-method callback
    # raises here even though `job.args` alone (a plain int tuple) is always trivially
    # picklable. Pickling only `args` would pass for a non-addressable callback too.
    pickle.dumps(job)


# --- Cancel (Phase 3b) -------------------------------------------------------------------


async def test_cancel_removes_jobs_and_nulls_ids(test_scheduler, session):
    prescription = await _seed(session)
    await schedule_prescription_reminders(session, prescription.id)
    await cancel_prescription_reminders(session, prescription.id)

    for medication in prescription.medications:
        for dose_time in medication.dose_times:
            assert test_scheduler.get_job(f"dose:{dose_time.id}") is None
            assert dose_time.apscheduler_job_id is None


async def test_cancel_is_safe_when_job_missing(test_scheduler, session):
    prescription = await _seed(session)
    await schedule_prescription_reminders(session, prescription.id)

    first_dose_time = prescription.medications[0].dose_times[0]
    test_scheduler.remove_job(f"dose:{first_dose_time.id}")   # manually remove one job

    await cancel_prescription_reminders(session, prescription.id)   # must not raise

    for medication in prescription.medications:
        for dose_time in medication.dose_times:
            assert dose_time.apscheduler_job_id is None


async def test_cancel_noop_when_never_scheduled(test_scheduler, session):
    prescription = await _seed(session)
    await cancel_prescription_reminders(session, prescription.id)   # must not raise

    for medication in prescription.medications:
        for dose_time in medication.dose_times:
            assert dose_time.apscheduler_job_id is None
    assert test_scheduler.get_jobs() == []


# --- Fire stub + seam (Phase 3b) ----------------------------------------------------------


async def test_fire_dose_reminder_logs_only(caplog):
    with caplog.at_level("INFO"):
        result = await fire_dose_reminder(1)
    assert result is None
    assert any("Dose reminder fired" in record.message for record in caplog.records)


def test_scheduler_service_has_no_notifier_or_stats_import():
    """mirrors Phase-2's test_confirm_does_not_touch_scheduler."""
    import ast

    with open(scheduler_service.__file__, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())

    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)

    assert not any("notifier" in module for module in imported_modules)
    assert not any("stats" in module for module in imported_modules)
