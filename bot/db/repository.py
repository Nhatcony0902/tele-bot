"""Thin async CRUD helpers.

Only implements what Phase 0 needs: `get_or_create_user` for the `/start` handler,
plus `create_medication` / `add_dose_time` / `delete_medication` so
`tests/test_repository.py` can prove the DB-level cascade delete works. No generic
base-repository abstraction and no CRUD for tables nothing touches yet (YAGNI) —
more methods land alongside the handlers that need them.
"""

from dataclasses import dataclass, field
from datetime import date, time

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.db.models import DoseTime, Medication, Prescription, User


async def get_or_create_user(session: AsyncSession, chat_id: int) -> User:
    """Return the User for `chat_id`, creating it (with default timezone) if absent."""
    result = await session.execute(select(User).where(User.telegram_chat_id == chat_id))
    user = result.scalar_one_or_none()
    if user is not None:
        return user

    user = User(telegram_chat_id=chat_id)
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def create_medication(session: AsyncSession, user_id: int, name: str, **kwargs) -> Medication:
    """Create and persist a Medication for `user_id`."""
    medication = Medication(user_id=user_id, name=name, **kwargs)
    session.add(medication)
    await session.commit()
    await session.refresh(medication)
    return medication


async def add_dose_time(session: AsyncSession, medication_id: int, time_of_day: time) -> DoseTime:
    """Create and persist a DoseTime for `medication_id`."""
    dose_time = DoseTime(medication_id=medication_id, time_of_day=time_of_day)
    session.add(dose_time)
    await session.commit()
    await session.refresh(dose_time)
    return dose_time


async def delete_medication(session: AsyncSession, medication_id: int) -> None:
    """Delete a Medication by id. Child DoseTimes cascade at the database level."""
    medication = await session.get(Medication, medication_id)
    if medication is not None:
        await session.delete(medication)
        await session.commit()


@dataclass
class MedicationSpec:
    """Resolved, DB-ready medication (handler maps ExtractedMedication -> this,
    including concrete dose_times). Keeps repository free of the pydantic schema."""

    name: str
    dosage: str | None = None
    meal_relation: str | None = None
    duration_days: int | None = None
    start_date: date | None = None
    notes: str | None = None
    dose_times: list[time] = field(default_factory=list)


async def create_prescription_with_medications(
    session: AsyncSession,
    user_id: int,
    prescribed_date: date | None,
    doctor_note: str | None,
    medications: list[MedicationSpec],
) -> Prescription:
    """Atomically create a Prescription (status defaults to 'pending_confirm') with its
    Medication rows and each medication's DoseTime rows, in a single commit. Returns the
    refreshed Prescription."""
    prescription = Prescription(
        user_id=user_id,
        prescribed_date=prescribed_date,
        doctor_note=doctor_note,
    )
    prescription.medications = [
        Medication(
            user_id=user_id,
            name=spec.name,
            dosage=spec.dosage,
            meal_relation=spec.meal_relation,
            duration_days=spec.duration_days,
            start_date=spec.start_date,
            notes=spec.notes,
            dose_times=[DoseTime(time_of_day=time_of_day) for time_of_day in spec.dose_times],
        )
        for spec in medications
    ]

    session.add(prescription)
    await session.commit()
    await session.refresh(prescription, attribute_names=["medications"])
    for medication in prescription.medications:
        await session.refresh(medication, attribute_names=["dose_times"])
    return prescription


async def get_prescription_with_medications(
    session: AsyncSession, prescription_id: int
) -> Prescription | None:
    """Load a Prescription by id with its `user` and `medications` eager-loaded.

    Eager-loads `user` so the callback handler can enforce ownership (D2) and
    `medications` so a discard can flip is_active without a lazy-load on the async
    session. Returns None if no such prescription exists (handler → neutral answer)."""
    result = await session.execute(
        select(Prescription)
        .where(Prescription.id == prescription_id)
        .options(selectinload(Prescription.user), selectinload(Prescription.medications))
    )
    return result.scalar_one_or_none()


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


async def confirm_prescription(session: AsyncSession, prescription_id: int) -> Prescription | None:
    """Flip status pending_confirm -> confirmed and commit. Returns the refreshed
    Prescription, or None if not found. Does NOT schedule anything (Phase 3/4)."""
    prescription = await session.get(Prescription, prescription_id)
    if prescription is None:
        return None
    prescription.status = "confirmed"
    await session.commit()
    await session.refresh(prescription)
    return prescription


async def discard_prescription(session: AsyncSession, prescription_id: int) -> Prescription | None:
    """Soft-delete: status -> discarded AND is_active=False on every child Medication,
    in one commit. Returns the refreshed Prescription, or None if not found.

    The Prescription.medications relationship has no cascade for is_active, so the
    child update is an explicit bulk UPDATE. Nothing is physically deleted (auditable)."""
    prescription = await session.get(Prescription, prescription_id)
    if prescription is None:
        return None
    prescription.status = "discarded"
    await session.execute(
        update(Medication)
        .where(Medication.prescription_id == prescription_id)
        .values(is_active=False)
    )
    await session.commit()
    await session.refresh(prescription)
    return prescription
