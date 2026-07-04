"""Repository CRUD + cascade-delete test.

The cascade-delete assertion is the proof that `PRAGMA foreign_keys=ON`
(Gotcha G1 in `bot/db/session.py`) is actually wired up: without it, SQLite
ignores `ON DELETE CASCADE` and the child `dose_times` rows would remain after
the parent `Medication` is deleted.
"""

from datetime import time

from sqlalchemy import select

from bot.db import repository
from bot.db.models import DoseTime, Medication


async def test_get_or_create_user_creates_then_reuses(session):
    user1 = await repository.get_or_create_user(session, chat_id=12345)
    assert user1.telegram_chat_id == 12345
    assert user1.timezone == "Asia/Ho_Chi_Minh"

    user2 = await repository.get_or_create_user(session, chat_id=12345)
    assert user2.id == user1.id


async def test_delete_medication_cascades_dose_times(session):
    user = await repository.get_or_create_user(session, chat_id=67890)
    medication = await repository.create_medication(session, user_id=user.id, name="Amoxicillin")

    dose_time_1 = await repository.add_dose_time(session, medication.id, time(8, 0))
    dose_time_2 = await repository.add_dose_time(session, medication.id, time(20, 0))

    result = await session.execute(
        select(DoseTime).where(DoseTime.medication_id == medication.id)
    )
    assert len(result.scalars().all()) == 2

    await repository.delete_medication(session, medication.id)

    result = await session.execute(
        select(DoseTime).where(DoseTime.id.in_([dose_time_1.id, dose_time_2.id]))
    )
    assert result.scalars().all() == []


async def test_create_prescription_with_medications(session):
    user = await repository.get_or_create_user(session, chat_id=11111)

    specs = [
        repository.MedicationSpec(
            name="Amoxicillin",
            dosage="500mg",
            meal_relation="after",
            dose_times=[time(8, 0), time(20, 0)],
        ),
        repository.MedicationSpec(
            name="Ibuprofen",
            dose_times=[time(9, 0)],
        ),
    ]

    prescription = await repository.create_prescription_with_medications(
        session,
        user_id=user.id,
        prescribed_date=None,
        doctor_note="Take with food",
        medications=specs,
    )

    assert prescription.id is not None
    assert prescription.status == "pending_confirm"
    assert prescription.doctor_note == "Take with food"
    assert len(prescription.medications) == 2

    med_result = await session.execute(
        select(Medication).where(Medication.prescription_id == prescription.id)
    )
    persisted_medications = med_result.scalars().all()
    assert len(persisted_medications) == 2
    assert {m.user_id for m in persisted_medications} == {user.id}

    dose_result = await session.execute(
        select(DoseTime).where(DoseTime.medication_id.in_([m.id for m in persisted_medications]))
    )
    assert len(dose_result.scalars().all()) == 3
