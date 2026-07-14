"""Repository tests for Phase 6 medication management.

Seeds via the existing repo helpers (`get_or_create_user`,
`create_prescription_with_medications` / `MedicationSpec`, `confirm_prescription`,
`create_dose_log`), then asserts on the new list/owner loaders + soft-delete + dosage/time
updates. Reuses the `conftest.py` temp-file-SQLite `session` fixture.
"""

from datetime import datetime, time

from sqlalchemy import select

from bot.db.models import DoseLog, DoseTime, Medication
from bot.db.repository import (
    MedicationSpec,
    confirm_prescription,
    create_dose_log,
    create_prescription_with_medications,
    deactivate_medication,
    get_active_medications_for_user,
    get_medication_with_owner,
    get_or_create_user,
    update_dose_time,
    update_medication_dosage,
)


async def _seed_confirmed(session, chat_id=42, name="Amoxicillin", dose_times=(time(8, 0), time(20, 0))):
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name=name, dosage="500mg", dose_times=list(dose_times))],
    )
    med = rx.medications[0]  # capture BEFORE confirm_prescription's refresh expires rx.medications
    await confirm_prescription(session, rx.id)
    return med


async def _seed_unconfirmed(session, chat_id=42, name="Ibuprofen", dose_times=(time(9, 0),)):
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name=name, dosage="200mg", dose_times=list(dose_times))],
    )
    return rx.medications[0]


# --- get_active_medications_for_user (6a) --------------------------------------------------


async def test_list_includes_only_confirmed_active_medications(session):
    user = await get_or_create_user(session, 42)
    confirmed = await _seed_confirmed(session)
    await _seed_unconfirmed(session)  # pending_confirm -- must be excluded (plan R3)

    meds = await get_active_medications_for_user(session, user.id)

    assert [m.id for m in meds] == [confirmed.id]


async def test_list_excludes_inactive_medication(session):
    user = await get_or_create_user(session, 42)
    med = await _seed_confirmed(session)
    await deactivate_medication(session, med.id)

    meds = await get_active_medications_for_user(session, user.id)

    assert meds == []


async def test_list_scoped_to_user(session):
    user_a = await get_or_create_user(session, 1)
    user_b = await get_or_create_user(session, 2)
    med_a = await _seed_confirmed(session, chat_id=1, name="AlphaMed")
    med_b = await _seed_confirmed(session, chat_id=2, name="BetaMed")

    meds_a = await get_active_medications_for_user(session, user_a.id)
    meds_b = await get_active_medications_for_user(session, user_b.id)

    assert [m.id for m in meds_a] == [med_a.id]
    assert [m.id for m in meds_b] == [med_b.id]


async def test_list_orders_by_name_and_eager_loads_dose_times(session):
    user = await get_or_create_user(session, 42)
    await _seed_confirmed(session, name="Zinc", dose_times=(time(7, 0),))
    await _seed_confirmed(session, name="Amoxicillin", dose_times=(time(8, 0), time(20, 0)))

    meds = await get_active_medications_for_user(session, user.id)

    assert [m.name for m in meds] == ["Amoxicillin", "Zinc"]
    # dose_times eager-loaded -- accessing them outside a fresh query must not lazy-load.
    assert len(meds[0].dose_times) == 2
    assert len(meds[1].dose_times) == 1


# --- get_medication_with_owner (6a) --------------------------------------------------------


async def test_get_medication_with_owner_loads_user_dose_times_prescription(session):
    med = await _seed_confirmed(session, chat_id=42)

    loaded = await get_medication_with_owner(session, med.id)

    assert loaded is not None
    assert loaded.user.telegram_chat_id == 42
    assert len(loaded.dose_times) == 2
    assert loaded.prescription.status == "confirmed"

    assert await get_medication_with_owner(session, 999999) is None


# --- deactivate_medication (6a) ------------------------------------------------------------


async def test_deactivate_medication_sets_inactive_and_is_idempotent(session):
    med = await _seed_confirmed(session)

    first = await deactivate_medication(session, med.id)
    assert first is not None
    assert first.is_active is False

    second = await deactivate_medication(session, med.id)  # must not raise
    assert second.is_active is False


async def test_deactivate_preserves_dose_log_history(session):
    """Plan R1 -- the core hard-delete-avoidance proof. A soft-delete of a medication that has
    recorded DoseLog history must NOT raise (a hard delete would IntegrityError under
    PRAGMA foreign_keys=ON) and must leave the DoseTime/DoseLog rows intact."""
    med = await _seed_confirmed(session)
    dose_time_id = med.dose_times[0].id
    dose_log = await create_dose_log(session, dose_time_id, datetime.now())
    dose_log.status = "taken"
    await session.commit()

    result = await deactivate_medication(session, med.id)

    assert result is not None
    assert result.is_active is False
    # The medication, its dose_time, and the dose_log all still exist.
    assert await session.get(Medication, med.id) is not None
    assert await session.get(DoseTime, dose_time_id) is not None
    surviving = await session.get(DoseLog, dose_log.id)
    assert surviving is not None
    assert surviving.status == "taken"


async def test_deactivate_missing_returns_none(session):
    assert await deactivate_medication(session, 999999) is None


# --- update_medication_dosage (6a) ---------------------------------------------------------


async def test_update_medication_dosage(session):
    med = await _seed_confirmed(session)

    updated = await update_medication_dosage(session, med.id, "twice daily")

    assert updated is not None
    assert updated.dosage == "twice daily"
    assert updated.name == "Amoxicillin"  # other fields untouched


async def test_update_medication_dosage_missing_returns_none(session):
    assert await update_medication_dosage(session, 999999, "x") is None


# --- update_dose_time (6a) -----------------------------------------------------------------


async def test_update_dose_time_mutates_in_place(session):
    med = await _seed_confirmed(session)
    dose_time = med.dose_times[0]
    original_id = dose_time.id

    updated = await update_dose_time(session, original_id, time(9, 30))

    assert updated is not None
    assert updated.id == original_id  # same row, not delete+recreate
    assert updated.time_of_day == time(9, 30)


async def test_update_dose_time_preserves_dose_log_reference(session):
    med = await _seed_confirmed(session)
    dose_time_id = med.dose_times[0].id
    dose_log = await create_dose_log(session, dose_time_id, datetime.now())

    await update_dose_time(session, dose_time_id, time(9, 30))

    refreshed = await session.get(DoseLog, dose_log.id)
    assert refreshed.dose_time_id == dose_time_id  # still points at the (same, updated) row
    result = await session.execute(select(DoseTime).where(DoseTime.id == dose_time_id))
    assert result.scalar_one().time_of_day == time(9, 30)


async def test_update_dose_time_missing_returns_none(session):
    assert await update_dose_time(session, 999999, time(9, 0)) is None
