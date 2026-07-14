# Phase 6a — Repository: loaders + soft-delete + dosage/time updates

**File owned:** `bot/db/repository.py` (additions only — no existing function is modified).

## Add imports

`Prescription` is already imported. Add `time` is already imported (used by `add_dose_time`). No new
top-level imports needed beyond what's already present (`select`, `func`, `update`, `selectinload`).

## Functions to add (append near the other `Medication`/`Prescription` helpers, before the
`MedicationAdherence`/`AdherenceStats` section)

```python
async def get_active_medications_for_user(session: AsyncSession, user_id: int) -> list[Medication]:
    """Load medications for `user_id` that are both `is_active` AND belong to a CONFIRMED
    prescription, with `dose_times` eager-loaded, ordered by name.

    `Medication.is_active` defaults True at creation (create_prescription_with_medications) --
    before Confirm/Edit/Discard resolves the prescription -- so `is_active` alone cannot
    distinguish "confirmed & scheduled" from "still pending_confirm". The join on
    `Prescription.status` closes that gap (plan R3)."""
    result = await session.execute(
        select(Medication)
        .join(Prescription, Medication.prescription_id == Prescription.id)
        .where(
            Medication.user_id == user_id,
            Medication.is_active == True,  # noqa: E712 -- SQLAlchemy column comparison, not a Python bool check
            Prescription.status == "confirmed",
        )
        .options(selectinload(Medication.dose_times))
        .order_by(Medication.name)
    )
    return list(result.scalars().all())


async def get_medication_with_owner(session: AsyncSession, medication_id: int) -> Medication | None:
    """Load a Medication by id with `dose_times`, `user`, and `prescription` eager-loaded, for the
    ownership + confirmed-status re-checks in the `med:delete:` callback and `/editmed` (plan R2/R3).
    Returns None if no such medication exists."""
    result = await session.execute(
        select(Medication)
        .where(Medication.id == medication_id)
        .options(
            selectinload(Medication.dose_times),
            selectinload(Medication.user),
            selectinload(Medication.prescription),
        )
    )
    return result.scalar_one_or_none()


async def get_medication_for_scheduling(session: AsyncSession, medication_id: int) -> Medication | None:
    """Load a Medication by id with `dose_times` eager-loaded, for scheduler_service's
    medication-scoped cancel/schedule (mirrors `get_prescription_for_scheduling`, scoped to one
    medication instead of a whole prescription). Returns None if absent."""
    result = await session.execute(
        select(Medication)
        .where(Medication.id == medication_id)
        .options(selectinload(Medication.dose_times))
    )
    return result.scalar_one_or_none()


async def deactivate_medication(session: AsyncSession, medication_id: int) -> Medication | None:
    """Soft-delete: `is_active -> False` and commit. Returns the refreshed Medication, or None if
    not found. Idempotent -- calling this on an already-inactive medication just re-commits False
    (caller guards the repeat-tap case at the handler level, plan R7)."""
    medication = await session.get(Medication, medication_id)
    if medication is None:
        return None
    medication.is_active = False
    await session.commit()
    await session.refresh(medication)
    return medication


async def update_medication_dosage(session: AsyncSession, medication_id: int, dosage: str) -> Medication | None:
    """Update a Medication's dosage text and commit. Returns the refreshed Medication, or None if
    not found. No scheduler impact -- dosage is display-only text, not a scheduling input."""
    medication = await session.get(Medication, medication_id)
    if medication is None:
        return None
    medication.dosage = dosage
    await session.commit()
    await session.refresh(medication)
    return medication


async def update_dose_time(session: AsyncSession, dose_time_id: int, time_of_day: time) -> DoseTime | None:
    """Update a DoseTime's `time_of_day` IN PLACE (same id) and commit. Returns the refreshed
    DoseTime, or None if not found. Mutating in place (never delete-and-recreate) is what keeps this
    safe against the same DoseLog-FK concern as D1: the row, and any DoseLog referencing it, is
    never deleted. Caller (handler) is responsible for cancelling + rescheduling the owning
    medication's APScheduler jobs after this commits (plan R4)."""
    dose_time = await session.get(DoseTime, dose_time_id)
    if dose_time is None:
        return None
    dose_time.time_of_day = time_of_day
    await session.commit()
    await session.refresh(dose_time)
    return dose_time
```

## Non-goals

- Do not touch `delete_medication` (existing Phase-0 hard-delete helper) — it stays as-is, unused by
  any handler, exercised only by `tests/test_repository.py`'s existing cascade-delete proof.
- Do not add a generic `update_medication(**kwargs)` — YAGNI; only the two fields Phase 6 needs
  (`dosage`, one `DoseTime.time_of_day`) get dedicated setters, matching the existing
  one-purpose-per-function style in this file.

## Verify

- `pytest tests/test_repository.py -v` still green (no existing function touched).
- New unit coverage lands in 6e (`tests/test_medications_repository.py`), not here — 6a is
  implementation only.
