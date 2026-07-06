# Phase 4e — Fill `fire_dose_reminder` + `check_missed_dose`

**Effort:** M · **Blocked by:** 4a (grace setting), 4b (repo), 4d (notifier) · **Blocks:** 4g · **Parallel-safe with:** 4f

Fill the Phase-3 seam: give `fire_dose_reminder` a real body and add a second top-level picklable job
callback, `check_missed_dose`. This is the analogue of Phase 3's 3b contract hub — but here the public
scheduler surface (`schedule`/`cancel`/`start`/`shutdown`) is **unchanged**; only the two job
callbacks change/appear.

## File owned

- `bot/services/scheduler_service.py`

## Module-top additions (imports)

Add to the existing module-top imports (these are **not** notifier/stats — allowed at module top):

```python
from datetime import timezone  # (if needed) -- prefer zoneinfo for the tz-aware missed run_date
from zoneinfo import ZoneInfo
from apscheduler.triggers.date import DateTrigger

from bot.db.session import AsyncSessionLocal
from bot.db.repository import (
    get_prescription_for_scheduling,   # (existing import — keep)
    get_dose_time_for_reminder,
    create_dose_log,
    get_dose_log,
    mark_dose_missed,
)
```

> **The notifier import stays OUT of the module top** — it is imported **inside** `fire_dose_reminder`
> (deferred), per the plan's decoupling seam. `datetime`/`date`/`time`/`timedelta` are already imported.

## `fire_dose_reminder` — real body (replaces the logging-only stub)

```python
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
```

## `check_missed_dose` — new top-level picklable callback

```python
async def check_missed_dose(dose_log_id: int) -> None:
    """One-shot follow-up: mark a still-pending DoseLog 'missed' after the grace period.

    MUST stay a top-level module function with a picklable int arg (plan R3) -- do NOT
    make it a nested/local function, partial, or lambda. Idempotent (plan R2):
    re-reads status and flips ONLY if still 'pending', so a late-tapped Taken racing
    this check never un-takes a dose. Sends no message. The one-shot DateTrigger job
    auto-removes itself after firing."""
    async with AsyncSessionLocal() as session:
        dose_log = await get_dose_log(session, dose_log_id)
        if dose_log is None:
            logger.warning("check_missed_dose: dose_log %s not found; skipping", dose_log_id)
            return
        if dose_log.status != "pending":
            logger.info("check_missed_dose: dose_log %s already %s; no change", dose_log_id, dose_log.status)
            return
        await mark_dose_missed(session, dose_log_id)
        logger.info("Marked dose_log %s missed (grace elapsed)", dose_log_id)
```

## Non-goals (enforced)

- **No `notifier` import at module top** — only the deferred import inside `fire_dose_reminder`.
- **No `bot/handlers/stats.py` import** anywhere (Phase 5). 4g asserts both (retargeted from the
  Phase-3 import guard, plan R6).
- `schedule_prescription_reminders` / `cancel_prescription_reminders` / `start_scheduler` /
  `shutdown_scheduler` and the `_reminder_job_id` format are **unchanged**.

## Trigger / correctness notes

- **`check_missed_dose` is referenced by name before its `def`** inside `fire_dose_reminder` — fine,
  because `add_job` runs at call time (both are module-level by then). Define `check_missed_dose` in the
  module (order relative to `fire_dose_reminder` is irrelevant at runtime).
- **tz-aware `run_date` (plan R7):** `datetime.now(ZoneInfo(settings.DEFAULT_TIMEZONE))` avoids a naive
  `run_date` being re-localized to a different absolute instant when the server tz ≠ `DEFAULT_TIMEZONE`.
- **`datetime.now()` for `scheduled_at`** is naive local wall-clock, matching the models' convention
  (distinct from the tz-aware `run_date`, which is only for APScheduler's trigger).

## Verification

```bash
python -c "import bot.services.scheduler_service as s; print(s.fire_dose_reminder, s.check_missed_dose)"
pytest tests/test_scheduler_service.py -v
```

## Rollback

Restore `fire_dose_reminder` to its Phase-3 logging-only body; delete `check_missed_dose` and the
`AsyncSessionLocal` / `DateTrigger` / `ZoneInfo` / dose-log-repo imports this sub-phase added. The
scheduler reverts to Phase-3 log-only fires.
