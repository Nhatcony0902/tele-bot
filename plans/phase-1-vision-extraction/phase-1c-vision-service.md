# Phase 1c — Vision Service

**Effort:** M · **Blocked by:** 1a, 1b · **Blocks:** 1e · **Parallel-safe with:** 1d

## File owned

- `bot/services/vision_extractor.py` (replace stub docstring with implementation)

## Public surface

```python
class VisionExtractionError(Exception):
    """Raised when extraction fails (retries exhausted, non-transient API error,
    or the tool output fails schema validation). The handler catches this and
    replies gracefully — it never propagates out of the handler."""

async def extract_prescription(
    image_bytes: bytes,
    media_type: str = "image/jpeg",
    *,
    client=None,            # inject a fake AsyncAnthropic in tests; default = module singleton
) -> ExtractedPrescription: ...
```

## Implementation notes

1. **Client:** lazily build `anthropic.AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY)`
   as a module-level singleton; `client` param overrides it (dependency injection for tests
   — no real API hit in the suite). Do NOT construct the client at import time if it would
   require the key during test collection; guard behind the function/first-use.
2. **Request (D2 — forced tool-use):**
   - `model=settings.VISION_MODEL`.
   - One user message with two content blocks: an `image` block
     (`{"type":"image","source":{"type":"base64","media_type":media_type,"data":<b64>}}`)
     and a `text` block with the extraction instruction (see prompt below).
   - `tools=[{"name":"record_prescription","description":..., "input_schema":
     ExtractedPrescription.model_json_schema()}]` and
     `tool_choice={"type":"tool","name":"record_prescription"}` to force structured output.
3. **Prompt (text block):** instruct the model to read the prescription photo and call
   `record_prescription` with every drug, its dosage, meal relation
   (`before/after/empty_stomach/bedtime/none`), frequency per day, any explicit clock
   times printed on the script, duration in days, start date, and doctor note; set
   `is_prescription=false` if the image is not a prescription; do not guess values that
   aren't visible (leave them null). Keep the prompt a module-level constant (no magic
   string inline).
4. **Parse:** find the `tool_use` block in `response.content`, then
   `ExtractedPrescription.model_validate(block.input)`. Wrap `pydantic.ValidationError`
   → `VisionExtractionError`.
5. **Retry (D4):** module constant `MAX_TRANSIENT_RETRIES = 2`. Retry on
   `anthropic.APITimeoutError`, `anthropic.APIConnectionError`, and
   `anthropic.APIStatusError` with status in {429, 500, 502, 503, 529}. Short backoff
   (e.g. `asyncio.sleep(2 ** attempt)`). Non-transient errors and exhausted retries →
   raise `VisionExtractionError` (chain the cause).

## Gotchas

- Telegram delivers photos as JPEG → `media_type="image/jpeg"` is the correct default.
- Encode with `base64.standard_b64encode(image_bytes).decode()`.
- Keep all decision/log surfacing explicit (no silent swallow) — log the underlying error
  before raising `VisionExtractionError`.

## Verification

Covered by `tests/test_vision_extractor.py` (Phase 1f) with a mocked client:
happy path, transient-retry-then-success, retries-exhausted → `VisionExtractionError`,
schema-invalid tool output → `VisionExtractionError`.

```bash
pytest tests/test_vision_extractor.py -v
```

## Rollback

Revert to stub docstring; only 1e imports it.
