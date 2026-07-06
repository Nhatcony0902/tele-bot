# Phase 3e — Wire confirm→schedule / discard→cancel

**Effort:** M · **Blocked by:** 3b · **Blocks:** 3f · **Parallel-safe with:** 3c

**This sub-phase assumes D1 = A (handler orchestrates).** Under D1=B the wiring instead moves into
`repository.confirm_prescription`/`discard_prescription` and this sub-phase's file ownership changes
to include `repository.py` (colliding with 3d) — a reason the plan recommends D1=A. See plan D1.

Wire the now-live scheduler into the Phase-2 confirm handler: after a successful `confirm_prescription`
schedule the reminder jobs; after a successful `discard_prescription` cancel them.

## File owned

- `bot/handlers/confirm.py`

## Docstring update (the decoupling seam moves one phase forward)

The current non-goal line reads:

```
Non-goals (enforced): no import of `bot/services/scheduler_service.py` or
`notifier.py` -- confirm/discard only flip DB status (Phase 3/4 territory).
```

Phase 3 makes the scheduler live, so update it to keep the seam accurate (scheduler is now imported;
notifier still is NOT):

```
Non-goals (enforced): no import of `bot/services/notifier.py` or
`bot/handlers/stats.py` -- confirm schedules reminder jobs (Phase 3) but does NOT
send the reminder message / "Taken" button (Phase 4) or compute stats (Phase 5).
```

## Import

```python
from bot.services.scheduler_service import (
    cancel_prescription_reminders,
    schedule_prescription_reminders,
)
```

## Changes to `handle_confirm_callback`

Inside the existing `async with AsyncSessionLocal() as session:` block, after each state change (the
scheduler calls share the same open `session`, so scheduling reads the just-committed rows):

```python
        if action == _ACTION_CONFIRM:
            await confirm_prescription(session, prescription_id)
            await schedule_prescription_reminders(session, prescription_id)   # NEW (Phase 3)
            marker = "✅ Confirmed"
        elif action == _ACTION_DISCARD:
            await discard_prescription(session, prescription_id)
            await cancel_prescription_reminders(session, prescription_id)     # NEW (Phase 3)
            marker = "🗑️ Discarded"
        else:
            await query.answer(_ERROR)
            return
```

### Notes

- **Ordering:** schedule/cancel runs **after** the status commit, so `schedule_prescription_reminders`
  reads a `confirmed` prescription and `cancel_prescription_reminders` reads a `discarded` one. Both
  helpers open their reads on the **same** `session` (passed in), then `commit` the
  `apscheduler_job_id` writes.
- **Existing boundary guard still applies:** the whole body is already wrapped in the handler's
  last-resort `try/except Exception` (Phase 2). A scheduler hiccup is therefore logged and surfaced
  as the neutral `_ERROR` answer rather than crashing the handler — but note the partial-state
  caveat (plan R6): the status commit precedes scheduling, so a scheduling failure leaves a
  `confirmed` prescription with no jobs. `replace_existing=True` makes a repeat Confirm tap a safe
  retry. This trade-off is accepted for Phase 3 and logged (errors-over-silent-fallbacks).
- **Idempotency:** the pre-existing `status != "pending_confirm"` guard means a double-tap Confirm
  returns "already confirmed" **before** reaching the schedule call — so scheduling runs at most once
  per confirm. (A deliberate reschedule would still be safe via `replace_existing=True`.)
- **Edit action (D1 of Phase 2)** is unchanged — it returns before the DB block, so it neither
  schedules nor cancels.
- **No notifier / stats import** — the enforced seam (plan Scope). Only `scheduler_service` is added.

## Verification

```bash
python -c "import bot.handlers.confirm"    # imports cleanly (no circular import via scheduler_service)
pytest tests/test_confirm_handler.py -v    # updated Phase-2 suite (see 3f) green
pytest tests/ -v
```

## Rollback

Remove the two scheduler call sites and the `scheduler_service` import; restore the original non-goal
docstring line. Confirm/discard revert to pure status flips (Phase-2 behavior).
