# Phase 4f — Main wiring (`set_bot` + `dl:` handler)

**Effort:** S · **Blocked by:** 4c (handler), 4d (`set_bot`) · **Blocks:** 4g · **Parallel-safe with:** 4e

Two additive wirings in `main.py`: cache the live `Bot` in the notifier singleton at startup, and
register the Taken-button `CallbackQueryHandler`.

## File owned

- `bot/main.py`

## Changes

```python
# add imports
from bot.handlers.dose_log import handle_dose_log_callback
from bot.services.notifier import set_bot


async def _on_startup(application: Application) -> None:
    """post_init hook: the asyncio loop is running now, so it is safe to start the
    scheduler AND to cache the live Bot handle for the reminder jobs."""
    set_bot(application.bot)     # NEW (Phase 4): cache the process-lifetime Bot for fire_dose_reminder
    start_scheduler()


def build_application() -> Application:
    application = (
        Application.builder()
        .token(settings.BOT_TOKEN)
        .post_init(_on_startup)
        .post_shutdown(_on_shutdown)
        .build()
    )
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.PHOTO, handle_prescription_photo))
    application.add_handler(CallbackQueryHandler(handle_confirm_callback, pattern=r"^rx:"))
    application.add_handler(CallbackQueryHandler(handle_dose_log_callback, pattern=r"^dl:"))   # NEW (Phase 4)
    return application
```

### Notes

- **`set_bot` runs in `post_init`** — the same hook that already runs `start_scheduler()`, where the
  asyncio loop is running and before polling begins. This guarantees the Bot handle is set before any
  reminder job can fire (plan R4). `_on_shutdown` is unchanged (the notifier singleton needs no
  teardown; it dies with the process).
- **Distinct `pattern`s** — `^rx:` (confirm) and `^dl:` (dose-log) never overlap, so the two
  `CallbackQueryHandler`s route unambiguously. Registration order is irrelevant given the disjoint
  prefixes.
- Purely additive: two imports, one line in `_on_startup`, one `add_handler`. No existing line changes.

## Verification

```bash
python -c "import bot.main; bot.main.build_application"   # imports + wires cleanly
pytest tests/ -v
```

(`build_application` needs `settings.BOT_TOKEN`; if unset in the test env, assert `import bot.main`
succeeds — the `post_init` wiring is exercised behaviorally by the running bot, not the unit suite.)

## Rollback

Remove `set_bot(application.bot)` from `_on_startup`, the `^dl:` `CallbackQueryHandler` line, and the
two added imports. The Bot handle is never cached and Taken taps go unrouted (harmless once 4d/4e are
also rolled back — no such buttons are sent).
