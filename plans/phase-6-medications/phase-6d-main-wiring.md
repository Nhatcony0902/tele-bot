# Phase 6d — Main wiring

**File owned:** `bot/main.py` (additive only).

## Changes

Add to the imports:

```python
from bot.handlers.medications import editmed, handle_medication_callback, medications
```

Add to `build_application`, after the existing `stats` registration:

```python
    application.add_handler(CommandHandler("medications", medications))   # NEW (Phase 6)
    application.add_handler(CommandHandler("editmed", editmed))           # NEW (Phase 6)
    application.add_handler(CallbackQueryHandler(handle_medication_callback, pattern=r"^med:"))  # NEW (Phase 6)
```

`CommandHandler` and `CallbackQueryHandler` are already imported. No other change to `main.py`.

## Verify

- `python -m bot.main` still imports cleanly (no circular import — `medications.py` does not import
  from `main.py`).
- `pytest tests/ -v` unaffected by this file (no test imports `bot.main` directly today; confirm this
  still holds after 6c/6d land).
