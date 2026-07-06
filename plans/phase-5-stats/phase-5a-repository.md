# Phase 5a — Repository aggregation query + result dataclasses

**Effort:** S · **Blocked by:** none (additive) · **Blocks:** 5b (handler), 5d (repo tests) · **Parallel-safe with:** — · **Gated by:** D1

Follows the file's stated YAGNI charter (thin async functions, no repository class) and its existing
`MedicationSpec` precedent (a plain dataclass living in `repository.py` to keep the ORM/pydantic
shapes out of the handler). Add **two dataclasses** + **one read function**. All existing functions are
**left untouched** — every prior test depends on them.

## File owned

- `bot/db/repository.py` (additions only)

## Additions

```python
# `func` must be added to the existing `from sqlalchemy import ...` line
# (currently `from sqlalchemy import select, update`). `dataclass` is already
# imported (`from dataclasses import dataclass, field`); `datetime` is already
# imported; `AsyncSession` + `DoseLog`/`DoseTime`/`Medication` are already imported.

@dataclass
class MedicationAdherence:
    """One medication's resolved-dose tally over the stats window. Percentages are
    computed at the format site (handlers/stats.py) -- no derived field is stored."""

    name: str
    taken: int
    missed: int


@dataclass
class AdherenceStats:
    """Adherence result for one user over one window. `per_medication` holds ONLY
    medications with >=1 resolved (taken/missed) log in the window, ordered by name;
    an empty list means 'no data yet'. Overall totals are summed at the format site
    from per_medication (SSOT -- not stored here, no derived field)."""

    per_medication: list[MedicationAdherence]


async def get_adherence_stats(
    session: AsyncSession,
    user_id: int,
    window_start: datetime,
    window_end: datetime,
) -> AdherenceStats:
    """Aggregate taken/missed DoseLog counts for `user_id` over DoseLog.scheduled_at
    in the half-open interval [window_start, window_end).

    Counts ONLY status in ('taken','missed') -- pending/skipped are excluded from
    both numerator and denominator (task-fixed adherence formula). Groups by
    Medication.id so a medication appears iff it has >=1 resolved log in the window
    (meds with only pending/skipped logs are naturally absent -- avoids a confusing
    0/0). Scoped to Medication.user_id == user_id so one user never sees another's
    adherence (plan R2). Returns per_medication ordered by medication name."""
    result = await session.execute(
        select(Medication.id, Medication.name, DoseLog.status, func.count())
        .join(DoseTime, DoseTime.medication_id == Medication.id)
        .join(DoseLog, DoseLog.dose_time_id == DoseTime.id)
        .where(
            Medication.user_id == user_id,
            DoseLog.scheduled_at >= window_start,
            DoseLog.scheduled_at < window_end,
            DoseLog.status.in_(("taken", "missed")),
        )
        .group_by(Medication.id, DoseLog.status)
        .order_by(Medication.name)
    )

    tallies: dict[int, MedicationAdherence] = {}
    for med_id, name, status, count in result.all():
        entry = tallies.setdefault(med_id, MedicationAdherence(name=name, taken=0, missed=0))
        if status == "taken":
            entry.taken = count
        else:  # "missed" -- the only other status the WHERE clause admits
            entry.missed = count

    return AdherenceStats(per_medication=list(tallies.values()))
```

### Implementation notes

- **No scheduler / notifier / handler import here** — pure DB read; the repository stays a
  side-effect-free CRUD layer (its charter). Window *policy* (turning a `days` count into concrete
  datetimes) lives in the handler (5b); this function takes explicit `window_start`/`window_end`
  datetimes.
- **Half-open interval** `[window_start, window_end)` — the handler passes `window_end = midnight
  after today`, so `scheduled_at < window_end` cleanly includes all of today with no upper-edge
  off-by-one (plan R1).
- **`GROUP BY Medication.id`, not `Medication.name`** — two meds sharing a name must not merge
  (plan R7); `name` is selected for display and is functionally dependent on the grouped id.
- **`dict.setdefault` insertion order** follows `ORDER BY Medication.name`, so `per_medication` comes
  out alphabetical by name. `taken` and `missed` default to 0 for a med that has only one of the two
  statuses in the window.
- **No `is_active` predicate (D1 = A).** Adherence is a historical record; a discarded med's past
  resolved logs still count.
  - **D1 = B delta:** add `Medication.is_active.is_(True)` to the `.where(...)` (one line). This drops
    a recently-discarded med's history from stats — see 5d for the matching regression test.
- **First `GROUP BY`/`func.count` in the repo** — a deliberate, isolated aggregation. It returns
  exactly the per-med/per-status shape the handler needs in one round trip rather than over-fetching
  full `DoseLog` ORM rows for Python-side counting; the dataset is tiny (personal use) so this is a
  shape-clarity choice, not an optimization.

## Verification

Covered by `tests/test_stats_repository.py` in 5d. Quick smoke:

```bash
python -c "from bot.db import repository as r; print(r.get_adherence_stats, r.AdherenceStats, r.MedicationAdherence)"
pytest tests/ -v   # existing suite must remain green (additive-only change)
```

## Rollback

Delete `get_adherence_stats` + `MedicationAdherence` + `AdherenceStats` and the `func` addition to the
`sqlalchemy` import line. Existing functions + all prior tests unaffected (nothing imports the new
surface until 5b/5d).
