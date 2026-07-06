# Phase 4d — Notifier (Bot singleton + send logic) — CONTRACT HUB

**Effort:** M · **Blocked by:** 4c (imports `build_taken_keyboard`) · **Blocks:** 4e (fire calls send), 4f (`set_bot`)

Replace the `notifier.py` stub with the module-level `Bot` singleton and the actual send logic.
**This is the contract hub** (contract-first): its `set_bot`/`get_bot` + `send_dose_reminder`/
`format_reminder_text` surface is consumed by 4e (`fire_dose_reminder`) and 4f (`main._on_startup`).
Pin its public surface before 4e/4f/4g.

## File owned

- `bot/services/notifier.py` (replace stub)

## Module docstring (replaces the current stub)

```python
"""Dose-reminder sending + the live Bot handle (Phase 4).

Holds a module-level singleton reference to the running python-telegram-bot `Bot`
(set once from main._on_startup / post_init, where the asyncio loop is already
running) so the standalone APScheduler job `fire_dose_reminder` can send messages
without threading the Application through picklable job args.

Why a module singleton and NOT context.bot_data: PTB's persistence layer replaces
cached Bot instances with a placeholder on serialize -- bot_data is the wrong tool
for a live process-lifetime handle. `application.bot` is verified safe to cache for
the whole process (not per-request scoped). get_bot() raises if unset
(errors-over-silent-fallbacks: a missing bot is a loud failure, never a silent
no-send).

Non-goals (enforced): imports nothing from bot/handlers/stats.py (Phase 5).
"""
```

## Bot singleton

```python
import logging

from telegram import Bot
from telegram.error import TelegramError

from bot.handlers.dose_log import build_taken_keyboard

logger = logging.getLogger(__name__)

_bot: Bot | None = None

_REMINDER_PREFIX = "⏰ Đến giờ uống: "


def set_bot(bot: Bot) -> None:
    """Cache the running Application's Bot for the process lifetime. Called once from
    main._on_startup (post_init), beside start_scheduler(), where the loop is running."""
    global _bot
    _bot = bot
    logger.info("Notifier bot handle set")


def get_bot() -> Bot:
    """Return the cached Bot. Raises RuntimeError if set_bot was never called
    (errors-over-silent-fallbacks -- never silently skip a reminder)."""
    if _bot is None:
        raise RuntimeError("Notifier bot handle is not set; call set_bot() in main._on_startup")
    return _bot
```

## Message formatting (reuses `format_summary`'s convention)

```python
def format_reminder_text(name: str, dosage: str | None, meal_relation: str | None) -> str:
    """One-line reminder text, e.g. "⏰ Đến giờ uống: Amoxicillin 500mg (after)".

    Reuses handlers/prescription.py::format_summary's mechanical join convention
    (NOT a new format): dosage only if present; (meal_relation) only if present AND
    != 'none', rendered via .replace('_', ' '). Takes primitives (not an ORM object)
    so this module needs no models import."""
    parts = [f"{_REMINDER_PREFIX}{name}"]
    if dosage:
        parts.append(dosage)
    if meal_relation and meal_relation != "none":
        parts.append(f"({meal_relation.replace('_', ' ')})")
    return " ".join(parts)
```

- **Localization note (see plan Design decisions):** the `meal_relation` token renders in English
  (`before`/`after`/`empty stomach`/`bedtime`) because that is what the convention produces from the
  stored values; only the fixed prefix is Vietnamese. Translating the tokens is out of scope (YAGNI).

## Send logic

```python
async def send_dose_reminder(chat_id: int, dose_log_id: int, text: str) -> bool:
    """Send one dose reminder with the "✅ Đã uống" button. Returns True on success,
    False on a caught TelegramError (RetryAfter / blocked user / chat-not-found).

    Wraps bot.send_message in try/except telegram.error.TelegramError (log + continue)
    so a send failure never escapes the scheduler job -- mirrors the last-resort
    discipline in handlers/confirm.py. NO AIORateLimiter (single-user cadence, YAGNI
    -- deliberately deferred, see plan)."""
    try:
        await get_bot().send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=build_taken_keyboard(dose_log_id),
        )
        return True
    except TelegramError as exc:
        logger.warning("Failed to send dose reminder for dose_log %s to chat %s: %s", dose_log_id, chat_id, exc)
        return False
```

### Notes

- **Import direction:** `notifier` → `dose_log` (`build_taken_keyboard`) is one-directional, mirroring
  `prescription` → `confirm` (`build_confirm_keyboard`). `dose_log.py` imports nothing from `notifier`,
  so there is no cycle.
- **`get_bot()` inside `send_dose_reminder`** satisfies plan point 3's "the fire path resolves the bot
  via the notifier singleton" — `fire_dose_reminder` reaches the bot only through this module (its
  deferred import), never via job args.
- **No `stats` import.** 4g asserts it (mirrors the scheduler's no-import guard).

## Verification

```bash
python -c "import bot.services.notifier as n; print(n.set_bot, n.get_bot, n.send_dose_reminder)"
python -c "from bot.services.notifier import format_reminder_text as f; print(f('Amoxicillin','500mg','after'))"
pytest tests/test_notifier.py -v
```

Expect the format smoke to print `⏰ Đến giờ uống: Amoxicillin 500mg (after)`.

## Rollback

Restore `notifier.py` to its stub docstring. `fire_dose_reminder` (4e) + `main.py` (4f) reference its
surface — roll back together with them.
