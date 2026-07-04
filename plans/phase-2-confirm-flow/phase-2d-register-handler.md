# Phase 2d — Register the CallbackQueryHandler

**Effort:** S · **Blocked by:** 2b · **Blocks:** 2e · **Parallel-safe with:** 2c

One import + one `add_handler` line in `main.py`. This line is the feature's on/off switch.

## File owned

- `bot/main.py`

## Changes

```python
# add to the telegram.ext import line
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

# add the confirm-handler import
from bot.handlers.confirm import handle_confirm_callback

# inside build_application(), after the PHOTO MessageHandler:
application.add_handler(CallbackQueryHandler(handle_confirm_callback, pattern=r"^rx:"))
```

### Notes

- `pattern=r"^rx:"` scopes this handler to **only** the Phase-2 `rx:<action>:<id>` callbacks, leaving
  room for other callback namespaces in later phases without collision.
- Order relative to the other handlers does not matter here — `CallbackQueryHandler` only ever
  receives `CallbackQuery` updates, disjoint from `CommandHandler`/`MessageHandler(filters.PHOTO)`.
- PTB 22.8 ships `CallbackQueryHandler` — no dependency change.

## Verification

```bash
python -c "import bot.main; bot.main.build_application"   # imports + wires cleanly (no circular import)
pytest tests/ -v
```

(`build_application` requires `settings.BOT_TOKEN`; if it is unset in the test env, assert the import
+ handler wiring via a monkeypatched token or just confirm `import bot.main` succeeds — the callback
path itself is exercised directly in 2e, not through `build_application`.)

## Rollback

Remove the `CallbackQueryHandler` line (and the unused `CallbackQueryHandler` import + `handle_confirm_callback`
import). Buttons still render but taps no-op (Telegram shows a spinner until timeout). For a full off,
also revert 2c.
