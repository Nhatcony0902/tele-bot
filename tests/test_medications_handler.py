"""Handler tests for Phase 6 medication management (/medications, /editmed, med: callback).

Mocks the Telegram `Update`/`CallbackQuery`/`context` entirely -- no test may hit a real
Telegram server. Reuses `_SessionLocalStub` from `tests.test_prescription_handler` and, for the
delete/edit-time paths that touch the scheduler, a fresh in-memory APScheduler swapped in via
monkeypatch (same pattern as `tests/test_scheduler_service.py`).
"""

from datetime import time
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.db.models import DoseTime, Medication
from bot.db.repository import (
    MedicationSpec,
    confirm_prescription,
    create_prescription_with_medications,
    get_or_create_user,
)
from bot.handlers import medications as medications_handler
from bot.services import scheduler_service
from tests.test_prescription_handler import _SessionLocalStub


@pytest_asyncio.fixture
async def test_scheduler(monkeypatch):
    sched = AsyncIOScheduler(jobstores={"default": MemoryJobStore()}, timezone="Asia/Ho_Chi_Minh")
    sched.start(paused=True)                       # running (accepts add_job) but fires nothing
    monkeypatch.setattr(scheduler_service, "scheduler", sched)
    yield sched
    sched.shutdown(wait=False)


async def _seed_confirmed(session, chat_id=42, name="Amoxicillin", dose_times=(time(8, 0),)):
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name=name, dosage="500mg", dose_times=list(dose_times))],
    )
    med = rx.medications[0]  # capture BEFORE confirm_prescription's refresh expires rx.medications
    await confirm_prescription(session, rx.id)
    return med


async def _seed_unconfirmed(session, chat_id=42):
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session, user.id, None, None,
        [MedicationSpec(name="Ibuprofen", dosage="200mg", dose_times=[time(9, 0)])],
    )
    return rx.medications[0]


def _make_message_update(chat_id=42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    update.message.reply_text = AsyncMock()
    return update


def _make_callback_update(data: str, chat_id: int = 42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    q = update.callback_query
    q.data = data
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.message.text = "#1 Amoxicillin\n  Dosage: 500mg\n  Times: [1] 08:00"
    return update


def _make_context(args: list[str] | None = None) -> MagicMock:
    ctx = MagicMock()
    ctx.args = args or []
    return ctx


# --- /medications list ---------------------------------------------------------------------


async def test_medications_lists_active_meds_with_delete_button(monkeypatch, session):
    med = await _seed_confirmed(session)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.medications(update, _make_context())

    update.message.reply_text.assert_awaited_once()
    kwargs = update.message.reply_text.call_args.kwargs
    button = kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == f"med:delete:{med.id}"


async def test_medications_excludes_unconfirmed(monkeypatch, session):
    await _seed_unconfirmed(session)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.medications(update, _make_context())

    update.message.reply_text.assert_awaited_once_with(medications_handler._NO_MEDS)


async def test_medications_empty_when_none(monkeypatch, session):
    await get_or_create_user(session, 42)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.medications(update, _make_context())

    update.message.reply_text.assert_awaited_once_with(medications_handler._NO_MEDS)


# --- med:delete: callback ------------------------------------------------------------------


async def test_delete_deactivates_and_cancels_reminders(monkeypatch, test_scheduler, session):
    med = await _seed_confirmed(session)
    await scheduler_service.schedule_medication_reminders(session, med.id)
    dose_time_id = med.dose_times[0].id
    assert test_scheduler.get_job(f"dose:{dose_time_id}") is not None
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"med:delete:{med.id}")
    await medications_handler.handle_medication_callback(update, _make_context())

    refreshed = await session.get(Medication, med.id)
    assert refreshed.is_active is False
    assert test_scheduler.get_job(f"dose:{dose_time_id}") is None
    update.callback_query.answer.assert_awaited()


async def test_delete_rejects_wrong_owner(monkeypatch, test_scheduler, session):
    med = await _seed_confirmed(session, chat_id=42)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"med:delete:{med.id}", chat_id=99)
    await medications_handler.handle_medication_callback(update, _make_context())

    refreshed = await session.get(Medication, med.id)
    assert refreshed.is_active is True
    update.callback_query.answer.assert_awaited_with(medications_handler._NOT_AVAILABLE)


async def test_delete_rejects_unconfirmed_medication(monkeypatch, test_scheduler, session):
    med = await _seed_unconfirmed(session)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"med:delete:{med.id}")
    await medications_handler.handle_medication_callback(update, _make_context())

    refreshed = await session.get(Medication, med.id)
    assert refreshed.is_active is True
    update.callback_query.answer.assert_awaited_with(medications_handler._NOT_AVAILABLE)


async def test_delete_missing_id_neutral(monkeypatch, test_scheduler, session):
    await get_or_create_user(session, 42)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update("med:delete:999999")
    await medications_handler.handle_medication_callback(update, _make_context())

    update.callback_query.answer.assert_awaited_with(medications_handler._NOT_AVAILABLE)


async def test_delete_repeat_tap_is_idempotent_noop(monkeypatch, test_scheduler, session):
    med = await _seed_confirmed(session)
    await scheduler_service.schedule_medication_reminders(session, med.id)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    first = _make_callback_update(f"med:delete:{med.id}")
    await medications_handler.handle_medication_callback(first, _make_context())

    second = _make_callback_update(f"med:delete:{med.id}")
    await medications_handler.handle_medication_callback(second, _make_context())  # must not raise

    second.callback_query.answer.assert_awaited_with(medications_handler._NOT_AVAILABLE)


async def test_delete_malformed_callback_data_answers_error(monkeypatch, test_scheduler, session):
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update("med:delete:notanumber")
    await medications_handler.handle_medication_callback(update, _make_context())

    update.callback_query.answer.assert_awaited_with(medications_handler._ERROR)


# --- /editmed ------------------------------------------------------------------------------


async def test_editmed_dosage_updates_and_replies(monkeypatch, session):
    med = await _seed_confirmed(session)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.editmed(update, _make_context([str(med.id), "dosage", "twice", "daily"]))

    refreshed = await session.get(Medication, med.id)
    assert refreshed.dosage == "twice daily"
    update.message.reply_text.assert_awaited_once()


async def test_editmed_time_updates_and_reschedules(monkeypatch, test_scheduler, session):
    med = await _seed_confirmed(session)
    await scheduler_service.schedule_medication_reminders(session, med.id)
    dose_time_id = med.dose_times[0].id
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.editmed(update, _make_context([str(med.id), "time", str(dose_time_id), "09:30"]))

    refreshed = await session.get(DoseTime, dose_time_id)
    assert refreshed.time_of_day == time(9, 30)
    job = test_scheduler.get_job(f"dose:{dose_time_id}")
    fields = {f.name: str(f) for f in job.trigger.fields}
    assert fields["hour"] == "9"
    assert fields["minute"] == "30"


async def test_editmed_rejects_wrong_owner(monkeypatch, session):
    med = await _seed_confirmed(session, chat_id=42)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update(chat_id=99)

    await medications_handler.editmed(update, _make_context([str(med.id), "dosage", "x"]))

    refreshed = await session.get(Medication, med.id)
    assert refreshed.dosage == "500mg"  # unchanged
    update.message.reply_text.assert_awaited_once_with(medications_handler._NOT_AVAILABLE)


async def test_editmed_rejects_unconfirmed_medication(monkeypatch, session):
    med = await _seed_unconfirmed(session)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.editmed(update, _make_context([str(med.id), "dosage", "x"]))

    refreshed = await session.get(Medication, med.id)
    assert refreshed.dosage == "200mg"  # unchanged
    update.message.reply_text.assert_awaited_once_with(medications_handler._NOT_AVAILABLE)


async def test_editmed_rejects_foreign_dose_time_id(monkeypatch, test_scheduler, session):
    """Plan R5 -- a user must not retime a DoseTime that isn't part of their (owned) medication,
    even when they supply a valid, owned medication_id."""
    mine = await _seed_confirmed(session, chat_id=42, name="Mine", dose_times=(time(8, 0),))
    theirs = await _seed_confirmed(session, chat_id=99, name="Theirs", dose_times=(time(10, 0),))
    foreign_dose_time_id = theirs.dose_times[0].id
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update(chat_id=42)

    await medications_handler.editmed(
        update, _make_context([str(mine.id), "time", str(foreign_dose_time_id), "09:00"])
    )

    unchanged = await session.get(DoseTime, foreign_dose_time_id)
    assert unchanged.time_of_day == time(10, 0)
    update.message.reply_text.assert_awaited_once_with(medications_handler._NOT_AVAILABLE)


@pytest.mark.parametrize("bad_time", ["25:00", "abc", "9", ""])
async def test_editmed_invalid_time_format_replies_usage(monkeypatch, session, bad_time):
    med = await _seed_confirmed(session)
    dose_time_id = med.dose_times[0].id
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.editmed(
        update, _make_context([str(med.id), "time", str(dose_time_id), bad_time])
    )

    refreshed = await session.get(DoseTime, dose_time_id)
    assert refreshed.time_of_day == time(8, 0)  # unchanged
    update.message.reply_text.assert_awaited_once_with(medications_handler._EDIT_USAGE)


@pytest.mark.parametrize("args", [[], ["1"], ["1", "time"]])
async def test_editmed_missing_args_replies_usage(monkeypatch, session, args):
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.editmed(update, _make_context(args))

    update.message.reply_text.assert_awaited_once_with(medications_handler._EDIT_USAGE)


async def test_editmed_unknown_field_replies_usage(monkeypatch, session):
    med = await _seed_confirmed(session)
    monkeypatch.setattr(medications_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    update = _make_message_update()

    await medications_handler.editmed(update, _make_context([str(med.id), "frequency", "daily"]))

    update.message.reply_text.assert_awaited_once_with(medications_handler._EDIT_USAGE)
