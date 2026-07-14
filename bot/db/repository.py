"""Thin async CRUD helpers.

Only implements what Phase 0 needs: `get_or_create_user` for the `/start` handler,
plus `create_medication` / `add_dose_time` / `delete_medication` so
`tests/test_repository.py` can prove the DB-level cascade delete works. No generic
base-repository abstraction and no CRUD for tables nothing touches yet (YAGNI) —
more methods land alongside the handlers that need them.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.db.models import DoseLog, DoseTime, Medication, Prescription, User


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


async def get_dose_time_for_reminder(
    session: AsyncSession, dose_time_id: int
) -> DoseTime | None:
    """Load a DoseTime with its `medication` and that medication's `user` eager-loaded,
    for `fire_dose_reminder` to build + address the reminder message.

    Eager-loads medication (name/dosage/meal_relation/is_active) and user
    (telegram_chat_id) so the fire job never lazy-loads on its own session.
    Returns None if the DoseTime no longer exists (fire -> defensive no-op)."""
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
    """Load a DoseLog with `dose_time -> medication -> user` eager-loaded, so the
    Taken-button handler can enforce chat-id ownership (D1=A) without a lazy-load.
    Returns None if absent (handler -> neutral answer)."""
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
    """Atomically flip a DoseLog 'pending' -> 'missed' via a single conditional UPDATE
    (status is part of the WHERE clause, not a separate Python-side re-check) -- this
    closes the TOCTOU race against a concurrent Taken tap (plan R2): if another commit
    already moved status away from 'pending' between the caller's read and this call,
    the UPDATE matches zero rows and is a no-op rather than overwriting it. Returns the
    refreshed DoseLog if the flip took effect, or None if absent OR no longer pending."""
    result = await session.execute(
        update(DoseLog)
        .where(DoseLog.id == dose_log_id, DoseLog.status == "pending")
        .values(status="missed")
    )
    await session.commit()
    if result.rowcount == 0:
        return None
    return await session.get(DoseLog, dose_log_id)


@dataclass
class MedicationAdherence:
    """One medication's resolved-dose tally over the stats window. Percentages are
    computed at the format site (handlers/stats.py) -- no derived field is stored."""

    name: str
    taken: int
    missed: int


@dataclass
class AdherenceStats:
    """Adherence result for one user over one window. `per_medication` holds ONLY
    medications with >=1 resolved (taken/missed) log in the window, ordered by name;
    an empty list means 'no data yet'. Overall totals are summed at the format site
    from per_medication (SSOT -- not stored here, no derived field)."""

    per_medication: list[MedicationAdherence]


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


async def get_adherence_stats(
    session: AsyncSession,
    user_id: int,
    window_start: datetime,
    window_end: datetime,
) -> AdherenceStats:
    """Aggregate taken/missed DoseLog counts for `user_id` over DoseLog.scheduled_at
    in the half-open interval [window_start, window_end).

    Counts ONLY status in ('taken','missed') -- pending/skipped are excluded from
    both numerator and denominator (task-fixed adherence formula). Groups by
    Medication.id so a medication appears iff it has >=1 resolved log in the window
    (meds with only pending/skipped logs are naturally absent -- avoids a confusing
    0/0). Scoped to Medication.user_id == user_id so one user never sees another's
    adherence (plan R2). Returns per_medication ordered by medication name."""
    result = await session.execute(
        select(Medication.id, Medication.name, DoseLog.status, func.count())
        .join(DoseTime, DoseTime.medication_id == Medication.id)
        .join(DoseLog, DoseLog.dose_time_id == DoseTime.id)
        .where(
            Medication.user_id == user_id,
            DoseLog.scheduled_at >= window_start,
            DoseLog.scheduled_at < window_end,
            DoseLog.status.in_(("taken", "missed")),
        )
        .group_by(Medication.id, DoseLog.status)
        .order_by(Medication.name)
    )

    tallies: dict[int, MedicationAdherence] = {}
    for med_id, name, status, count in result.all():
        entry = tallies.setdefault(med_id, MedicationAdherence(name=name, taken=0, missed=0))
        if status == "taken":
            entry.taken = count
        else:  # "missed" -- the only other status the WHERE clause admits
            entry.missed = count

    return AdherenceStats(per_medication=list(tallies.values()))
