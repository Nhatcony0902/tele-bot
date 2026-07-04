# Phase 1e — Photo Handler + Registration + Dose Resolver

**Effort:** M · **Blocked by:** 1b, 1c, 1d · **Blocks:** 1f

## Files owned

- `bot/handlers/prescription.py` (replace stub docstring with implementation)
- `bot/main.py` (register the photo `MessageHandler`)

## `bot/handlers/prescription.py`

### Module-level dose resolver (secondary design call — see plan.md)

Kept in this module (not a new src file) to respect the enumerated file list while staying
unit-testable via import. Marked for relocation when per-user `MealAnchorTime` scheduling
lands in a later phase.

```python
from datetime import time

DEFAULT_MEAL_ANCHORS: dict[str, time] = {
    "breakfast": time(7, 0),
    "lunch": time(12, 0),
    "dinner": time(19, 0),
    "bedtime": time(22, 0),
}

def resolve_dose_times(med: ExtractedMedication) -> list[time]:
    """Concrete DoseTime clock times for a medication.
    - explicit_times present -> use them verbatim.
    - else map meal_relation + frequency_per_day to DEFAULT_MEAL_ANCHORS slots
      (before/after -> breakfast/lunch/dinner by frequency; bedtime -> bedtime;
       empty_stomach/none -> breakfast-anchored by frequency).
    Always returns >=1 time so the non-null DoseTime constraint holds; falls back to
    a single breakfast anchor when nothing is stated."""
```

Keep the meal->time mapping table-driven off `DEFAULT_MEAL_ANCHORS` (no inline magic times).

### Handler

```python
async def handle_prescription_photo(update, context) -> None:
    """Photo message -> extract -> persist (pending_confirm) -> plain-text summary.
    Phase 2 will attach Confirm/Edit/Discard inline buttons to this same reply."""
```

Flow:
1. `chat_id = update.effective_chat.id`.
2. Optional "reading your prescription…" ack reply (nice UX; the vision call can take
   seconds).
3. Download: `photo = update.message.photo[-1]` (largest);
   `tg_file = await context.bot.get_file(photo.file_id)`;
   `image_bytes = bytes(await tg_file.download_as_bytearray())`.
4. `extracted = await extract_prescription(image_bytes, "image/jpeg")` inside try/except
   `VisionExtractionError` → reply "Sorry, I couldn't read that prescription. Please resend
   a clearer photo, or type your medications manually." and return (no DB write).
5. Guard: `if not extracted.is_prescription or not extracted.medications:` → reply asking
   for a clear prescription photo; return.
6. Map: for each `ExtractedMedication` build a `MedicationSpec` (fields 1:1 +
   `dose_times=resolve_dose_times(med)`).
7. Persist: `async with AsyncSessionLocal() as session:` →
   `get_or_create_user(session, chat_id)` (reuse) →
   `create_prescription_with_medications(session, user.id, extracted.prescribed_date,
   extracted.doctor_note, specs)`.
8. `await update.message.reply_text(format_summary(prescription))`.

### `format_summary(prescription) -> str` (standalone, reused by Phase 2)

Plain text: prescribed date + doctor note (if any), then per medication a line with name,
dosage, meal relation, frequency/times, duration. End with a note that Phase 2 confirm
buttons will attach here later ("Reply to confirm — buttons coming soon"). No
`InlineKeyboardMarkup` in Phase 1.

## `bot/main.py`

```python
from telegram.ext import Application, CommandHandler, MessageHandler, filters
from bot.handlers.prescription import handle_prescription_photo
...
application.add_handler(MessageHandler(filters.PHOTO, handle_prescription_photo))
```

Add after the existing `CommandHandler("start", start)` line. This single line is the
feature's on/off switch (rollback = remove it).

## Error handling (task req #6 — never crash the handler)

Every failure mode (`VisionExtractionError` from API/validation, non-prescription image)
degrades to a user-facing reply + early return. Any unexpected exception should also be
caught at the handler boundary with a generic apology reply so a bad photo never kills the
handler thread. Log the real error; surface a friendly message.

## Verification

`tests/test_prescription_handler.py` (Phase 1f) + manual smoke: send a prescription photo
to the running bot, expect a plain-text summary; send a random photo, expect the
"couldn't read it" reply.

```bash
pytest tests/test_prescription_handler.py -v
python -m bot.main   # manual: photo in Telegram -> summary reply
```

## Rollback

Remove the `MessageHandler` line in `main.py`; revert `prescription.py` to stub. Any rows
already written are inert (`pending_confirm`, never scheduled).
