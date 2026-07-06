# Phase 5d — Tests

**Effort:** M · **Blocked by:** 5a, 5b · **Parallel-safe with:** 5c

Two **new** files: `tests/test_stats_repository.py` (the aggregation query) and
`tests/test_stats_handler.py` (arg parsing, window bounds, message content, no-data reply). **No
existing test file is modified** — unlike Phase 4's R6, Phase 5 is additive to the test suite too.

Reuses `conftest.py`'s temp-file-SQLite `session` fixture, `_SessionLocalStub` from
`tests.test_prescription_handler`, and the `MagicMock`-update / `AsyncMock`-reply style. **No new test
framework / mocking library** beyond the already-present `pytest` + `pytest-asyncio`.

## Files owned

- `tests/test_stats_repository.py` (new)
- `tests/test_stats_handler.py` (new)

## `tests/test_stats_repository.py` (new)

Seed via the existing repo helpers (`get_or_create_user`,
`create_prescription_with_medications` / `MedicationSpec`, `create_dose_log`). Because
`get_adherence_stats` counts by `status`, tests set `DoseLog.status` (and `scheduled_at`) explicitly
after seeding — either by mutating the returned `DoseLog` + `await session.commit()`, or via
`mark_dose_taken` / `mark_dose_missed`. A small helper builds a resolved log at a chosen
`scheduled_at`:

```python
from datetime import datetime, time, timedelta

from bot.db.repository import (
    MedicationSpec, create_dose_log, create_prescription_with_medications,
    get_adherence_stats, get_or_create_user,
)


async def _seed_med(session, user_id, name, dose_time=time(8, 0)):
    rx = await create_prescription_with_medications(
        session, user_id, None, None,
        [MedicationSpec(name=name, dosage="500mg", dose_times=[dose_time])],
    )
    return rx.medications[0].dose_times[0]        # the DoseTime


async def _log(session, dose_time_id, status, scheduled_at):
    dl = await create_dose_log(session, dose_time_id, scheduled_at)
    dl.status = status
    await session.commit()
    return dl
```

| Test | Asserts |
|------|---------|
| `test_mixed_statuses_counts_only_resolved` | one med with taken×3, missed×1, pending×2, skipped×1 all inside the window → that med's `MedicationAdherence(taken=3, missed=1)`; pending+skipped ignored (plan R6). |
| `test_multiple_medications_breakdown` | two meds with different taken/missed counts → two `MedicationAdherence` rows with the right per-med tallies, ordered by name. |
| `test_boundary_inside_and_outside_window` | with `window=[start, end)` (7-day), rows at `start` (in), `start - 1µs` (out), `end - 1µs` late-today (in), and at `end` midnight (out) → only the two in-window rows counted (plan R1). Repeat for a 30-day window. |
| `test_zero_data_returns_empty` | user with no dose_logs (or none in window) → `per_medication == []` (drives the handler's "no data yet"). |
| `test_only_pending_medication_excluded` | a med whose only in-window logs are `pending` → absent from `per_medication` (no confusing 0/0). |
| `test_user_isolation` (plan R2) | seed user A (chat 42) and user B (chat 99), each with resolved logs; `get_adherence_stats(session, userA.id, …)` returns **only** A's meds — B's never appear. |
| `test_same_name_medications_not_merged` (plan R7) | two distinct meds both named "Paracetamol" with resolved logs → **two** breakdown rows, not one merged tally. |
| `test_out_of_window_older_logs_excluded` | a taken log dated 10 days before a 7-day window's start → excluded; only in-window resolved logs counted. |

> **D1 = B delta (only if D1 resolves to B):** add `test_inactive_medication_excluded` — a med with
> `is_active=False` and resolved in-window logs is **absent** from `per_medication`. Under the
> recommended **D1 = A**, add the inverse guard `test_inactive_medication_still_counted` instead (a
> discarded med's in-window resolved logs still appear — the historical-accuracy regression guard for
> R5).

## `tests/test_stats_handler.py` (new)

Mock the `Update` entirely (no real Telegram); reuse `_SessionLocalStub`. Monkeypatch the handler
module's `AsyncSessionLocal` to the stub so the handler shares the test's `session`, and seed via the
repo helpers.

```python
from datetime import date, datetime, time
from unittest.mock import AsyncMock, MagicMock

from bot.db.repository import (
    AdherenceStats, MedicationAdherence, MedicationSpec, create_dose_log,
    create_prescription_with_medications, get_or_create_user,
)
from bot.handlers import stats as stats_handler
from tests.test_prescription_handler import _SessionLocalStub


def _make_update(chat_id=42) -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = chat_id
    update.message.reply_text = AsyncMock()
    return update


def _make_context(args) -> MagicMock:
    context = MagicMock()
    context.args = args          # PTB CommandHandler arg list, e.g. [] or ["month"]
    return context
```

### Pure-helper unit tests (no DB, no mocks)

| Test | Asserts |
|------|---------|
| `test_window_bounds_default_7_days` | `_window_bounds(7, date(2026, 7, 6))` → `start == datetime(2026, 6, 30, 0, 0)`, `end == datetime(2026, 7, 7, 0, 0)` (7 calendar days, today inclusive, half-open). |
| `test_window_bounds_month_30_days` | `_window_bounds(30, date(2026, 7, 6))` → `start == datetime(2026, 6, 7, 0, 0)`, `end == datetime(2026, 7, 7, 0, 0)`. |
| `test_percent_rounds` | `_percent(9, 1) == "90%"`; `_percent(2, 1) == "67%"` (rounded). |
| `test_format_stats_full` | `_format_stats(AdherenceStats([MedicationAdherence("Amoxicillin", 9, 1), MedicationAdherence("Ibuprofen", 3, 1)]), 7)` → text contains `"last 7 days"`, `"Overall: 86% (12/14 doses taken)"`, `"• Amoxicillin: 90% (9/10)"`, `"• Ibuprofen: 75% (3/4)"`. |
| `test_format_stats_no_data` | `_format_stats(AdherenceStats([]), 30)` → text contains `"last 30 days"` and `"No data yet"`; **no** `%` division occurs (plan R3). |

### Handler tests (mocked update/context, stubbed session)

| Test | Asserts |
|------|---------|
| `test_default_replies_7_day_summary` | seed resolved logs for chat 42 inside the last 7 days; `context.args == []` → `reply_text` called once with text containing `"last 7 days"` and the correct overall %. |
| `test_month_arg_replies_30_day_summary` | `context.args == ["month"]` → text contains `"last 30 days"`. |
| `test_month_arg_case_insensitive` | `context.args == ["Month"]` → 30-day summary (not the usage hint). |
| `test_unrecognized_arg_replies_usage_hint` (plan R8) | `context.args == ["week"]` → `reply_text` called once with the `_USAGE` string; **no** stats query runs (assert via a spy on `get_adherence_stats` / no session use, or that the reply is exactly `_USAGE`). |
| `test_no_data_replies_no_data_yet` | brand-new chat with no logs → `reply_text` text contains `"No data yet"` (get_or_create_user path, plan R3). |
| `test_stats_reads_only_calling_chat` (plan R2, handler level) | seed logs for chat 99; call handler with chat 42 (no logs) → reply is "no data yet" (chat 42 never sees 99's data). |

> **D1 = B delta:** no handler-level change — the `is_active` scope is entirely inside
> `get_adherence_stats` (5a), covered by the 5d repository test above.

## Verification

```bash
pytest tests/test_stats_repository.py -v    # new
pytest tests/test_stats_handler.py -v       # new
pytest tests/ -v                            # whole suite green; every prior suite UNCHANGED
```

Objective success criterion: `pytest tests/ -v` green including the two new suites, with all
Phase-0–4 suites passing unchanged (Phase 5 modifies no existing test).

## Rollback

Delete `tests/test_stats_repository.py` + `tests/test_stats_handler.py`.
