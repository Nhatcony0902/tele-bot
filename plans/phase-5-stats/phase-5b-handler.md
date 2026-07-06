# Phase 5b — `/stats` command handler

**Effort:** M · **Blocked by:** 5a (imports `AdherenceStats` + `get_adherence_stats`) · **Blocks:** 5c (wiring), 5d (handler tests)

Replace the `stats.py` stub docstring with the real `/stats` `CommandHandler`. Mirrors `start.py`'s
command shape (`update.effective_chat.id → get_or_create_user → AsyncSessionLocal → reply_text`) and
keeps window/format logic in small **pure, independently testable** helpers.

## File owned

- `bot/handlers/stats.py` (replace stub)

## Implementation

```python
"""`/stats` weekly/monthly adherence summary command.

Replies with an overall adherence % (taken / (taken + missed)) plus a
per-medication breakdown over a trailing window: `/stats` = last 7 days,
`/stats month` = last 30 days (today inclusive). pending/skipped doses are
excluded from the formula; an empty window replies 'no data yet' instead of
dividing by zero.

Windows are computed in naive local wall-clock (date.today() / datetime.combine)
to match DoseLog.scheduled_at, which Phase 4 writes via naive datetime.now() --
the models store all DateTime columns as timezone-naive local values.

Ownership: a text command carries no forgeable foreign id (unlike the rx:/dl:
callbacks), so no ownership check is needed -- it reads only the caller's own chat
via update.effective_chat.id -> get_or_create_user -> user.id, and
get_adherence_stats is scoped to that user_id (the access boundary).

Non-goals (enforced): imports nothing from notifier.py / scheduler_service.py /
confirm.py / dose_log.py. No historical charts, per-day breakdowns, or export.
"""

from datetime import date, datetime, time, timedelta

from telegram import Update
from telegram.ext import ContextTypes

from bot.db.repository import AdherenceStats, get_adherence_stats, get_or_create_user
from bot.db.session import AsyncSessionLocal

_DEFAULT_DAYS = 7
_MONTH_DAYS = 30
_MONTH_ARG = "month"
_USAGE = "Usage: /stats (last 7 days) or /stats month (last 30 days)."


def _window_bounds(days: int, today: date) -> tuple[datetime, datetime]:
    """Half-open [start, end) window covering the trailing `days` days, today
    inclusive. end = midnight after today so all of today's doses are included and
    there is no upper-edge off-by-one (plan R1). Naive datetimes -- matches
    DoseLog.scheduled_at's wall-clock convention (plan R4). `today` is a parameter
    so the window math is unit-testable without freezing the clock."""
    start = datetime.combine(today - timedelta(days=days - 1), time.min)
    end = datetime.combine(today + timedelta(days=1), time.min)
    return start, end


def _percent(taken: int, missed: int) -> str:
    """Adherence percent as a rounded whole number, e.g. '86%'. Caller guarantees
    taken + missed > 0 (every listed medication has >=1 resolved dose)."""
    return f"{round(100 * taken / (taken + missed))}%"


def _format_stats(stats: AdherenceStats, days: int) -> str:
    """Render the adherence summary. Overall totals are summed here from
    per_medication (SSOT). Empty breakdown -> 'no data yet' (guards R3 -- no
    division happens on this branch)."""
    header = f"📊 Adherence — last {days} days"
    if not stats.per_medication:
        return f"{header}\n\nNo data yet — no taken or missed doses recorded in this window."

    total_taken = sum(m.taken for m in stats.per_medication)
    total_missed = sum(m.missed for m in stats.per_medication)

    lines = [
        header,
        "",
        f"Overall: {_percent(total_taken, total_missed)} "
        f"({total_taken}/{total_taken + total_missed} doses taken)",
        "",
    ]
    lines.extend(
        f"• {m.name}: {_percent(m.taken, m.missed)} ({m.taken}/{m.taken + m.missed})"
        for m in stats.per_medication
    )
    return "\n".join(lines)


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle `/stats [month]`: reply with the trailing-window adherence summary.

    Empty args -> last 7 days; first arg == 'month' (case-insensitive) -> last 30
    days; any other first arg -> neutral usage hint (no silent default, no DB
    touch)."""
    args = context.args
    if args:
        if args[0].lower() == _MONTH_ARG:
            days = _MONTH_DAYS
        else:
            await update.message.reply_text(_USAGE)
            return
    else:
        days = _DEFAULT_DAYS

    window_start, window_end = _window_bounds(days, date.today())

    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, update.effective_chat.id)
        adherence = await get_adherence_stats(session, user.id, window_start, window_end)

    await update.message.reply_text(_format_stats(adherence, days))
```

### Rendered message shape (reference)

```
📊 Adherence — last 7 days

Overall: 86% (12/14 doses taken)

• Amoxicillin: 90% (9/10)
• Ibuprofen: 75% (3/4)
```

No-data window:

```
📊 Adherence — last 7 days

No data yet — no taken or missed doses recorded in this window.
```

### Implementation notes

- **No outer `try/except` wrapper** — matches `start.py` (a command has no callback spinner to clear,
  and PTB's default error handler catches any escape). KISS; the callback handlers' last-resort guard
  exists to clear the inline spinner, which does not apply here.
- **`context.args`** is PTB's whitespace-split argument list for a `CommandHandler`. `/stats month
  extra` → `args[0] == "month"` → 30 days (trailing tokens ignored). `/stats week` → usage hint.
- **`get_or_create_user`** makes `/stats` from a never-`/start`-ed chat robust (creates the row, then
  "no data yet").
- **English UI labels** match `start.py`/`confirm.py`; only the Phase-4 reminder prefix is Vietnamese
  (accepted mixed-language convention, no localization built).

## Verification

Covered by `tests/test_stats_handler.py` in 5d. Quick smoke:

```bash
python -c "from bot.handlers.stats import stats, _window_bounds, _format_stats, _percent; print('ok')"
pytest tests/ -v
```

## Rollback

Restore `stats.py` to its stub docstring. `main.py` (5c) imports `stats`, so roll 5b back together
with 5c.
