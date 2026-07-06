"""Confirm/Edit/Discard callback handler + repository tests.

Mocks the Telegram `Update`/`CallbackQuery` entirely -- no test may hit a real
Telegram server. Reuses `_SessionLocalStub` from `tests.test_prescription_handler`
(don't re-declare) and the same mocking style.
"""

from datetime import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from bot.db.models import Medication, Prescription
from bot.db.repository import (
    MedicationSpec,
    confirm_prescription,
    create_prescription_with_medications,
    discard_prescription,
    get_or_create_user,
    get_prescription_with_medications,
)
from bot.handlers import confirm as confirm_handler
from tests.test_prescription_handler import _SessionLocalStub


@pytest.fixture(autouse=True)
def _stub_scheduler(monkeypatch):
    """Stub the scheduler calls in every confirm/discard test so none of them touch
    a real jobstore (plan R2). Tests that assert scheduling behavior itself
    (test_confirm_schedules_reminders / test_discard_cancels_reminders) install
    their own spy via monkeypatch, which overrides this fixture's default."""
    monkeypatch.setattr(confirm_handler, "schedule_prescription_reminders", AsyncMock())
    monkeypatch.setattr(confirm_handler, "cancel_prescription_reminders", AsyncMock())


async def _seed(session, chat_id: int = 42) -> Prescription:
    user = await get_or_create_user(session, chat_id)
    return await create_prescription_with_medications(
        session,
        user.id,
        None,
        None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg", dose_times=[time(7, 0)])],
    )


def _make_callback_update(data: str, chat_id: int = 42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    q = update.callback_query
    q.data = data
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.message.text = "Here's what I read from your prescription:\n- Amoxicillin 500mg"
    return update


def _make_context() -> MagicMock:
    return MagicMock()


# --- Repository-level tests (Phase 2a) -------------------------------------------------


async def test_confirm_prescription_sets_status(session):
    prescription = await _seed(session)
    result = await confirm_prescription(session, prescription.id)
    assert result is not None
    assert result.status == "confirmed"


async def test_discard_prescription_soft_deletes(session):
    prescription = await _seed(session)
    result = await discard_prescription(session, prescription.id)
    assert result is not None
    assert result.status == "discarded"

    med_result = await session.execute(
        select(Medication).where(Medication.prescription_id == prescription.id)
    )
    medications = med_result.scalars().all()
    assert len(medications) == 1
    assert all(medication.is_active is False for medication in medications)


async def test_repo_functions_return_none_for_unknown_id(session):
    assert await confirm_prescription(session, 999999) is None
    assert await discard_prescription(session, 999999) is None
    assert await get_prescription_with_medications(session, 999999) is None


async def test_get_prescription_eager_loads_user_and_meds(session):
    prescription = await _seed(session)
    loaded = await get_prescription_with_medications(session, prescription.id)
    assert loaded is not None
    assert loaded.user.telegram_chat_id == 42
    assert len(loaded.medications) == 1
    assert loaded.medications[0].name == "Amoxicillin"


# --- Handler-level tests (Phase 2b) -----------------------------------------------------


async def test_confirm_flips_status_and_edits_message(monkeypatch, session):
    prescription = await _seed(session)
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"rx:confirm:{prescription.id}")
    await confirm_handler.handle_confirm_callback(update, _make_context())

    refreshed = await session.get(Prescription, prescription.id)
    assert refreshed.status == "confirmed"

    update.callback_query.edit_message_text.assert_called_once()
    edited_text = update.callback_query.edit_message_text.call_args[0][0]
    assert "✅ Confirmed" in edited_text
    assert "reply_markup" not in update.callback_query.edit_message_text.call_args.kwargs
    update.callback_query.answer.assert_called()


async def test_discard_flips_status_and_deactivates(monkeypatch, session):
    prescription = await _seed(session)
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"rx:discard:{prescription.id}")
    await confirm_handler.handle_confirm_callback(update, _make_context())

    refreshed = await session.get(Prescription, prescription.id)
    assert refreshed.status == "discarded"

    med_result = await session.execute(
        select(Medication).where(Medication.prescription_id == prescription.id)
    )
    medications = med_result.scalars().all()
    assert all(medication.is_active is False for medication in medications)

    edited_text = update.callback_query.edit_message_text.call_args[0][0]
    assert "🗑️ Discarded" in edited_text


async def test_double_tap_confirm_is_idempotent(monkeypatch, session):
    prescription = await _seed(session)
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    first_update = _make_callback_update(f"rx:confirm:{prescription.id}")
    await confirm_handler.handle_confirm_callback(first_update, _make_context())

    second_update = _make_callback_update(f"rx:confirm:{prescription.id}")
    await confirm_handler.handle_confirm_callback(second_update, _make_context())

    refreshed = await session.get(Prescription, prescription.id)
    assert refreshed.status == "confirmed"

    second_update.callback_query.answer.assert_called_once()
    answer_arg = second_update.callback_query.answer.call_args[0][0]
    assert "already" in answer_arg.lower()


async def test_ownership_mismatch_is_rejected(monkeypatch, session):
    prescription = await _seed(session, chat_id=42)
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"rx:confirm:{prescription.id}", chat_id=99)
    await confirm_handler.handle_confirm_callback(update, _make_context())

    refreshed = await session.get(Prescription, prescription.id)
    assert refreshed.status == "pending_confirm"

    update.callback_query.answer.assert_called_once_with("This prescription isn't available.")
    update.callback_query.edit_message_text.assert_not_called()


async def test_unknown_prescription_id_neutral_answer(monkeypatch, session):
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update("rx:confirm:999999")
    await confirm_handler.handle_confirm_callback(update, _make_context())

    update.callback_query.answer.assert_called_once_with("This prescription isn't available.")
    update.callback_query.edit_message_text.assert_not_called()


async def test_malformed_callback_data_answers_error(monkeypatch, session):
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update("garbage")
    await confirm_handler.handle_confirm_callback(update, _make_context())

    update.callback_query.answer.assert_called_once()
    update.callback_query.edit_message_text.assert_not_called()


async def test_edit_action_prompts_resend_and_keeps_status(monkeypatch, session):
    prescription = await _seed(session)
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"rx:edit:{prescription.id}")
    await confirm_handler.handle_confirm_callback(update, _make_context())

    refreshed = await session.get(Prescription, prescription.id)
    assert refreshed.status == "pending_confirm"

    update.callback_query.edit_message_text.assert_called_once_with(confirm_handler._EDIT_PROMPT)
    update.callback_query.answer.assert_called_once()


async def test_confirm_schedules_reminders(monkeypatch, session):
    """Phase 3 (R2): confirm now calls schedule_prescription_reminders."""
    prescription = await _seed(session)
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    spy = AsyncMock()
    monkeypatch.setattr(confirm_handler, "schedule_prescription_reminders", spy)

    update = _make_callback_update(f"rx:confirm:{prescription.id}")
    await confirm_handler.handle_confirm_callback(update, _make_context())

    spy.assert_awaited_once_with(session, prescription.id)


async def test_discard_cancels_reminders(monkeypatch, session):
    """Phase 3 (R2): discard now calls cancel_prescription_reminders."""
    prescription = await _seed(session)
    monkeypatch.setattr(confirm_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    spy = AsyncMock()
    monkeypatch.setattr(confirm_handler, "cancel_prescription_reminders", spy)

    update = _make_callback_update(f"rx:discard:{prescription.id}")
    await confirm_handler.handle_confirm_callback(update, _make_context())

    spy.assert_awaited_once_with(session, prescription.id)


def test_confirm_does_not_touch_notifier_or_stats():
    """req #6 (Phase 3 update): confirm.py must import neither notifier nor stats
    (scheduler_service is now a legitimate import — Phase 3 wires it in)."""
    import ast

    import bot.handlers.confirm as confirm_module

    with open(confirm_module.__file__, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())

    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)

    assert not any("notifier" in module for module in imported_modules)
    assert not any("stats" in module for module in imported_modules)
