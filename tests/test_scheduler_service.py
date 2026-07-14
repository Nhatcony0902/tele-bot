"""Scheduler service tests (Phase 3).

Swaps in a fresh in-memory APScheduler (MemoryJobStore) per test via monkeypatch so
jobs never leak across tests or touch the real persistent `jobs.sqlite`. Reuses the
`conftest.py` temp-file-SQLite `session` fixture + repository seeding helper, same
pattern as `tests/test_repository.py`.
"""

import pickle
from datetime import date, datetime, time, timedelta
from unittest.mock import AsyncMock

import pytest_asyncio
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from sqlalchemy import select

from bot.config import settings
from bot.db.models import DoseLog
from bot.db.repository import (
    MedicationSpec,
    create_dose_log,
    create_prescription_with_medications,
    get_or_create_user,
    get_prescription_for_scheduling,
    update_dose_time,
)
from bot.services import scheduler_service
from bot.services.scheduler_service import (
    cancel_medication_reminders,
    cancel_prescription_reminders,
    check_missed_dose,
    fire_dose_reminder,
    schedule_medication_reminders,
    schedule_prescription_reminders,
)
from tests.test_prescription_handler import _SessionLocalStub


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


# --- Medication-scoped schedule / cancel (Phase 6b) --------------------------------------


async def _seed_two_meds(session, chat_id=42):
    """A confirmed prescription with TWO medications, so medication-scoping can be proven
    (a bug that scheduled/cancelled the whole prescription would touch both)."""
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [
            MedicationSpec(name="Amoxicillin", dosage="500mg", dose_times=[time(8, 0), time(20, 0)]),
            MedicationSpec(name="Ibuprofen", dosage="200mg", dose_times=[time(12, 0)]),
        ],
    )
    return rx.medications[0], rx.medications[1]


async def test_schedule_medication_reminders_creates_jobs_for_one_medication(test_scheduler, session):
    med0, med1 = await _seed_two_meds(session)
    await schedule_medication_reminders(session, med0.id)

    for dose_time in med0.dose_times:
        assert test_scheduler.get_job(f"dose:{dose_time.id}") is not None
    # med1 was NOT scheduled -- proves the scoping is real, not whole-prescription.
    for dose_time in med1.dose_times:
        assert test_scheduler.get_job(f"dose:{dose_time.id}") is None


async def test_cancel_medication_reminders_removes_only_that_medications_jobs(test_scheduler, session):
    med0, med1 = await _seed_two_meds(session)
    await schedule_medication_reminders(session, med0.id)
    await schedule_medication_reminders(session, med1.id)

    await cancel_medication_reminders(session, med0.id)

    for dose_time in med0.dose_times:
        assert test_scheduler.get_job(f"dose:{dose_time.id}") is None
        assert dose_time.apscheduler_job_id is None
    for dose_time in med1.dose_times:
        assert test_scheduler.get_job(f"dose:{dose_time.id}") is not None
        assert dose_time.apscheduler_job_id is not None


async def test_cancel_medication_reminders_safe_when_job_missing(test_scheduler, session):
    med0, _ = await _seed_two_meds(session)
    await schedule_medication_reminders(session, med0.id)
    test_scheduler.remove_job(f"dose:{med0.dose_times[0].id}")   # manually remove one

    await cancel_medication_reminders(session, med0.id)   # must not raise

    for dose_time in med0.dose_times:
        assert dose_time.apscheduler_job_id is None


async def test_cancel_medication_reminders_noop_when_never_scheduled(test_scheduler, session):
    med0, _ = await _seed_two_meds(session)
    await cancel_medication_reminders(session, med0.id)   # must not raise
    assert test_scheduler.get_jobs() == []


async def test_schedule_medication_reminders_rebuilds_trigger_with_new_time(test_scheduler, session):
    """Plan R4 -- editing a dose time then rescheduling must rebuild the CronTrigger at the NEW
    wall-clock time, not the old one."""
    med0, _ = await _seed_two_meds(session)
    await schedule_medication_reminders(session, med0.id)

    dose_time = med0.dose_times[0]  # originally 08:00
    await update_dose_time(session, dose_time.id, time(9, 30))
    await cancel_medication_reminders(session, med0.id)
    await schedule_medication_reminders(session, med0.id)

    job = test_scheduler.get_job(f"dose:{dose_time.id}")
    assert job is not None
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert fields["hour"] == "9"
    assert fields["minute"] == "30"


async def test_schedule_medication_reminders_missing_medication_is_noop(test_scheduler, session):
    await schedule_medication_reminders(session, 999999)   # must not raise
    assert test_scheduler.get_jobs() == []


# --- Fire body (Phase 4e) -----------------------------------------------------------------


async def test_fire_creates_dose_log_and_sends(monkeypatch, test_scheduler, session):
    prescription = await _seed(session, chat_id=42)
    dose_time = prescription.medications[0].dose_times[0]
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))
    send_spy = AsyncMock(return_value=True)
    monkeypatch.setattr("bot.services.notifier.send_dose_reminder", send_spy)

    await fire_dose_reminder(dose_time.id)

    result = await session.execute(select(DoseLog).where(DoseLog.dose_time_id == dose_time.id))
    dose_logs = result.scalars().all()
    assert len(dose_logs) == 1
    assert dose_logs[0].status == "pending"

    send_spy.assert_awaited_once()
    call_args = send_spy.call_args[0]
    assert call_args[0] == 42
    assert call_args[1] == dose_logs[0].id
    assert call_args[2].startswith("⏰ Đến giờ uống: Amoxicillin")


async def test_fire_schedules_missed_check(monkeypatch, test_scheduler, session):
    prescription = await _seed(session)
    dose_time = prescription.medications[0].dose_times[0]
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))
    monkeypatch.setattr("bot.services.notifier.send_dose_reminder", AsyncMock(return_value=True))

    await fire_dose_reminder(dose_time.id)

    result = await session.execute(select(DoseLog).where(DoseLog.dose_time_id == dose_time.id))
    dose_log = result.scalars().one()

    job = test_scheduler.get_job(f"missed:{dose_log.id}")
    assert job is not None
    assert isinstance(job.trigger, DateTrigger)
    run_date = job.trigger.run_date
    # Compare in the SAME tz-aware frame the fire code uses (plan R7) -- comparing
    # naive local `datetime.now()` against a Ho_Chi_Minh-anchored run_date would be
    # wrong whenever the test-runner's system tz differs from DEFAULT_TIMEZONE.
    expected = datetime.now(run_date.tzinfo) + timedelta(minutes=settings.MISSED_DOSE_GRACE_MINUTES)
    assert abs((run_date - expected).total_seconds()) < 10


async def test_fire_skips_inactive_medication(monkeypatch, test_scheduler, session):
    prescription = await _seed(session)
    medication = prescription.medications[0]
    medication.is_active = False
    await session.commit()
    dose_time = medication.dose_times[0]
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))
    send_spy = AsyncMock(return_value=True)
    monkeypatch.setattr("bot.services.notifier.send_dose_reminder", send_spy)

    await fire_dose_reminder(dose_time.id)

    result = await session.execute(select(DoseLog).where(DoseLog.dose_time_id == dose_time.id))
    assert result.scalars().all() == []
    send_spy.assert_not_awaited()
    assert test_scheduler.get_jobs() == []


async def test_fire_continues_when_send_fails(monkeypatch, test_scheduler, session):
    prescription = await _seed(session)
    dose_time = prescription.medications[0].dose_times[0]
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))
    monkeypatch.setattr("bot.services.notifier.send_dose_reminder", AsyncMock(return_value=False))

    await fire_dose_reminder(dose_time.id)

    result = await session.execute(select(DoseLog).where(DoseLog.dose_time_id == dose_time.id))
    dose_log = result.scalars().one()
    assert test_scheduler.get_job(f"missed:{dose_log.id}") is not None


# --- Missed-check (Phase 4e) ---------------------------------------------------------------


async def test_check_missed_dose_marks_pending_missed(monkeypatch, session):
    prescription = await _seed(session)
    dose_time = prescription.medications[0].dose_times[0]
    dose_log = await create_dose_log(session, dose_time.id, datetime.now())
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))

    await check_missed_dose(dose_log.id)

    refreshed = await session.get(DoseLog, dose_log.id)
    assert refreshed.status == "missed"


async def test_check_missed_dose_idempotent_when_taken(monkeypatch, session):
    prescription = await _seed(session)
    dose_time = prescription.medications[0].dose_times[0]
    dose_log = await create_dose_log(session, dose_time.id, datetime.now())
    dose_log.status = "taken"
    await session.commit()
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))

    await check_missed_dose(dose_log.id)

    refreshed = await session.get(DoseLog, dose_log.id)
    assert refreshed.status == "taken"


async def test_check_missed_dose_missing_is_noop(monkeypatch, session):
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))
    await check_missed_dose(999999)   # must not raise


async def test_missed_job_callback_is_top_level_and_picklable(monkeypatch, test_scheduler, session):
    prescription = await _seed(session)
    dose_time = prescription.medications[0].dose_times[0]
    monkeypatch.setattr(scheduler_service, "AsyncSessionLocal", _SessionLocalStub(session))
    monkeypatch.setattr("bot.services.notifier.send_dose_reminder", AsyncMock(return_value=True))

    await fire_dose_reminder(dose_time.id)

    result = await session.execute(select(DoseLog).where(DoseLog.dose_time_id == dose_time.id))
    dose_log = result.scalars().one()

    job = test_scheduler.get_job(f"missed:{dose_log.id}")
    assert job.func is scheduler_service.check_missed_dose
    assert job.args == (dose_log.id,)
    pickle.dumps(job)


def test_scheduler_service_defers_notifier_import():
    """Retargeted (Phase 4, plan R6): notifier is now a DEFERRED import inside
    fire_dose_reminder -- module-top stays free of it. stats stays absent everywhere."""
    import ast

    with open(scheduler_service.__file__, encoding="utf-8") as fh:
        source = fh.read()
        tree = ast.parse(source)

    top_level_modules: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_level_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level_modules.add(node.module)
            top_level_modules.update(alias.name for alias in node.names)

    assert not any("notifier" in module for module in top_level_modules)

    all_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            all_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            all_modules.add(node.module)
            all_modules.update(alias.name for alias in node.names)

    assert not any("stats" in module for module in all_modules)
    assert any("notifier" in module for module in all_modules)   # deferred import inside fire_dose_reminder
