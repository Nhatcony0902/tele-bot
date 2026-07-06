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
bot/services/notifier.py or bot/handlers/stats.py. `fire_dose_reminder` is a
LOGGING-ONLY stub -- Phase 4 fills in the body (send the Telegram message + the
"Taken" button + DoseLog acknowledgment). That stub is the single Phase-4 seam.
"""

import logging
from datetime import date, datetime, time, timedelta

from apscheduler.jobstores.base import JobLookupError
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.db.repository import get_prescription_for_scheduling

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
    """Fire one dose reminder. PHASE 3: logs only. PHASE 4 replaces the body to send
    the Telegram reminder + "Taken" button + create/lookup the DoseLog.

    MUST stay a top-level module function with a picklable int arg (persistence
    constraint) -- do NOT close over the Application or an ORM object. Runs on PTB's
    own asyncio loop via the default AsyncIOExecutor (no run_coroutine_threadsafe)."""
    logger.info("Dose reminder fired for dose_time_id=%s (Phase 4 sends the message)", dose_time_id)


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

    await session.commit()
    logger.info("Scheduled reminders for prescription %s", prescription_id)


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
