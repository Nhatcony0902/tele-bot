"""Anthropic vision call: prescription photo -> structured JSON.

Uses forced Anthropic tool-use (D2) so the model's response is a typed
`tool_use` block validated directly against `ExtractedPrescription`, rather
than parsing free-text JSON. Transient API errors are retried a bounded
number of times with short backoff (D4); non-transient errors and exhausted
retries degrade to `VisionExtractionError`, which the handler catches and
replies to gracefully -- it never propagates out of the handler.
"""

import asyncio
import base64
import logging

import anthropic
from pydantic import ValidationError

from bot.config import settings
from bot.schemas.prescription import ExtractedPrescription

logger = logging.getLogger(__name__)

MAX_TRANSIENT_RETRIES = 2

_TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 529}

_TOOL_NAME = "record_prescription"

_EXTRACTION_PROMPT = (
    "You are reading a photo of a medical prescription. Call the "
    "`record_prescription` tool with every medication you can identify: its "
    "name, dosage, meal relation (before/after/empty_stomach/bedtime/none), "
    "frequency per day, any explicit clock times printed on the script, "
    "duration in days, start date, and any doctor note. Do not guess values "
    "that are not visible on the photo -- leave those fields null. If the "
    "photo does not show a prescription, set is_prescription to false and "
    "leave medications empty."
)

# Module-level singleton, built lazily so importing this module never
# requires ANTHROPIC_API_KEY to be present at test-collection time.
_client: anthropic.AsyncAnthropic | None = None


class VisionExtractionError(Exception):
    """Raised when extraction fails (retries exhausted, non-transient API
    error, or the tool output fails schema validation). The handler catches
    this and replies gracefully -- it never propagates out of the handler."""


def _get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        # max_retries=0: this module owns retry policy (D4) explicitly,
        # rather than relying on (and double-counting) the SDK's own retries.
        _client = anthropic.AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY, max_retries=0)
    return _client


def _is_transient(exc: Exception) -> bool:
    """Transient errors are worth retrying: timeouts, connection drops, and
    the specific 4xx/5xx status codes that indicate a temporary condition."""
    if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code in _TRANSIENT_STATUS_CODES
    return False


def _parse_response(response) -> ExtractedPrescription:
    tool_use_block = next(
        (block for block in response.content if getattr(block, "type", None) == "tool_use"),
        None,
    )
    if tool_use_block is None:
        logger.error("Vision API response contained no tool_use block: %r", response)
        raise VisionExtractionError("Vision API did not return structured output")

    try:
        return ExtractedPrescription.model_validate(tool_use_block.input)
    except ValidationError as exc:
        logger.error("Vision API tool output failed schema validation: %s", exc)
        raise VisionExtractionError("Vision API returned invalid structured output") from exc


async def extract_prescription(
    image_bytes: bytes,
    media_type: str = "image/jpeg",
    *,
    client: anthropic.AsyncAnthropic | None = None,
) -> ExtractedPrescription:
    """Send a prescription photo to Claude vision and return the validated
    structured extraction.

    `client` allows dependency injection of a fake `AsyncAnthropic` in tests;
    by default a lazily-built module-level singleton is used.
    """
    active_client = client if client is not None else _get_client()
    encoded_image = base64.standard_b64encode(image_bytes).decode()

    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": encoded_image,
                    },
                },
                {"type": "text", "text": _EXTRACTION_PROMPT},
            ],
        }
    ]
    tools = [
        {
            "name": _TOOL_NAME,
            "description": "Record the structured contents of a prescription photo.",
            "input_schema": ExtractedPrescription.model_json_schema(),
        }
    ]
    tool_choice = {"type": "tool", "name": _TOOL_NAME}

    last_error: Exception | None = None
    for attempt in range(MAX_TRANSIENT_RETRIES + 1):
        try:
            response = await active_client.messages.create(
                model=settings.VISION_MODEL,
                max_tokens=2048,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
            )
        except Exception as exc:  # classified via _is_transient below
            last_error = exc
            if _is_transient(exc) and attempt < MAX_TRANSIENT_RETRIES:
                logger.warning(
                    "Transient error calling vision API (attempt %s/%s): %s",
                    attempt + 1,
                    MAX_TRANSIENT_RETRIES + 1,
                    exc,
                )
                await asyncio.sleep(2**attempt)
                continue
            logger.error("Vision API call failed: %s", exc)
            raise VisionExtractionError("Vision API call failed") from exc
        else:
            return _parse_response(response)

    # Unreachable: the loop above always either returns or raises.
    raise VisionExtractionError("Vision API call failed") from last_error
