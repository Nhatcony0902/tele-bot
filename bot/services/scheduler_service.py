"""Standalone APScheduler singleton for dose-reminder jobs (Phase 3).

A module-level AsyncIOScheduler backed by a PERSISTENT SQLAlchemyJobStore on a
DEDICATED sync SQLite file (settings.JOBS_DATABASE_URL) — entirely separate from
the app's async DATABASE_URL engine in db/session.py. NOT python-telegram-bot's
JobQueue: JobQueue wraps AsyncIOScheduler but is not built for persistent stores
and its jobs are not picklable.

Persistence constraint: SQLAlchemyJobStore pickles the job's function reference +
args. The fire-callback MUST therefore be a TOP-LEVEL module function called with
picklable primitives only (dose_time_id: int) -- never a lambda/bound method, and
never the Application or an ORM object.

Non-goals (enforced, mirrors handlers/confirm.py): imports NOTHING from
bot/services/notifier.py or bot/handlers/stats.py at module top. `fire_dose_reminder`
(Phase 4) creates the DoseLog, sends the reminder, and schedules the missed-check
follow-up -- the notifier is reached via a DEFERRED import inside the function body
(the sanctioned Phase-4 seam-fill), keeping this module's top-level import list free
of a hard notifier dependency.
"""

import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from apscheduler.jobstores.base import JobLookupError
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.db.models import Medication
from bot.db.repository import (
    create_dose_log,
    get_dose_time_for_reminder,
    get_medication_for_scheduling,
    get_prescription_for_scheduling,
    mark_dose_missed,
)
from bot.db.session import AsyncSessionLocal

logger = logging.getLogger(__name__)


# --- job id format (SSOT). One recurring reminder job per DoseTime. ---
def _reminder_job_id(dose_time_id: int) -> str:
    return f"dose:{dose_time_id}"


scheduler = AsyncIOScheduler(
    jobstores={"default": SQLAlchemyJobStore(url=settings.JOBS_DATABASE_URL)},
    timezone=settings.DEFAULT_TIMEZONE,
)


def start_scheduler() -> None:
    """Start the scheduler on the ALREADY-RUNNING asyncio loop (call from main.post_init)."""
    if not scheduler.running:
        scheduler.start()
        logger.info("Scheduler started (jobstore=%s)", settings.JOBS_DATABASE_URL)


def shutdown_scheduler() -> None:
    """Stop the scheduler without blocking on running jobs (call from main.post_shutdown)."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler shut down")


async def fire_dose_reminder(dose_time_id: int) -> None:
    """Fire one dose reminder (Phase 4): create a DoseLog, send the Telegram reminder
    with the "✅ Đã uống" button, and schedule the missed-check follow-up.

    MUST stay a top-level module function with a picklable int arg (persistence
    constraint, plan R3) -- do NOT close over the Application or an ORM object. Runs
    on PTB's own asyncio loop via the default AsyncIOExecutor."""
    # Deferred import (sanctioned Phase-4 seam): keeps this module's TOP-LEVEL import
    # list free of a hard notifier dependency (plan Scope / decoupling seam).
    from bot.services import notifier

    async with AsyncSessionLocal() as session:
        dose_time = await get_dose_time_for_reminder(session, dose_time_id)
        if dose_time is None:
            logger.warning("fire_dose_reminder: dose_time %s not found; skipping", dose_time_id)
            return
        medication = dose_time.medication
        if medication is None or not medication.is_active:
            # Defensive: the discard path normally removes this job; skip if it slipped through.
            logger.info("fire_dose_reminder: dose_time %s medication inactive/missing; skipping", dose_time_id)
            return

        dose_log = await create_dose_log(session, dose_time_id, datetime.now())
        chat_id = medication.user.telegram_chat_id
        text = notifier.format_reminder_text(medication.name, medication.dosage, medication.meal_relation)

    # Send OUTSIDE the session block (no DB handle needed for the send).
    await notifier.send_dose_reminder(chat_id, dose_log.id, text)   # try/except TelegramError is INSIDE (plan R5)

    # Schedule the missed-check regardless of send success (a dose we couldn't remind
    # about still becomes 'missed' after grace). Called from inside this coroutine is
    # safe -- add_job just persists to the jobstore and returns (plan point 4).
    run_date = datetime.now(ZoneInfo(settings.DEFAULT_TIMEZONE)) + timedelta(
        minutes=settings.MISSED_DOSE_GRACE_MINUTES
    )
    scheduler.add_job(
        check_missed_dose,
        trigger=DateTrigger(run_date=run_date),
        id=f"missed:{dose_log.id}",
        args=[dose_log.id],                                    # picklable int ONLY (R3)
        replace_existing=True,                                 # no ConflictingIdError
        misfire_grace_time=settings.MISFIRE_GRACE_TIME_SECONDS,
    )
    logger.info("Fired reminder for dose_time %s (dose_log %s); missed-check at %s", dose_time_id, dose_log.id, run_date)


async def check_missed_dose(dose_log_id: int) -> None:
    """One-shot follow-up: mark a still-pending DoseLog 'missed' after the grace period.

    MUST stay a top-level module function with a picklable int arg (plan R3) -- do NOT
    make it a nested/local function, partial, or lambda. Idempotent AND race-free (plan
    R2): `mark_dose_missed` performs the pending-check and the flip as a single
    conditional UPDATE, so a Taken tap racing this check can never be un-taken by a
    stale read-then-write. Sends no message. The one-shot DateTrigger job auto-removes
    itself after firing."""
    async with AsyncSessionLocal() as session:
        dose_log = await mark_dose_missed(session, dose_log_id)
        if dose_log is None:
            logger.info("check_missed_dose: dose_log %s missing or no longer pending; no change", dose_log_id)
            return
        logger.info("Marked dose_log %s missed (grace elapsed)", dose_log_id)


def _schedule_one_medication(medication: Medication) -> None:
    """Create/replace one recurring CronTrigger reminder job per DoseTime of `medication`,
    persisting each job id on DoseTime.apscheduler_job_id. Extracted from
    schedule_prescription_reminders's per-medication loop body (Phase 6b) so
    schedule_medication_reminders can reuse the identical start/end-date + misfire-grace
    construction without duplicating it. Caller commits; this function only mutates in-memory
    ORM attributes + calls scheduler.add_job."""
    start = medication.start_date or date.today()
    if medication.duration_days is not None:
        # off-by-one: last fire is DAY duration_days, so end on start + (duration-1) days.
        end_date = datetime.combine(start + timedelta(days=medication.duration_days - 1), time.max)
    else:
        end_date = None  # indefinite

    start_date = datetime.combine(start, time.min)

    for dose_time in medication.dose_times:
        job_id = _reminder_job_id(dose_time.id)
        trigger = CronTrigger(
            hour=dose_time.time_of_day.hour,
            minute=dose_time.time_of_day.minute,
            start_date=start_date,
            end_date=end_date,
            timezone=settings.DEFAULT_TIMEZONE,
        )
        scheduler.add_job(
            fire_dose_reminder,
            trigger=trigger,
            id=job_id,
            args=[dose_time.id],                       # picklable int ONLY (R1)
            replace_existing=True,                     # no ConflictingIdError on reschedule (R7)
            misfire_grace_time=settings.MISFIRE_GRACE_TIME_SECONDS,  # generous (R8)
        )
        dose_time.apscheduler_job_id = job_id


async def schedule_prescription_reminders(session: AsyncSession, prescription_id: int) -> None:
    """Create/replace one recurring CronTrigger reminder job per DoseTime of a
    confirmed prescription, and persist each job id on DoseTime.apscheduler_job_id.

    Idempotent: replace_existing=True means a re-confirm/reschedule never raises
    ConflictingIdError. Logs + returns quietly if the prescription is missing."""
    prescription = await get_prescription_for_scheduling(session, prescription_id)
    if prescription is None:
        logger.warning("schedule_prescription_reminders: prescription %s not found", prescription_id)
        return

    for medication in prescription.medications:
        _schedule_one_medication(medication)

    await session.commit()
    logger.info("Scheduled reminders for prescription %s", prescription_id)


async def schedule_medication_reminders(session: AsyncSession, medication_id: int) -> None:
    """Create/replace one recurring CronTrigger reminder job per DoseTime for ONE medication
    (not its whole prescription) via the shared _schedule_one_medication helper. Used after
    /editmed changes a DoseTime's time_of_day (plan R4) -- caller is expected to have already
    called cancel_medication_reminders (or rely on replace_existing=True for jobs whose id is
    unchanged; the DB commit from update_dose_time must happen BEFORE this runs so the rebuilt
    CronTrigger reflects the new time). Logs + returns quietly if the medication is missing."""
    medication = await get_medication_for_scheduling(session, medication_id)
    if medication is None:
        logger.warning("schedule_medication_reminders: medication %s not found", medication_id)
        return

    _schedule_one_medication(medication)

    await session.commit()
    logger.info("Scheduled reminders for medication %s", medication_id)


async def cancel_prescription_reminders(session: AsyncSession, prescription_id: int) -> None:
    """Remove every scheduled reminder job for a prescription and null the stored ids.

    Guards remove_job against JobLookupError (job already gone / never scheduled)
    so a discard of an unscheduled or already-cleared prescription never raises."""
    prescription = await get_prescription_for_scheduling(session, prescription_id)
    if prescription is None:
        logger.warning("cancel_prescription_reminders: prescription %s not found", prescription_id)
        return

    for medication in prescription.medications:
        for dose_time in medication.dose_times:
            if dose_time.apscheduler_job_id is None:
                continue
            try:
                scheduler.remove_job(dose_time.apscheduler_job_id)
            except JobLookupError:
                logger.info("Job %s already gone; nulling stored id", dose_time.apscheduler_job_id)
            dose_time.apscheduler_job_id = None

    await session.commit()
    logger.info("Cancelled reminders for prescription %s", prescription_id)


async def cancel_medication_reminders(session: AsyncSession, medication_id: int) -> None:
    """Remove every scheduled reminder job for one medication's dose_times and null the stored
    ids. Mirrors cancel_prescription_reminders but scoped via get_medication_for_scheduling
    instead of get_prescription_for_scheduling. Guards remove_job against JobLookupError so
    cancelling an unscheduled or already-cleared medication never raises."""
    medication = await get_medication_for_scheduling(session, medication_id)
    if medication is None:
        logger.warning("cancel_medication_reminders: medication %s not found", medication_id)
        return

    for dose_time in medication.dose_times:
        if dose_time.apscheduler_job_id is None:
            continue
        try:
            scheduler.remove_job(dose_time.apscheduler_job_id)
        except JobLookupError:
            logger.info("Job %s already gone; nulling stored id", dose_time.apscheduler_job_id)
        dose_time.apscheduler_job_id = None

    await session.commit()
    logger.info("Cancelled reminders for medication %s", medication_id)
