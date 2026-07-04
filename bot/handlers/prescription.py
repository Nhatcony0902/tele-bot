"""Photo message handler: entry point for prescription vision extraction.

Flow: photo -> download bytes -> vision extraction -> persist
(status `pending_confirm`) -> plain-text summary reply. The interactive
Confirm/Edit/Discard inline-button UI is Phase 2 -- it will attach buttons to
this same reply and act on the persisted `Prescription.id`.
"""

import logging
from datetime import time

from telegram import Update
from telegram.ext import ContextTypes

from bot.db.repository import MedicationSpec, create_prescription_with_medications, get_or_create_user
from bot.db.session import AsyncSessionLocal
from bot.db.models import Prescription
from bot.handlers.confirm import build_confirm_keyboard
from bot.schemas.prescription import ExtractedMedication
from bot.services.vision_extractor import VisionExtractionError, extract_prescription

logger = logging.getLogger(__name__)

# Secondary design call (see plan.md) -- concrete clock times for meal-relative
# dosing until per-user MealAnchorTime overrides + real scheduling land in a
# later phase. Matches DEFAULT_TIMEZONE (Asia/Ho_Chi_Minh).
DEFAULT_MEAL_ANCHORS: dict[str, time] = {
    "breakfast": time(7, 0),
    "lunch": time(12, 0),
    "dinner": time(19, 0),
    "bedtime": time(22, 0),
}

# Table-driven meal-relation -> ordered anchor slots, keyed off frequency_per_day.
# before/after a meal maps onto breakfast/lunch/dinner (in that order) for as many
# doses as stated; empty_stomach/none also anchor off the same daytime slots.
_MEAL_SLOT_ORDER = ("breakfast", "lunch", "dinner")

_COULD_NOT_READ_MESSAGE = (
    "Sorry, I couldn't read that prescription. Please resend a clearer photo, "
    "or type your medications manually."
)
_NOT_A_PRESCRIPTION_MESSAGE = (
    "That doesn't look like a prescription to me. Please send a clear photo of "
    "your prescription, or type your medications manually."
)
_UNEXPECTED_ERROR_MESSAGE = (
    "Something went wrong while processing that photo. Please try again in a "
    "moment, or type your medications manually."
)


def resolve_dose_times(med: ExtractedMedication) -> list[time]:
    """Concrete DoseTime clock times for a medication.

    - explicit_times present -> use them verbatim.
    - else map meal_relation + frequency_per_day to DEFAULT_MEAL_ANCHORS slots
      (before/after -> breakfast/lunch/dinner by frequency; bedtime -> bedtime;
       empty_stomach/none -> breakfast-anchored by frequency).
    Always returns >=1 time so the non-null DoseTime constraint holds; falls
    back to a single breakfast anchor when nothing is stated.
    """
    if med.explicit_times:
        return list(med.explicit_times)

    count = med.frequency_per_day or 1

    if med.meal_relation == "bedtime":
        return [DEFAULT_MEAL_ANCHORS["bedtime"]] * count

    # before/after/empty_stomach/none (or unset) all anchor off the same
    # daytime meal slots, taken in order for as many doses as stated.
    slots = [DEFAULT_MEAL_ANCHORS[name] for name in _MEAL_SLOT_ORDER[:count]]
    if not slots:
        slots = [DEFAULT_MEAL_ANCHORS["breakfast"]]
    # If frequency exceeds the number of distinct meal slots, repeat the cycle.
    while len(slots) < count:
        slots.append(DEFAULT_MEAL_ANCHORS[_MEAL_SLOT_ORDER[len(slots) % len(_MEAL_SLOT_ORDER)]])

    return slots


def format_summary(prescription: Prescription) -> str:
    """Plain-text summary of a persisted Prescription for the user to review.

    Standalone so Phase 2 can import it unchanged and attach Confirm/Edit/Discard
    inline buttons to the same reply.
    """
    lines: list[str] = ["Here's what I read from your prescription:"]

    if prescription.prescribed_date is not None:
        lines.append(f"Date: {prescription.prescribed_date.isoformat()}")
    if prescription.doctor_note:
        lines.append(f"Doctor's note: {prescription.doctor_note}")

    lines.append("")
    for medication in prescription.medications:
        parts = [f"- {medication.name}"]
        if medication.dosage:
            parts.append(medication.dosage)
        if medication.meal_relation and medication.meal_relation != "none":
            parts.append(f"({medication.meal_relation.replace('_', ' ')})")
        times = ", ".join(dose_time.time_of_day.strftime("%H:%M") for dose_time in medication.dose_times)
        if times:
            parts.append(f"at {times}")
        if medication.duration_days:
            parts.append(f"for {medication.duration_days} day(s)")
        lines.append(" ".join(parts))

    lines.append("")
    lines.append("Tap a button below to confirm, edit, or discard.")
    return "\n".join(lines)


async def handle_prescription_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Photo message -> extract -> persist (pending_confirm) -> plain-text summary.

    Phase 2 will attach Confirm/Edit/Discard inline buttons to this same reply.
    Every failure mode degrades to a friendly reply -- no exception is allowed
    to escape this handler.
    """
    chat_id = None
    try:
        chat_id = update.effective_chat.id
        photo = update.message.photo[-1]
        tg_file = await context.bot.get_file(photo.file_id)
        image_bytes = bytes(await tg_file.download_as_bytearray())

        try:
            extracted = await extract_prescription(image_bytes, "image/jpeg")
        except VisionExtractionError as exc:
            logger.warning("Vision extraction failed for chat %s: %s", chat_id, exc)
            await update.message.reply_text(_COULD_NOT_READ_MESSAGE)
            return

        if not extracted.is_prescription or not extracted.medications:
            await update.message.reply_text(_NOT_A_PRESCRIPTION_MESSAGE)
            return

        specs = [
            MedicationSpec(
                name=med.name,
                dosage=med.dosage,
                meal_relation=med.meal_relation,
                duration_days=med.duration_days,
                start_date=med.start_date,
                notes=med.notes,
                dose_times=resolve_dose_times(med),
            )
            for med in extracted.medications
        ]

        async with AsyncSessionLocal() as session:
            user = await get_or_create_user(session, chat_id)
            prescription = await create_prescription_with_medications(
                session,
                user.id,
                extracted.prescribed_date,
                extracted.doctor_note,
                specs,
            )

        await update.message.reply_text(
            format_summary(prescription),
            reply_markup=build_confirm_keyboard(prescription.id),
        )
    except Exception:  # noqa: BLE001 -- last-resort guard, task req #6
        logger.exception("Unexpected error handling prescription photo for chat %s", chat_id)
        try:
            if update.message is not None:
                await update.message.reply_text(_UNEXPECTED_ERROR_MESSAGE)
        except Exception:  # noqa: BLE001 -- the fallback reply itself must never escape
            logger.exception("Failed to send fallback error reply for chat %s", chat_id)
