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
    """One medication line item read off the prescription photo."""

    name: str
    dosage: str | None = None
    meal_relation: MealRelation | None = None
    frequency_per_day: int | None = Field(default=None, ge=1, le=12)
    explicit_times: list[time] | None = None  # HH:MM only if the script states them
    duration_days: int | None = Field(default=None, ge=1)
    start_date: date | None = None
    notes: str | None = None


class ExtractedPrescription(BaseModel):
    """Top-level vision-extraction result for one prescription photo."""

    is_prescription: bool = True  # model signals a non-prescription image
    prescribed_date: date | None = None
    doctor_note: str | None = None
    medications: list[ExtractedMedication] = Field(default_factory=list)
