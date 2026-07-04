# Phase 1d — Repository Persistence

**Effort:** S · **Blocked by:** 1b · **Blocks:** 1e · **Parallel-safe with:** 1c

Follows the file's stated YAGNI pattern ("more methods land alongside the handlers that
need them"). Add exactly what the Phase 1e handler needs: one atomic write of a
`Prescription` + its `Medication` rows + each medication's `DoseTime` rows. Existing
functions (`get_or_create_user`, `create_medication`, `add_dose_time`, `delete_medication`)
are left untouched — the existing tests depend on them.

## File owned

- `bot/db/repository.py` (additions only)

## Additions

```python
from dataclasses import dataclass, field
from datetime import date, time

@dataclass
class MedicationSpec:
    """Resolved, DB-ready medication (handler maps ExtractedMedication -> this,
    including concrete dose_times). Keeps repository free of the pydantic schema."""
    name: str
    dosage: str | None = None
    meal_relation: str | None = None
    duration_days: int | None = None
    start_date: date | None = None
    notes: str | None = None
    dose_times: list[time] = field(default_factory=list)

async def create_prescription_with_medications(
    session: AsyncSession,
    user_id: int,
    prescribed_date: date | None,
    doctor_note: str | None,
    medications: list[MedicationSpec],
) -> Prescription:
    """Atomically create a Prescription (status defaults to 'pending_confirm') with its
    Medication rows and each medication's DoseTime rows, in a single commit. Returns the
    refreshed Prescription."""
```

### Implementation notes
- Build the whole ORM graph in memory, then one `session.add(prescription)` +
  `await session.commit()` → all rows share one transaction (atomicity; a mid-way failure
  writes nothing). Do NOT reuse the commit-per-call `create_medication`/`add_dose_time`
  (they'd break atomicity).
- Set `prescription_id` / `medication_id` via ORM relationships
  (`prescription.medications = [...]`, `medication.dose_times = [...]`), letting SQLAlchemy
  populate FKs — no manual id juggling.
- Do NOT set `status` explicitly — the model default `pending_confirm` is the Phase 2 seam.
- `await session.refresh(prescription)` before returning; the handler reads `prescription.id`
  and the medication/dose rows for the summary. Consider eager-loading (`selectinload`) the
  `medications`/`dose_times` if the summary accesses them after commit to avoid lazy-load on
  an async session.

## Verification

Covered by `tests/test_repository.py` additions (Phase 1f): persists a Prescription with 2
medications (one with 2 dose times), asserts row counts + FK linkage + default status, and
that deleting the medication still cascades its DoseTimes (existing FK behavior intact).

```bash
pytest tests/test_repository.py -v
```

## Rollback

Delete the added dataclass + function; existing functions and tests unaffected.
