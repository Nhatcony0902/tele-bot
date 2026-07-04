# Phase 2a — Repository Additions

**Effort:** S · **Blocked by:** nothing · **Blocks:** 2b · **Parallel-safe with:** —

Follows the file's stated YAGNI pattern. Add exactly the 3 functions the Phase-2b callback
handler needs. The 6 existing functions (`get_or_create_user`, `create_medication`,
`add_dose_time`, `delete_medication`, `MedicationSpec`, `create_prescription_with_medications`)
are **left untouched** — existing tests depend on them.

## File owned

- `bot/db/repository.py` (additions only)

## Additions

```python
from sqlalchemy import select, update          # `update` is new
from sqlalchemy.orm import selectinload         # new import

async def get_prescription_with_medications(
    session: AsyncSession, prescription_id: int
) -> Prescription | None:
    """Load a Prescription by id with its `user` and `medications` eager-loaded.

    Eager-loads `user` so the callback handler can enforce ownership (D2) and
    `medications` so a discard can flip is_active without a lazy-load on the async
    session. Returns None if no such prescription exists (handler → neutral answer)."""
    result = await session.execute(
        select(Prescription)
        .where(Prescription.id == prescription_id)
        .options(selectinload(Prescription.user), selectinload(Prescription.medications))
    )
    return result.scalar_one_or_none()


async def confirm_prescription(session: AsyncSession, prescription_id: int) -> Prescription | None:
    """Flip status pending_confirm -> confirmed and commit. Returns the refreshed
    Prescription, or None if not found. Does NOT schedule anything (Phase 3/4)."""
    prescription = await session.get(Prescription, prescription_id)
    if prescription is None:
        return None
    prescription.status = "confirmed"
    await session.commit()
    await session.refresh(prescription)
    return prescription


async def discard_prescription(session: AsyncSession, prescription_id: int) -> Prescription | None:
    """Soft-delete: status -> discarded AND is_active=False on every child Medication,
    in one commit. Returns the refreshed Prescription, or None if not found.

    The Prescription.medications relationship has no cascade for is_active, so the
    child update is an explicit bulk UPDATE. Nothing is physically deleted (auditable)."""
    prescription = await session.get(Prescription, prescription_id)
    if prescription is None:
        return None
    prescription.status = "discarded"
    await session.execute(
        update(Medication)
        .where(Medication.prescription_id == prescription_id)
        .values(is_active=False)
    )
    await session.commit()
    await session.refresh(prescription)
    return prescription
```

### Implementation notes

- **Idempotency lives in the handler, not here.** These functions unconditionally set the target
  status; the 2b handler is responsible for the `status != "pending_confirm"` guard so it can
  produce a friendly "already handled" message. (Keeping the guard at the handler gives better UX
  than a silent no-op here; the SQLite single-process runtime makes a handler-level check
  sufficient for Phase 2 — see plan Risks.)
- **No scheduler/notifier import.** `discard`/`confirm` only touch `Prescription`/`Medication`
  rows. Do not import `bot/services/scheduler_service.py` or `notifier.py`.
- `discard` uses a **bulk `update(Medication)...values(is_active=False)`** rather than iterating the
  ORM collection — fewer round-trips and no reliance on the (cascade-less) relationship. After the
  bulk update the in-session `medications` may be stale; that is fine (handler does not re-read them
  post-discard), but if a caller needs fresh children add `session.expire(prescription, ["medications"])`.
- Return `None` (not raise) on missing id — the handler maps None → neutral "not available" answer.

## Verification

Covered by `tests/test_confirm_handler.py` (Phase 2e) direct repo-function tests: seed a
Prescription with 2 medications, assert `confirm` → status `confirmed`; `discard` → status
`discarded` **and** both medications `is_active is False`; both return `None` for an unknown id;
`get_prescription_with_medications` returns the row with `.user` and `.medications` populated.

```bash
pytest tests/test_confirm_handler.py -v
```

## Rollback

Delete the 3 added functions + the new `update`/`selectinload` imports; existing functions and
tests unaffected (nothing imports the new symbols until 2b).
