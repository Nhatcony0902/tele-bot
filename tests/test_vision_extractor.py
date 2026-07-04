"""Vision extraction service tests.

Injects a fake `AsyncAnthropic` via the `client=` param of `extract_prescription`
so no real Anthropic API call is ever made.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import httpx
import pytest

from bot.config import settings
from bot.services import vision_extractor
from bot.services.vision_extractor import (
    MAX_TRANSIENT_RETRIES,
    VisionExtractionError,
    extract_prescription,
)


def _tool_use_response(input_data: dict) -> SimpleNamespace:
    block = SimpleNamespace(type="tool_use", input=input_data)
    return SimpleNamespace(content=[block])


def _fake_client(create_mock: AsyncMock) -> SimpleNamespace:
    return SimpleNamespace(messages=SimpleNamespace(create=create_mock))


def _timeout_error() -> anthropic.APITimeoutError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.APITimeoutError(request=request)


async def test_extract_happy_path(monkeypatch):
    monkeypatch.setattr(vision_extractor.asyncio, "sleep", AsyncMock())
    valid_input = {"medications": [{"name": "Amoxicillin", "frequency_per_day": 2}]}
    create_mock = AsyncMock(return_value=_tool_use_response(valid_input))
    client = _fake_client(create_mock)

    result = await extract_prescription(b"fakebytes", client=client)

    assert result.medications[0].name == "Amoxicillin"
    create_mock.assert_called_once()
    _, kwargs = create_mock.call_args
    assert kwargs["model"] == settings.VISION_MODEL
    assert kwargs["tool_choice"] == {"type": "tool", "name": "record_prescription"}
    assert kwargs["tools"][0]["name"] == "record_prescription"


async def test_extract_retries_transient_then_succeeds(monkeypatch):
    monkeypatch.setattr(vision_extractor.asyncio, "sleep", AsyncMock())
    valid_input = {"medications": [{"name": "Ibuprofen"}]}
    create_mock = AsyncMock(side_effect=[_timeout_error(), _tool_use_response(valid_input)])
    client = _fake_client(create_mock)

    result = await extract_prescription(b"fakebytes", client=client)

    assert result.medications[0].name == "Ibuprofen"
    assert create_mock.call_count == 2


async def test_extract_retries_exhausted_raises(monkeypatch):
    monkeypatch.setattr(vision_extractor.asyncio, "sleep", AsyncMock())
    create_mock = AsyncMock(side_effect=_timeout_error())
    client = _fake_client(create_mock)

    with pytest.raises(VisionExtractionError):
        await extract_prescription(b"fakebytes", client=client)

    assert create_mock.call_count == MAX_TRANSIENT_RETRIES + 1


async def test_extract_schema_invalid_raises(monkeypatch):
    monkeypatch.setattr(vision_extractor.asyncio, "sleep", AsyncMock())
    invalid_input = {"medications": [{"name": "Amoxicillin", "meal_relation": "not-a-real-value"}]}
    create_mock = AsyncMock(return_value=_tool_use_response(invalid_input))
    client = _fake_client(create_mock)

    with pytest.raises(VisionExtractionError):
        await extract_prescription(b"fakebytes", client=client)


async def test_extract_non_prescription_passthrough(monkeypatch):
    monkeypatch.setattr(vision_extractor.asyncio, "sleep", AsyncMock())
    input_data = {"is_prescription": False, "medications": []}
    create_mock = AsyncMock(return_value=_tool_use_response(input_data))
    client = _fake_client(create_mock)

    result = await extract_prescription(b"fakebytes", client=client)

    assert result.is_prescription is False
    assert result.medications == []
