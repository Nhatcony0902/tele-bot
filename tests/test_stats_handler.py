"""`/stats` command handler tests.

Mocks the Telegram `Update`/`context` entirely -- no test may hit a real Telegram
server. Reuses `_SessionLocalStub` from `tests.test_prescription_handler` (don't
re-declare) and the same mocking style.
"""

from datetime import date, datetime, time, timedelta
from unittest.mock import AsyncMock, MagicMock

from bot.db.repository import (
    AdherenceStats,
    MedicationAdherence,
    MedicationSpec,
    create_dose_log,
    create_prescription_with_medications,
    get_or_create_user,
)
from bot.handlers import stats as stats_handler
from tests.test_prescription_handler import _SessionLocalStub


def _make_update(chat_id=42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    update.message.reply_text = AsyncMock()
    return update


def _make_context(args) -> MagicMock:
    context = MagicMock()
    context.args = args
    return context


async def _seed_resolved_logs(session, chat_id, days_ago=1):
    """Seed one medication with a taken + a missed log `days_ago` days back
    (well inside both the 7-day and 30-day trailing windows for `date.today()`)."""
    user = await get_or_create_user(session, chat_id)
    rx = await create_prescription_with_medications(
        session,
        user.id,
        None,
        None,
        [MedicationSpec(name="Amoxicillin", dosage="500mg", dose_times=[time(8, 0)])],
    )
    dose_time = rx.medications[0].dose_times[0]
    scheduled_at = datetime.combine(date.today() - timedelta(days=days_ago), time(8, 0))

    taken = await create_dose_log(session, dose_time.id, scheduled_at)
    taken.status = "taken"
    missed = await create_dose_log(session, dose_time.id, scheduled_at)
    missed.status = "missed"
    await session.commit()
    return user


# --- Pure-helper unit tests (no DB, no mocks) -----------------------------------------


def test_window_bounds_default_7_days():
    start, end = stats_handler._window_bounds(7, date(2026, 7, 6))
    assert start == datetime(2026, 6, 30, 0, 0)
    assert end == datetime(2026, 7, 7, 0, 0)


def test_window_bounds_month_30_days():
    start, end = stats_handler._window_bounds(30, date(2026, 7, 6))
    assert start == datetime(2026, 6, 7, 0, 0)
    assert end == datetime(2026, 7, 7, 0, 0)


def test_percent_rounds():
    assert stats_handler._percent(9, 1) == "90%"
    assert stats_handler._percent(2, 1) == "67%"


def test_format_stats_full():
    text = stats_handler._format_stats(
        AdherenceStats(
            per_medication=[
                MedicationAdherence("Amoxicillin", 9, 1),
                MedicationAdherence("Ibuprofen", 3, 1),
            ]
        ),
        7,
    )
    assert "last 7 days" in text
    assert "Overall: 86% (12/14 doses taken)" in text
    assert "• Amoxicillin: 90% (9/10)" in text
    assert "• Ibuprofen: 75% (3/4)" in text


def test_format_stats_no_data():
    text = stats_handler._format_stats(AdherenceStats(per_medication=[]), 30)
    assert "last 30 days" in text
    assert "No data yet" in text
    assert "%" not in text


# --- Handler tests (mocked update/context, stubbed session) ---------------------------


async def test_default_replies_7_day_summary(monkeypatch, session):
    monkeypatch.setattr(stats_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    await _seed_resolved_logs(session, chat_id=42)

    update = _make_update(chat_id=42)
    await stats_handler.stats(update, _make_context([]))

    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "last 7 days" in text
    assert "Overall: 50% (1/2 doses taken)" in text


async def test_month_arg_replies_30_day_summary(monkeypatch, session):
    monkeypatch.setattr(stats_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    await _seed_resolved_logs(session, chat_id=42)

    update = _make_update(chat_id=42)
    await stats_handler.stats(update, _make_context(["month"]))

    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "last 30 days" in text


async def test_month_arg_case_insensitive(monkeypatch, session):
    monkeypatch.setattr(stats_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    await _seed_resolved_logs(session, chat_id=42)

    update = _make_update(chat_id=42)
    await stats_handler.stats(update, _make_context(["Month"]))

    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "last 30 days" in text


async def test_unrecognized_arg_replies_usage_hint(monkeypatch, session):
    spy = AsyncMock()
    monkeypatch.setattr(stats_handler, "get_adherence_stats", spy)
    monkeypatch.setattr(stats_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_update(chat_id=42)
    await stats_handler.stats(update, _make_context(["week"]))

    update.message.reply_text.assert_called_once_with(stats_handler._USAGE)
    spy.assert_not_called()


async def test_no_data_replies_no_data_yet(monkeypatch, session):
    monkeypatch.setattr(stats_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_update(chat_id=123)
    await stats_handler.stats(update, _make_context([]))

    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "No data yet" in text


async def test_stats_reads_only_calling_chat(monkeypatch, session):
    monkeypatch.setattr(stats_handler, "AsyncSessionLocal", _SessionLocalStub(session))
    await _seed_resolved_logs(session, chat_id=99)

    update = _make_update(chat_id=42)
    await stats_handler.stats(update, _make_context([]))

    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "No data yet" in text
