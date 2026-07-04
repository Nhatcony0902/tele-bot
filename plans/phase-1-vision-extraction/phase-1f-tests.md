# Phase 1f — Tests

**Effort:** M · **Blocked by:** 1c, 1d, 1e

Reuse `tests/conftest.py` (`session`/`engine` fixtures, temp-file SQLite, FK pragma) and
`pytest.ini` (`asyncio_mode = auto`, so `async def test_*` needs no decorator). Establish
two new patterns: mocking the Anthropic client, and mocking a Telegram photo `Update`.
**No test may hit the real Anthropic API or a real Telegram server.**

## Files owned

- `tests/test_vision_extractor.py` (new)
- `tests/test_prescription_handler.py` (new)
- `tests/test_repository.py` (additions)

## `tests/test_vision_extractor.py`

Inject a fake client via the `client=` param of `extract_prescription` (no monkeypatching
of the singleton needed). Build a fake `AsyncAnthropic` whose `messages.create` is an
`AsyncMock` returning an object with `.content = [<tool_use block>]`, the block's `.input`
being a dict matching `ExtractedPrescription`.

- `test_extract_happy_path` — fake returns a valid tool_use input → returns a populated
  `ExtractedPrescription`; assert `messages.create` called with `tool_choice` forcing the
  tool and `model == settings.VISION_MODEL`.
- `test_extract_retries_transient_then_succeeds` — `messages.create` side_effect raises a
  transient error (e.g. `APITimeoutError`) once, then returns a valid response; assert final
  success and call count == 2. (Patch/monkeypatch `asyncio.sleep` to no-op so the test is fast.)
- `test_extract_retries_exhausted_raises` — always raises transient → `VisionExtractionError`
  after `MAX_TRANSIENT_RETRIES + 1` attempts.
- `test_extract_schema_invalid_raises` — tool_use `.input` violates the schema (bad
  `meal_relation`) → `VisionExtractionError`.
- `test_extract_non_prescription_passthrough` — `is_prescription=False` returns cleanly
  (the handler, not the service, decides what to do).

> Constructing real `anthropic` exception instances may need specific ctor args — verify the
> SDK's exception signatures at implement time; if awkward, define local `class _Timeout(...)`
> subclasses or use the SDK's actual classes.

## `tests/test_prescription_handler.py`

Mock the Telegram `Update`/`context` with `unittest.mock` (`MagicMock` + `AsyncMock`):
- `update.effective_chat.id`, `update.message.photo = [MagicMock(file_id="f")]`,
  `update.message.reply_text = AsyncMock()`.
- `context.bot.get_file = AsyncMock(return_value=MagicMock(
     download_as_bytearray=AsyncMock(return_value=bytearray(b"jpegbytes"))))`.
- Monkeypatch `bot.handlers.prescription.extract_prescription` to an `AsyncMock` returning a
  canned `ExtractedPrescription` (avoid the API entirely).
- Monkeypatch `bot.handlers.prescription.AsyncSessionLocal` to the test `session` fixture's
  factory (or patch it to yield the fixture session) so writes land in the temp DB.

Tests:
- `test_photo_persists_and_replies` — canned extraction with 2 meds → asserts a
  `Prescription` (status `pending_confirm`) + 2 `Medication` + expected `DoseTime` rows
  exist, and `reply_text` was called once with a summary containing the drug names.
- `test_vision_failure_replies_gracefully` — `extract_prescription` raises
  `VisionExtractionError` → `reply_text` called with the "couldn't read it" message and **no**
  `Prescription` row written.
- `test_non_prescription_image_replies` — canned extraction `is_prescription=False` → asking
  reply, no DB write.
- `test_resolve_dose_times` — unit-test the pure `resolve_dose_times`: explicit times pass
  through; frequency+meal_relation maps onto `DEFAULT_MEAL_ANCHORS`; always ≥1 time.

## `tests/test_repository.py` (additions)

- `test_create_prescription_with_medications` — using the `session` fixture + a user from
  `get_or_create_user`, call `create_prescription_with_medications` with two `MedicationSpec`
  (one with 2 dose times, one with 1) → assert the Prescription exists with default status,
  2 medications, 3 total dose times, correct FK linkage, and that it committed atomically
  (all-or-nothing).

## Verification (full suite, zero failures gate)

```bash
pytest tests/ -v
```

Pass criterion: all existing tests (2 in `test_repository.py`) plus every new test green.
Per the project's Test-Pass Gate, zero failures before Phase 1 is "done".

## Rollback

Delete the two new files; revert the `test_repository.py` additions.
