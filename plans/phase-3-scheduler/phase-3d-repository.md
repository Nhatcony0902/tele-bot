# Phase 3d — Repository Scheduling Loader

**Effort:** S · **Blocked by:** none (additive) · **Blocks:** 3b (which calls it) · **Parallel-safe with:** 3a

Follows the file's stated YAGNI pattern. Add **exactly one** loader the scheduler service needs to
turn a confirmed prescription into jobs: a query that eager-loads `medications → dose_times` (each
`DoseTime`'s `time_of_day` + `id`, and the parent `Medication`'s `start_date` / `duration_days`).

The 8 existing functions are **left untouched** — Phase 1/2 tests depend on them. In particular the
existing `get_prescription_with_medications` (loads `user` + `medications`, **not** dose_times) is
**not** modified: changing its eager-load set would ripple into Phase 2's confirm handler.

## File owned

- `bot/db/repository.py` (additions only)

## Addition

```python
# `selectinload` is already imported at module top (used by get_prescription_with_medications).

async def get_prescription_for_scheduling(
    session: AsyncSession, prescription_id: int
) -> Prescription | None:
    """Load a Prescription with its `medications` and each medication's `dose_times`
    eager-loaded, for the scheduler to build one CronTrigger job per DoseTime.

    Distinct from `get_prescription_with_medications` (which loads `user` for the
    ownership check, not dose_times) — scheduling needs dose_times + each
    medication's start_date/duration_days, not the user. Returns None if absent."""
    result = await session.execute(
        select(Prescription)
        .where(Prescription.id == prescription_id)
        .options(selectinload(Prescription.medications).selectinload(Medication.dose_times))
    )
    return result.scalar_one_or_none()
```

### Implementation notes

- **Nested `selectinload`** (`Prescription.medications` → `Medication.dose_times`) loads the whole
  tree in two queries with no lazy-load on the async session at scheduling time.
- **No scheduler import here.** This is pure DB access — the repository stays a side-effect-free
  CRUD layer (its charter). The scheduling *logic* lives in `scheduler_service.py` (3b), which
  imports this loader (one-directional: repo never imports the service).
- Return `None` (not raise) on a missing id — the service maps `None` to a logged no-op (a confirmed
  prescription always exists at the call site, so `None` is a defensive guard, not a normal path).
- `duration_days` / `start_date` may be `None` per the schema — the service handles both
  (indefinite `end_date` / `start = date.today()`); this loader just surfaces them.

## Verification

Covered by `tests/test_scheduler_service.py` (Phase 3f): seed a prescription with 2 medications and
3 dose_times; assert `get_prescription_for_scheduling` returns the row with `.medications` and each
`.dose_times` populated (no lazy-load error), and `None` for an unknown id.

```bash
pytest tests/test_scheduler_service.py -v
```

## Rollback

Delete the added `get_prescription_for_scheduling` function; existing functions and Phase 1/2 tests
unaffected (nothing imports it until 3b).
