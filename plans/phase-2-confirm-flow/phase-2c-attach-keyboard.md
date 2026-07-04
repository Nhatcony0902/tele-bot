# Phase 2c — Attach Keyboard to the Phase-1 Reply

**Effort:** S · **Blocked by:** 2b · **Blocks:** 2e · **Parallel-safe with:** 2d

Two surgical edits to the existing, working Phase-1 handler. Do not refactor anything else in the file.

## File owned

- `bot/handlers/prescription.py` (2 edits only)

## Edit 1 — import the keyboard builder

Add to the existing imports:

```python
from bot.handlers.confirm import build_confirm_keyboard
```

This is the **one-directional** import (`prescription` → `confirm`). `confirm.py` imports nothing
from `prescription.py`, so there is no cycle. (Verify at implement time: `python -c "import bot.main"`
imports cleanly.)

## Edit 2 — attach `reply_markup` to the summary reply

In `handle_prescription_photo`, change the final reply (currently line 162):

```python
# before
await update.message.reply_text(format_summary(prescription))
# after
await update.message.reply_text(
    format_summary(prescription),
    reply_markup=build_confirm_keyboard(prescription.id),
)
```

`prescription.id` is already populated (the row was committed + refreshed by
`create_prescription_with_medications`).

## Optional Edit 3 — reword the trailing summary line (low risk, recommended)

In `format_summary`, the last appended line is currently:

```python
lines.append("Reply to confirm — buttons coming soon.")
```

Reword to reflect that the buttons now exist, e.g.:

```python
lines.append("Tap a button below to confirm, edit, or discard.")
```

**Safe:** no existing test asserts this line (Phase-1 tests assert only drug names and that
`reply_text` was called once). If you prefer maximum surgical minimalism, leave it — but "buttons
coming soon" is now stale copy. Recommend the reword.

## Backwards-compatibility note

`test_photo_persists_and_replies` reads `update.message.reply_text.call_args[0][0]` (positional arg 0
= the summary text). Adding `reply_markup=` as a **keyword** argument does not shift positional args,
so that assertion still passes. Verify:

```bash
pytest tests/test_prescription_handler.py -v
```

## Verification

Full suite green + manual smoke: a prescription photo now replies **with** three inline buttons.

```bash
pytest tests/ -v
python -m bot.main   # manual: photo -> summary + Confirm/Edit/Discard buttons
```

## Rollback

Revert both edits (drop the import + the `reply_markup=` kwarg; restore the trailing line). The
reply reverts to plain text — exact Phase-1 behavior.
