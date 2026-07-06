"""Dose-log (Taken button) callback handler tests (Phase 4).

Mocks the Telegram `Update`/`CallbackQuery` entirely -- no test may hit a real
Telegram server. Reuses `_SessionLocalStub` from `tests.test_prescription_handler`
(don't re-declare) and the same mocking style as `tests/test_confirm_handler.py`.
"""

from datetime import datetime, time
from unittest.mock import AsyncMock, MagicMock

from bot.db.models import DoseLog
from bot.db.repository import (
    MedicationSpec,
    create_dose_log,
    create_prescription_with_medications,
    get_or_create_user,
)
from bot.handlers import dose_log as dose_log_handler
from tests.test_prescription_handler import _SessionLocalStub


async def _seed_dose_log(session, chat_id: int = 42) -> DoseLog:
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session,
        user.id,
        None,
        None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg", dose_times=[time(8, 0)])],
    )
    dose_time = rx.medications[0].dose_times[0]
    return await create_dose_log(session, dose_time.id, datetime.now())


def _make_callback_update(data: str, chat_id: int = 42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    q = update.callback_query
    q.data = data
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.message.text = "⏰ Đến giờ uống: Amoxicillin 500mg"
    return update


def _make_context() -> MagicMock:
    return MagicMock()


async def test_taken_flips_status_and_edits(monkeypatch, session):
    dose_log = await _seed_dose_log(session)
    monkeypatch.setattr(dose_log_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"dl:taken:{dose_log.id}")
    await dose_log_handler.handle_dose_log_callback(update, _make_context())

    refreshed = await session.get(DoseLog, dose_log.id)
    assert refreshed.status == "taken"
    assert refreshed.taken_at is not None

    update.callback_query.edit_message_text.assert_called_once()
    edited_text = update.callback_query.edit_message_text.call_args[0][0]
    assert "✅ Đã uống" in edited_text
    assert "reply_markup" not in update.callback_query.edit_message_text.call_args.kwargs
    update.callback_query.answer.assert_called()


async def test_double_tap_taken_is_idempotent(monkeypatch, session):
    dose_log = await _seed_dose_log(session)
    monkeypatch.setattr(dose_log_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    first_update = _make_callback_update(f"dl:taken:{dose_log.id}")
    await dose_log_handler.handle_dose_log_callback(first_update, _make_context())

    second_update = _make_callback_update(f"dl:taken:{dose_log.id}")
    await dose_log_handler.handle_dose_log_callback(second_update, _make_context())

    refreshed = await session.get(DoseLog, dose_log.id)
    assert refreshed.status == "taken"

    second_update.callback_query.answer.assert_called_once()
    answer_arg = second_update.callback_query.answer.call_args[0][0]
    assert "already" in answer_arg.lower()
    second_update.callback_query.edit_message_text.assert_not_called()


async def test_taken_after_missed_is_neutral(monkeypatch, session):
    dose_log = await _seed_dose_log(session)
    dose_log.status = "missed"
    await session.commit()
    monkeypatch.setattr(dose_log_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"dl:taken:{dose_log.id}")
    await dose_log_handler.handle_dose_log_callback(update, _make_context())

    refreshed = await session.get(DoseLog, dose_log.id)
    assert refreshed.status == "missed"

    update.callback_query.answer.assert_called_once()
    answer_arg = update.callback_query.answer.call_args[0][0]
    assert "already" in answer_arg.lower()
    assert "missed" in answer_arg.lower()
    update.callback_query.edit_message_text.assert_not_called()


async def test_ownership_mismatch_is_rejected(monkeypatch, session):
    dose_log = await _seed_dose_log(session, chat_id=42)
    monkeypatch.setattr(dose_log_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update(f"dl:taken:{dose_log.id}", chat_id=99)
    await dose_log_handler.handle_dose_log_callback(update, _make_context())

    refreshed = await session.get(DoseLog, dose_log.id)
    assert refreshed.status == "pending"

    update.callback_query.answer.assert_called_once_with("This reminder isn't available.")
    update.callback_query.edit_message_text.assert_not_called()


async def test_unknown_dose_log_id_neutral_answer(monkeypatch, session):
    monkeypatch.setattr(dose_log_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update("dl:taken:999999")
    await dose_log_handler.handle_dose_log_callback(update, _make_context())

    update.callback_query.answer.assert_called_once_with("This reminder isn't available.")
    update.callback_query.edit_message_text.assert_not_called()


async def test_malformed_callback_data_answers_error(monkeypatch, session):
    monkeypatch.setattr(dose_log_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_callback_update("garbage")
    await dose_log_handler.handle_dose_log_callback(update, _make_context())

    update.callback_query.answer.assert_called_once()
    update.callback_query.edit_message_text.assert_not_called()


def test_dose_log_has_no_stats_import():
    """Mirrors the confirm/scheduler no-import guards."""
    import ast

    with open(dose_log_handler.__file__, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())

    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)

    assert not any("stats" in module for module in imported_modules)
