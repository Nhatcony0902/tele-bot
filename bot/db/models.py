"""SQLAlchemy 2.0 async declarative models for the medication reminder bot.

Six tables: users, meal_anchor_times, prescriptions, medications, dose_times, dose_logs.
This module is the single source of truth the Alembic migrations are generated from.

Notes:
- `status` / `meal_relation` / `meal_type` are kept as plain `String` (not native SQLite
  enums) with allowed values documented per-field in comments; validation happens at the
  application layer. Simplest correct choice for SQLite.
- All `Time`/`Date` columns store timezone-naive local wall-clock values. Timezone
  resolution (against `User.timezone`, default Asia/Ho_Chi_Minh) happens at scheduling
  time in a later phase — no UTC is baked into these columns.
- `DoseTime.medication_id` uses `ForeignKey(..., ondelete="CASCADE")` and the
  `Medication.dose_times` relationship uses `passive_deletes=True` so deleting a
  Medication cascades to its DoseTimes at the DATABASE level (exercised by
  `PRAGMA foreign_keys=ON` in `db/session.py`), not just via the ORM.
"""

from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    timezone: Mapped[str] = mapped_column(String, default="Asia/Ho_Chi_Minh", server_default="Asia/Ho_Chi_Minh")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    meal_anchors: Mapped[list["MealAnchorTime"]] = relationship(back_populates="user")
    prescriptions: Mapped[list["Prescription"]] = relationship(back_populates="user")
    medications: Mapped[list["Medication"]] = relationship(back_populates="user")


class MealAnchorTime(Base):
    __tablename__ = "meal_anchor_times"
    __table_args__ = (UniqueConstraint("user_id", "meal_type", name="uq_meal_anchor_user_meal_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    meal_type: Mapped[str] = mapped_column(String, nullable=False)  # breakfast/lunch/dinner/bedtime
    time_of_day: Mapped[time] = mapped_column(Time, nullable=False)

    user: Mapped["User"] = relationship(back_populates="meal_anchors")


class Prescription(Base):
    __tablename__ = "prescriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    prescribed_date: Mapped[date | None] = mapped_column(Date)
    doctor_note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String, default="pending_confirm", server_default="pending_confirm"
    )  # pending_confirm/confirmed/discarded
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="prescriptions")
    medications: Mapped[list["Medication"]] = relationship(back_populates="prescription")


class Medication(Base):
    __tablename__ = "medications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    prescription_id: Mapped[int | None] = mapped_column(ForeignKey("prescriptions.id"), nullable=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    dosage: Mapped[str | None] = mapped_column(String)
    meal_relation: Mapped[str | None] = mapped_column(String)  # before/after/empty_stomach/bedtime/none
    duration_days: Mapped[int | None] = mapped_column(Integer)
    start_date: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="medications")
    prescription: Mapped["Prescription | None"] = relationship(back_populates="medications")
    dose_times: Mapped[list["DoseTime"]] = relationship(
        back_populates="medication",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DoseTime(Base):
    __tablename__ = "dose_times"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    medication_id: Mapped[int] = mapped_column(
        ForeignKey("medications.id", ondelete="CASCADE"), nullable=False
    )
    time_of_day: Mapped[time] = mapped_column(Time, nullable=False)
    apscheduler_job_id: Mapped[str | None] = mapped_column(String, nullable=True)

    medication: Mapped["Medication"] = relationship(back_populates="dose_times")
    dose_logs: Mapped[list["DoseLog"]] = relationship(back_populates="dose_time")


class DoseLog(Base):
    __tablename__ = "dose_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dose_time_id: Mapped[int] = mapped_column(ForeignKey("dose_times.id"), nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String, default="pending", server_default="pending")  # pending/taken/missed/skipped

    dose_time: Mapped["DoseTime"] = relationship(back_populates="dose_logs")
