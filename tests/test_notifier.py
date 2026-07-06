"""Notifier tests (Phase 4): Bot singleton + send logic.

Mocks the `Bot` entirely -- no test may hit a real Telegram server. Resets the
module-level `_bot` singleton between tests via an autouse fixture so state never
leaks across tests.
"""

from unittest.mock import AsyncMock

import pytest
from telegram.error import RetryAfter

from bot.services import notifier


@pytest.fixture(autouse=True)
def _reset_bot_singleton(monkeypatch):
    monkeypatch.setattr(notifier, "_bot", None)


def test_get_bot_raises_when_unset():
    with pytest.raises(RuntimeError):
        notifier.get_bot()


def test_set_then_get_bot_returns_handle():
    sentinel = object()
    notifier.set_bot(sentinel)
    assert notifier.get_bot() is sentinel


def test_format_reminder_text_full():
    result = notifier.format_reminder_text("Amoxicillin", "500mg", "after")
    assert result == "⏰ Đến giờ uống: Amoxicillin 500mg (after)"


def test_format_reminder_text_omits_absent_dosage_and_meal():
    result = notifier.format_reminder_text("Vitamin C", None, None)
    assert result == "⏰ Đến giờ uống: Vitamin C"


def test_format_reminder_text_omits_meal_none():
    result = notifier.format_reminder_text("Vitamin C", "1 tablet", "none")
    assert result == "⏰ Đến giờ uống: Vitamin C 1 tablet"


def test_format_reminder_text_replaces_underscores():
    result = notifier.format_reminder_text("Omeprazole", None, "empty_stomach")
    assert result == "⏰ Đến giờ uống: Omeprazole (empty stomach)"


async def test_send_dose_reminder_success():
    bot = AsyncMock()
    notifier.set_bot(bot)

    result = await notifier.send_dose_reminder(42, 7, "hi")

    assert result is True
    bot.send_message.assert_awaited_once()
    call_kwargs = bot.send_message.call_args.kwargs
    assert call_kwargs["chat_id"] == 42
    assert call_kwargs["text"] == "hi"
    keyboard = call_kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][0].callback_data == "dl:taken:7"


async def test_send_dose_reminder_swallows_telegram_error():
    bot = AsyncMock()
    bot.send_message.side_effect = RetryAfter(5)
    notifier.set_bot(bot)

    result = await notifier.send_dose_reminder(42, 7, "hi")

    assert result is False
