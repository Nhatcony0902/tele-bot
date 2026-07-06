# Phase 5c — Main wiring (`CommandHandler("stats")`)

**Effort:** S · **Blocked by:** 5b (imports `stats`) · **Parallel-safe with:** 5d

Register the `/stats` command on the `Application`. One import + one `add_handler` line, mirroring the
existing `CommandHandler("start", start)` registration.

## File owned

- `bot/main.py`

## Change

Add the import alongside the other handler imports:

```python
from bot.handlers.stats import stats
```

Register the command beside the existing `CommandHandler("start", start)` inside
`build_application()`:

```python
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("stats", stats))   # NEW (Phase 5)
    application.add_handler(MessageHandler(filters.PHOTO, handle_prescription_photo))
    application.add_handler(CallbackQueryHandler(handle_confirm_callback, pattern=r"^rx:"))
    application.add_handler(CallbackQueryHandler(handle_dose_log_callback, pattern=r"^dl:"))
```

### Implementation notes

- `CommandHandler` is **already imported** in `main.py` (`from telegram.ext import Application,
  CallbackQueryHandler, CommandHandler, MessageHandler, filters`) — no import change beyond adding the
  `stats` handler function itself.
- **Registration order is irrelevant** here: `CommandHandler("stats")` matches only the `/stats`
  command and cannot collide with `/start`, the photo `MessageHandler`, or the `rx:`/`dl:`
  `CallbackQueryHandler`s.
- No lifecycle change — `/stats` needs no Bot singleton, no scheduler hook.

## Verification

```bash
python -c "from bot.main import build_application; app = build_application(); print('handlers:', len(app.handlers[0]))"
pytest tests/ -v
```

(Optionally, a live manual check: send `/stats` and `/stats month` to the running bot.)

## Rollback

Remove the `CommandHandler("stats", stats)` line and the `from bot.handlers.stats import stats`
import. `/stats` becomes an unhandled command (harmless no-op).
