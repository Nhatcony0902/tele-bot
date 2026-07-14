# Phase 6b — Scheduler: medication-scoped cancel/schedule + shared-loop extraction

**File owned:** `bot/services/scheduler_service.py` (additions + one pure, behavior-preserving
refactor of the existing `schedule_prescription_reminders`).

## Step 1 — extract `_schedule_one_medication` (pure refactor, no behavior change)

Current `schedule_prescription_reminders` body loops over `prescription.medications` and, per
medication, computes `start`/`end_date`/`start_date` then loops over `medication.dose_times` adding
one `CronTrigger` job each. Extract everything from `start = medication.start_date or date.today()`
through the `dose_time.apscheduler_job_id = job_id` line into a new top-level function:

```python
def _schedule_one_medication(medication: Medication) -> None:
    """Create/replace one recurring CronTrigger reminder job per DoseTime of `medication`,
    persisting each job id on DoseTime.apscheduler_job_id. Extracted from
    schedule_prescription_reminders's per-medication loop body (plan 6b) so
    schedule_medication_reminders can reuse the identical start/end-date + misfire-grace
    construction without duplicating it. Caller commits; this function only mutates in-memory
    ORM attributes + calls scheduler.add_job."""
    start = medication.start_date or date.today()
    if medication.duration_days is not None:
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
            args=[dose_time.id],
            replace_existing=True,
            misfire_grace_time=settings.MISFIRE_GRACE_TIME_SECONDS,
        )
        dose_time.apscheduler_job_id = job_id
```

Then `schedule_prescription_reminders` becomes:

```python
async def schedule_prescription_reminders(session: AsyncSession, prescription_id: int) -> None:
    """Create/replace one recurring CronTrigger reminder job per DoseTime of a confirmed
    prescription... [existing docstring unchanged]"""
    prescription = await get_prescription_for_scheduling(session, prescription_id)
    if prescription is None:
        logger.warning("schedule_prescription_reminders: prescription %s not found", prescription_id)
        return

    for medication in prescription.medications:
        _schedule_one_medication(medication)

    await session.commit()
    logger.info("Scheduled reminders for prescription %s", prescription_id)
```

**This must produce byte-for-byte identical scheduling behavior to the pre-refactor version** — same
`CronTrigger` args, same `replace_existing=True`, same `misfire_grace_time`, same
`dose_time.apscheduler_job_id` assignment, same single `await session.commit()` at the end. Run
`pytest tests/test_scheduler_service.py -v` immediately after this step, before writing any new code,
to prove the refactor is behavior-preserving.

## Step 2 — add medication-scoped functions

```python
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


async def schedule_medication_reminders(session: AsyncSession, medication_id: int) -> None:
    """Create/replace one recurring CronTrigger reminder job per DoseTime for ONE medication
    (not its whole prescription) via the shared _schedule_one_medication helper. Used after
    /editmed changes a DoseTime's time_of_day (plan R4) -- caller is expected to have already
    called cancel_medication_reminders (or rely on replace_existing=True for jobs whose id is
    unchanged; the DB commit from update_dose_time must happen BEFORE this runs so the rebuilt
    CronTrigger reflects the new time)."""
    medication = await get_medication_for_scheduling(session, medication_id)
    if medication is None:
        logger.warning("schedule_medication_reminders: medication %s not found", medication_id)
        return

    _schedule_one_medication(medication)

    await session.commit()
    logger.info("Scheduled reminders for medication %s", medication_id)
```

## Add import

`get_medication_for_scheduling` to the existing `from bot.db.repository import (...)` block.

## Non-goals

- Do not add a single-dose-time-scoped cancel/reschedule — plan explicitly reschedules the whole
  medication's jobs on any dose-time edit (simpler, safe at this bot's scale; see plan's
  resolved-by-convention notes).
- Do not change `cancel_prescription_reminders` / `schedule_prescription_reminders`'s public
  signature or docstring content beyond what Step 1 requires.

## Verify

- `pytest tests/test_scheduler_service.py -v` green **both before and after** Step 2 (before = proves
  Step 1's refactor is behavior-preserving; after = includes 6e's new medication-scoped cases).
