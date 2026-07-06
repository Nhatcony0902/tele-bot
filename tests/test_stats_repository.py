"""`get_adherence_stats` aggregation query tests.

Seeds via the existing repo helpers (`get_or_create_user`,
`create_prescription_with_medications` / `MedicationSpec`, `create_dose_log`), then
mutates each DoseLog's `status` (and, for boundary tests, `scheduled_at`) directly
before asserting on `get_adherence_stats`'s tally.
"""

from datetime import datetime, time, timedelta

from sqlalchemy import select

from bot.db.models import Medication
from bot.db.repository import (
    MedicationSpec,
    create_dose_log,
    create_prescription_with_medications,
    get_adherence_stats,
    get_or_create_user,
)


async def _seed_med(session, user_id, name, dose_time=time(8, 0)):
    rx = await create_prescription_with_medications(
        session,
        user_id,
        None,
        None,
        [MedicationSpec(name=name, dosage="500mg", dose_times=[dose_time])],
    )
    return rx.medications[0].dose_times[0]  # the DoseTime


async def _log(session, dose_time_id, status, scheduled_at):
    dl = await create_dose_log(session, dose_time_id, scheduled_at)
    dl.status = status
    await session.commit()
    return dl


_WINDOW_START = datetime(2026, 1, 8)
_WINDOW_END = datetime(2026, 1, 15)  # 7-day half-open window [Jan 8, Jan 15)


async def test_mixed_statuses_counts_only_resolved(session):
    user = await get_or_create_user(session, chat_id=1)
    dose_time = await _seed_med(session, user.id, "Amoxicillin")

    for _ in range(3):
        await _log(session, dose_time.id, "taken", _WINDOW_START + timedelta(days=1))
    await _log(session, dose_time.id, "missed", _WINDOW_START + timedelta(days=2))
    for _ in range(2):
        await _log(session, dose_time.id, "pending", _WINDOW_START + timedelta(days=3))
    await _log(session, dose_time.id, "skipped", _WINDOW_START + timedelta(days=4))

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert len(stats.per_medication) == 1
    med = stats.per_medication[0]
    assert med.name == "Amoxicillin"
    assert med.taken == 3
    assert med.missed == 1


async def test_multiple_medications_breakdown(session):
    user = await get_or_create_user(session, chat_id=2)
    dt_a = await _seed_med(session, user.id, "Amoxicillin")
    dt_b = await _seed_med(session, user.id, "Ibuprofen")

    await _log(session, dt_a.id, "taken", _WINDOW_START + timedelta(days=1))
    await _log(session, dt_a.id, "taken", _WINDOW_START + timedelta(days=2))
    await _log(session, dt_a.id, "missed", _WINDOW_START + timedelta(days=3))

    await _log(session, dt_b.id, "taken", _WINDOW_START + timedelta(days=1))
    await _log(session, dt_b.id, "missed", _WINDOW_START + timedelta(days=2))
    await _log(session, dt_b.id, "missed", _WINDOW_START + timedelta(days=3))

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert len(stats.per_medication) == 2
    by_name = {m.name: m for m in stats.per_medication}
    assert by_name["Amoxicillin"].taken == 2
    assert by_name["Amoxicillin"].missed == 1
    assert by_name["Ibuprofen"].taken == 1
    assert by_name["Ibuprofen"].missed == 2
    # ordered by name
    assert [m.name for m in stats.per_medication] == ["Amoxicillin", "Ibuprofen"]


async def test_boundary_inside_and_outside_window(session):
    user = await get_or_create_user(session, chat_id=3)
    dose_time = await _seed_med(session, user.id, "Amoxicillin")

    # 7-day window [start, end)
    await _log(session, dose_time.id, "taken", _WINDOW_START)  # in (at start)
    await _log(session, dose_time.id, "taken", _WINDOW_START - timedelta(microseconds=1))  # out
    await _log(session, dose_time.id, "taken", _WINDOW_END - timedelta(microseconds=1))  # in (late today)
    await _log(session, dose_time.id, "taken", _WINDOW_END)  # out (at end)

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert len(stats.per_medication) == 1
    assert stats.per_medication[0].taken == 2


async def test_boundary_inside_and_outside_window_30_days(session):
    user = await get_or_create_user(session, chat_id=4)
    dose_time = await _seed_med(session, user.id, "Amoxicillin")

    month_start = datetime(2025, 12, 16)
    month_end = datetime(2026, 1, 15)  # 30-day half-open window

    await _log(session, dose_time.id, "taken", month_start)  # in
    await _log(session, dose_time.id, "taken", month_start - timedelta(microseconds=1))  # out
    await _log(session, dose_time.id, "taken", month_end - timedelta(microseconds=1))  # in
    await _log(session, dose_time.id, "taken", month_end)  # out

    stats = await get_adherence_stats(session, user.id, month_start, month_end)

    assert len(stats.per_medication) == 1
    assert stats.per_medication[0].taken == 2


async def test_zero_data_returns_empty(session):
    user = await get_or_create_user(session, chat_id=5)
    await _seed_med(session, user.id, "Amoxicillin")

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert stats.per_medication == []


async def test_only_pending_medication_excluded(session):
    user = await get_or_create_user(session, chat_id=6)
    dose_time = await _seed_med(session, user.id, "Amoxicillin")

    await _log(session, dose_time.id, "pending", _WINDOW_START + timedelta(days=1))
    await _log(session, dose_time.id, "skipped", _WINDOW_START + timedelta(days=2))

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert stats.per_medication == []


async def test_user_isolation(session):
    user_a = await get_or_create_user(session, chat_id=42)
    user_b = await get_or_create_user(session, chat_id=99)

    dt_a = await _seed_med(session, user_a.id, "Amoxicillin")
    dt_b = await _seed_med(session, user_b.id, "Ibuprofen")

    await _log(session, dt_a.id, "taken", _WINDOW_START + timedelta(days=1))
    await _log(session, dt_b.id, "taken", _WINDOW_START + timedelta(days=1))
    await _log(session, dt_b.id, "missed", _WINDOW_START + timedelta(days=2))

    stats_a = await get_adherence_stats(session, user_a.id, _WINDOW_START, _WINDOW_END)

    assert len(stats_a.per_medication) == 1
    assert stats_a.per_medication[0].name == "Amoxicillin"


async def test_same_name_medications_not_merged(session):
    user = await get_or_create_user(session, chat_id=7)
    dt_1 = await _seed_med(session, user.id, "Paracetamol")
    dt_2 = await _seed_med(session, user.id, "Paracetamol")

    await _log(session, dt_1.id, "taken", _WINDOW_START + timedelta(days=1))
    await _log(session, dt_2.id, "missed", _WINDOW_START + timedelta(days=1))

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert len(stats.per_medication) == 2
    assert {m.name for m in stats.per_medication} == {"Paracetamol"}
    totals = sorted((m.taken, m.missed) for m in stats.per_medication)
    assert totals == [(0, 1), (1, 0)]


async def test_out_of_window_older_logs_excluded(session):
    user = await get_or_create_user(session, chat_id=8)
    dose_time = await _seed_med(session, user.id, "Amoxicillin")

    await _log(session, dose_time.id, "taken", _WINDOW_START - timedelta(days=10))

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert stats.per_medication == []


async def test_inactive_medication_still_counted(session):
    """D1 = A (confirmed): a discarded (is_active=False) medication's in-window
    resolved logs still appear -- adherence is a historical record, not filtered
    by the medication's current active state (plan R5)."""
    user = await get_or_create_user(session, chat_id=9)
    dose_time = await _seed_med(session, user.id, "Amoxicillin")

    await _log(session, dose_time.id, "taken", _WINDOW_START + timedelta(days=1))
    await _log(session, dose_time.id, "missed", _WINDOW_START + timedelta(days=2))

    result = await session.execute(
        select(Medication).where(Medication.id == dose_time.medication_id)
    )
    medication = result.scalar_one()
    medication.is_active = False
    await session.commit()

    stats = await get_adherence_stats(session, user.id, _WINDOW_START, _WINDOW_END)

    assert len(stats.per_medication) == 1
    assert stats.per_medication[0].taken == 1
    assert stats.per_medication[0].missed == 1
