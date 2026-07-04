"""Prescription photo handler tests.

Mocks the Telegram `Update`/`context` and the vision extraction service
entirely -- no test may hit a real Telegram server or the real Anthropic API.
"""

from datetime import time
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy import select

from bot.db.models import DoseTime, Medication, Prescription
from bot.handlers import prescription as prescription_handler
from bot.handlers.prescription import DEFAULT_MEAL_ANCHORS, resolve_dose_times
from bot.schemas.prescription import ExtractedMedication, ExtractedPrescription
from bot.services.vision_extractor import VisionExtractionError


class _SessionLocalStub:
    """Stand-in for `AsyncSessionLocal` that hands back the test fixture's
    session instead of opening a new one, so writes land in the temp DB."""

    def __init__(self, session):
        self._session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _make_update() -> MagicMock:
    update = MagicMock()
    update.effective_chat.id = 42
    update.message.photo = [MagicMock(file_id="f")]
    update.message.reply_text = AsyncMock()
    return update


def _make_context() -> MagicMock:
    context = MagicMock()
    tg_file = MagicMock()
    tg_file.download_as_bytearray = AsyncMock(return_value=bytearray(b"jpegbytes"))
    context.bot.get_file = AsyncMock(return_value=tg_file)
    return context


async def test_photo_persists_and_replies(monkeypatch, session):
    canned = ExtractedPrescription(
        doctor_note="Take with food",
        medications=[
            ExtractedMedication(name="Amoxicillin", dosage="500mg", frequency_per_day=2),
            ExtractedMedication(name="Ibuprofen", explicit_times=[time(9, 0)]),
        ],
    )
    monkeypatch.setattr(prescription_handler, "extract_prescription", AsyncMock(return_value=canned))
    monkeypatch.setattr(prescription_handler, "AsyncSessionLocal", _SessionLocalStub(session))

    update = _make_update()
    context = _make_context()

    await prescription_handler.handle_prescription_photo(update, context)

    result = await session.execute(select(Prescription))
    prescriptions = result.scalars().all()
    assert len(prescriptions) == 1
    assert prescriptions[0].status == "pending_confirm"

    med_result = await session.execute(
        select(Medication).where(Medication.prescription_id == prescriptions[0].id)
    )
    medications = med_result.scalars().all()
    assert len(medications) == 2

    dose_result = await session.execute(
        select(DoseTime).where(DoseTime.medication_id.in_([m.id for m in medications]))
    )
    dose_times = dose_result.scalars().all()
    # Amoxicillin: frequency_per_day=2 -> 2 resolved dose times. Ibuprofen: 1 explicit time.
    assert len(dose_times) == 3

    update.message.reply_text.assert_called_once()
    summary = update.message.reply_text.call_args[0][0]
    assert "Amoxicillin" in summary
    assert "Ibuprofen" in summary


async def test_vision_failure_replies_gracefully(monkeypatch, session):
    monkeypatch.setattr(
        prescription_handler,
        "extract_prescription",
        AsyncMock(side_effect=VisionExtractionError("boom")),
    )

    update = _make_update()
    context = _make_context()

    await prescription_handler.handle_prescription_photo(update, context)

    result = await session.execute(select(Prescription))
    assert result.scalars().all() == []

    update.message.reply_text.assert_called_once()
    reply = update.message.reply_text.call_args[0][0]
    assert "couldn't read" in reply


async def test_non_prescription_image_replies(monkeypatch, session):
    canned = ExtractedPrescription(is_prescription=False, medications=[])
    monkeypatch.setattr(prescription_handler, "extract_prescription", AsyncMock(return_value=canned))

    update = _make_update()
    context = _make_context()

    await prescription_handler.handle_prescription_photo(update, context)

    result = await session.execute(select(Prescription))
    assert result.scalars().all() == []

    update.message.reply_text.assert_called_once()
    reply = update.message.reply_text.call_args[0][0]
    assert "prescription" in reply.lower()


def test_resolve_dose_times_explicit_times_pass_through():
    med = ExtractedMedication(name="X", explicit_times=[time(6, 30), time(18, 30)])
    assert resolve_dose_times(med) == [time(6, 30), time(18, 30)]


def test_resolve_dose_times_meal_relation_frequency_maps_to_anchors():
    med = ExtractedMedication(name="X", meal_relation="after", frequency_per_day=3)
    result = resolve_dose_times(med)
    assert result == [
        DEFAULT_MEAL_ANCHORS["breakfast"],
        DEFAULT_MEAL_ANCHORS["lunch"],
        DEFAULT_MEAL_ANCHORS["dinner"],
    ]


def test_resolve_dose_times_bedtime():
    med = ExtractedMedication(name="X", meal_relation="bedtime", frequency_per_day=1)
    assert resolve_dose_times(med) == [DEFAULT_MEAL_ANCHORS["bedtime"]]


def test_resolve_dose_times_defaults_to_single_anchor_when_nothing_stated():
    med = ExtractedMedication(name="X")
    result = resolve_dose_times(med)
    assert len(result) == 1
    assert result[0] == DEFAULT_MEAL_ANCHORS["breakfast"]
