# Phase 1b — Extraction Schema (the shared contract)

**Effort:** M · **Blocked by:** none (do first) · **Blocks:** 1c, 1d, 1e

This is the **contract-first** artifact: 1c produces it, 1e consumes it, 1d persists from a
mapping of it. Fix the field names/types here before the other phases code against them.

## File owned

- `bot/schemas/prescription.py` (replace the stub docstring with real Pydantic models)

## Design

Pydantic v2 (already available via `pydantic-settings`). Field names mirror `db/models.py`
so mapping in 1e is 1:1. Every field the model can't read is optional (graceful partial
extraction) EXCEPT `Medication.name`, which is required per medication.

```python
"""Pydantic schema validating vision-extraction output (Phase 1).

Mirrors bot/db/models.py field names so the handler maps 1:1 to ORM rows.
Only `name` is required per medication; everything else is optional so partial
reads degrade gracefully instead of failing validation.
"""
from datetime import date, time
from typing import Literal
from pydantic import BaseModel, Field

MealRelation = Literal["before", "after", "empty_stomach", "bedtime", "none"]

class ExtractedMedication(BaseModel):
    name: str
    dosage: str | None = None
    meal_relation: MealRelation | None = None
    frequency_per_day: int | None = Field(default=None, ge=1, le=12)
    explicit_times: list[time] | None = None   # HH:MM only if the script states them
    duration_days: int | None = Field(default=None, ge=1)
    start_date: date | None = None
    notes: str | None = None

class ExtractedPrescription(BaseModel):
    is_prescription: bool = True               # model signals a non-prescription image
    prescribed_date: date | None = None
    doctor_note: str | None = None
    medications: list[ExtractedMedication] = Field(default_factory=list)
```

### Notes
- `meal_relation` `Literal` matches the allowed values documented in `models.py`
  (`before/after/empty_stomach/bedtime/none`).
- `is_prescription=False` OR `medications == []` is the handler's "not a prescription"
  signal (Phase 1e error path).
- The same class shape is reused verbatim as the Anthropic tool `input_schema` in 1c
  (via `ExtractedPrescription.model_json_schema()`), keeping one source of truth.

## Verification

```bash
python -c "from bot.schemas.prescription import ExtractedPrescription; \
print(ExtractedPrescription.model_validate({'medications':[{'name':'Amoxicillin','frequency_per_day':2}]}))"
```

Pass: validates; a bad `meal_relation` or `frequency_per_day=0` raises `ValidationError`.

## Rollback

Revert to the stub docstring; nothing imports it until 1c/1e.
