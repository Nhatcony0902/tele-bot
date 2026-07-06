# Phase 3c — Scheduler Lifecycle in main

**Effort:** S · **Blocked by:** 3b · **Blocks:** 3f · **Parallel-safe with:** 3e

Start the scheduler on PTB's own asyncio loop via `post_init`, stop it via `post_shutdown`. This is
the loop-ownership fix (plan R3): the scheduler is **constructed** at import (3b) but **started**
only once the loop is running — never at import time or before `run_polling()`.

## File owned

- `bot/main.py`

## Changes

```python
# add the scheduler lifecycle import
from bot.services.scheduler_service import shutdown_scheduler, start_scheduler
from telegram.ext import Application  # (already imported)


async def _on_startup(application: Application) -> None:
    """post_init hook: the asyncio loop is running now, so it is safe to start the scheduler."""
    start_scheduler()


async def _on_shutdown(application: Application) -> None:
    """post_shutdown hook: stop the scheduler as the bot tears down."""
    shutdown_scheduler()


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
    return application
```

### Notes

- **`post_init` receives the `Application`** — do NOT pass it (or anything from it) into the
  scheduler or any job. The scheduler holds no reference to the `Application`; jobs carry only
  `dose_time_id` (plan R1). Phase 4 wires the bot into `fire_dose_reminder` via its own module-level
  reference, not via the job args — that is Phase 4's seam concern, not Phase 3's.
- `post_init` runs after the loop starts and before polling begins → `scheduler.start()` has a
  running loop (the R3 fix). `post_shutdown` runs during teardown → clean `shutdown(wait=False)`.
- The existing three `add_handler` lines are unchanged; only the builder chain grows two hooks and
  one import line is added.

## Verification

```bash
python -c "import bot.main; bot.main.build_application"   # imports + wires cleanly (no import-time scheduler start)
pytest tests/ -v
```

(`build_application` requires `settings.BOT_TOKEN`; if unset in the test env, assert `import bot.main`
succeeds — the lifecycle hooks are exercised behaviorally by the running bot, not by the unit suite.
Importing the module must NOT start the scheduler, proving the R3 fix.)

## Rollback

Remove the `.post_init(_on_startup).post_shutdown(_on_shutdown)` from the builder chain, the two hook
functions, and the `scheduler_service` import. The scheduler is then constructed but never started —
no jobs fire or persist.
