# Phase 4b — Repository dose-log lifecycle

**Effort:** S · **Blocked by:** none (additive) · **Blocks:** 4c (Taken handler), 4e (fire body) · **Parallel-safe with:** 4a

Follows the file's stated YAGNI charter (thin async functions, no repository class). Add **6** thin
functions for the dose-log lifecycle. The existing functions are **left untouched** — Phase 1/2/3
tests depend on them.

## File owned

- `bot/db/repository.py` (additions only)

## Additions

```python
# `DoseLog` must be added to the existing `from bot.db.models import ...` line.
# `selectinload` + `select` + `datetime` are already imported at module top.

async def get_dose_time_for_reminder(
    session: AsyncSession, dose_time_id: int
) -> DoseTime | None:
    """Load a DoseTime with its `medication` and that medication's `user` eager-loaded,
    for `fire_dose_reminder` to build + address the reminder message.

    Eager-loads medication (name/dosage/meal_relation/is_active) and user
    (telegram_chat_id) so the fire job never lazy-loads on its own session.
    Returns None if the DoseTime no longer exists (fire → defensive no-op)."""
    result = await session.execute(
        select(DoseTime)
        .where(DoseTime.id == dose_time_id)
        .options(selectinload(DoseTime.medication).selectinload(Medication.user))
    )
    return result.scalar_one_or_none()


async def create_dose_log(
    session: AsyncSession, dose_time_id: int, scheduled_at: datetime
) -> DoseLog:
    """Create and persist a DoseLog for one fire (status defaults to 'pending')."""
    dose_log = DoseLog(dose_time_id=dose_time_id, scheduled_at=scheduled_at)
    session.add(dose_log)
    await session.commit()
    await session.refresh(dose_log)
    return dose_log


async def get_dose_log(session: AsyncSession, dose_log_id: int) -> DoseLog | None:
    """Load a DoseLog by id (no eager relationships). Used by `check_missed_dose`
    for its status re-check. Returns None if absent."""
    return await session.get(DoseLog, dose_log_id)


async def get_dose_log_with_owner(
    session: AsyncSession, dose_log_id: int
) -> DoseLog | None:
    """Load a DoseLog with `dose_time → medication → user` eager-loaded, so the
    Taken-button handler can enforce chat-id ownership (D1=A) without a lazy-load.
    Returns None if absent (handler → neutral answer).

    D1=B: not needed — drop this loader and have the handler use `get_dose_log`."""
    result = await session.execute(
        select(DoseLog)
        .where(DoseLog.id == dose_log_id)
        .options(
            selectinload(DoseLog.dose_time)
            .selectinload(DoseTime.medication)
            .selectinload(Medication.user)
        )
    )
    return result.scalar_one_or_none()


async def mark_dose_taken(session: AsyncSession, dose_log_id: int) -> DoseLog | None:
    """Flip a DoseLog to status 'taken' with taken_at=now and commit. Returns the
    refreshed DoseLog, or None if not found. Caller (handler) does the idempotency
    guard (only calls this when status == 'pending')."""
    dose_log = await session.get(DoseLog, dose_log_id)
    if dose_log is None:
        return None
    dose_log.status = "taken"
    dose_log.taken_at = datetime.now()
    await session.commit()
    await session.refresh(dose_log)
    return dose_log


async def mark_dose_missed(session: AsyncSession, dose_log_id: int) -> DoseLog | None:
    """Flip a DoseLog to status 'missed' and commit. Unconditional setter — the
    idempotency re-check (only flip if still 'pending') lives in `check_missed_dose`
    so the race guard is visible in the job body (plan R2). Returns None if absent."""
    dose_log = await session.get(DoseLog, dose_log_id)
    if dose_log is None:
        return None
    dose_log.status = "missed"
    await session.commit()
    await session.refresh(dose_log)
    return dose_log
```

### Implementation notes

- **No scheduler / notifier import here** — pure DB access; the repository stays a side-effect-free
  CRUD layer (its charter). The fire/missed *logic* lives in `scheduler_service.py` (4e).
- `datetime.now()` is **naive local wall-clock**, matching the models' documented convention (all
  `DateTime` columns store timezone-naive local values).
- `mark_dose_taken` / `mark_dose_missed` re-`get` by id (rather than taking the ORM object) to match
  the established `confirm_prescription` idiom — the handler/job pass the id.
- **D1=B delta:** omit `get_dose_log_with_owner` (5 functions instead of 6).

## Verification

Covered by `tests/test_scheduler_service.py` (fire/missed) and `tests/test_dose_log_handler.py`
(taken) in 4g. Quick smoke:

```bash
python -c "from bot.db import repository as r; print(r.create_dose_log, r.mark_dose_taken, r.mark_dose_missed)"
pytest tests/ -v
```

## Rollback

Delete the 6 added functions + the `DoseLog` addition to the models import line. Existing functions +
Phase 1/2/3 tests unaffected (nothing imports them until 4c/4e).
