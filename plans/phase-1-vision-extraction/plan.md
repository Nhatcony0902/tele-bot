# Plan: Phase 1 — Vision Extraction

## Status: COMPLETE

**Implemented 2026-07-04.** All 6 sub-phases (1a–1f) done.

- **Tests:** 15/15 passing.
- **Code review:** `t1k-code-reviewer` — score 8/10; one important finding (unguarded
  exception escape paths in `bot/handlers/prescription.py`) applied.
- **Verification:** independently verified by `t1k-tester`.

---

> Telegram Medication Reminder Bot. A user sends a photo of a prescription; the bot
> downloads it, sends it to Claude vision, validates the structured result against a
> Pydantic schema, persists a `Prescription` (status `pending_confirm`) plus its
> `Medication` and `DoseTime` rows in one transaction, and replies with a **plain-text**
> summary of what was extracted.
>
> The interactive **Confirm / Edit / Discard** inline-button UI is **Phase 2** and is
> explicitly OUT OF SCOPE here — but this phase shapes its output so Phase 2 can attach
> buttons to the same reply and act on the persisted `Prescription.id` (see "Phase 2 seam").
>
> Created: 2026-07-04 (`260704-1322`). Mode: `--auto` (auto-detected research, standard
> rigor, no red-team — warranted only if a security/perf surface appears; none here).

---

## Design decisions — CONFIRMED

Confirmed with the user via `AskUserQuestion` on 2026-07-04. All four went with the
recommended option.

| # | Decision | Confirmed choice | Rationale | Blast radius if changed |
|---|----------|-------------------|-----------|-------------------------|
| D1 | Claude vision model | `claude-sonnet-4-5`, exposed as a configurable `VISION_MODEL` setting | Strong vision + reasoning at moderate cost/latency; Opus reserved for messy/handwritten scripts, Haiku too weak on handwriting for a medical use-case. Making it config means the choice is reversible without code change. **Verify the exact current model ID against Anthropic's model list at implement time** (knowledge cutoff Jan 2026). | Phase 1a (one config default string) |
| D2 | Structured-output strategy | Anthropic **tool-use** with a forced `tool_choice` whose `input_schema` mirrors the Pydantic model | Most reliable structured output; avoids parsing free-text JSON / stripping markdown fences; the model returns a typed `tool_use` block we validate directly. | Phase 1c (service internals) |
| D3 | Multiple prescriptions per photo | **One `Prescription`, many `Medication` rows** | Covers the common case (one script, several drugs); if two physical scripts appear they merge into one Prescription. Multi-Prescription adds schema + persistence + summary complexity not justified for Phase 1 (YAGNI). Phase 2 edit flow can split later if needed. | Phase 1b (schema) + 1d (persistence) + 1e (summary) |
| D4 | Vision API failure behavior | **Retry transient errors (timeout / 5xx / 429) up to 2× with short backoff, then fail gracefully**; non-transient errors fail immediately with a "couldn't read it, resend or type manually" reply | Transient network blips shouldn't surface to the user; genuine failures must degrade gracefully, never crash the handler (task req #6). Retry count is a named constant. | Phase 1c (service) + 1e (handler catch) |

**Secondary design call (not in the four above, flagged for transparency):** `DoseTime.time_of_day`
is `nullable=False`, but a photo yields *frequency + meal relation*, not always concrete clock
times. Phase 1 resolves concrete times via a named `DEFAULT_MEAL_ANCHORS` constant
(breakfast 07:00 / lunch 12:00 / dinner 19:00 / bedtime 22:00, matching `Asia/Ho_Chi_Minh`),
overridden by explicit clock times when the script states them. Per-user `MealAnchorTime`
override and true scheduling arrive in a later phase; this keeps the non-null constraint
satisfied without inventing a schema change. Documented in Phase 1e.

---

## Phases

| Phase | Name | Files owned | Effort |
|-------|------|-------------|--------|
| 1a | Dependencies + config | `requirements.txt`, `bot/config.py`, `.env.example` | S |
| 1b | Extraction schema | `bot/schemas/prescription.py` | M |
| 1c | Vision service | `bot/services/vision_extractor.py` | M |
| 1d | Repository persistence | `bot/db/repository.py` (additions only) | S |
| 1e | Photo handler + registration + dose resolver | `bot/handlers/prescription.py`, `bot/main.py` | M |
| 1f | Tests | `tests/test_vision_extractor.py`, `tests/test_prescription_handler.py`, `tests/test_repository.py` (additions) | M |

Per-phase detail files: `phase-1a-deps-config.md` … `phase-1f-tests.md` in this directory.

## Feasibility

- **Reuse check:**
  - Config: EXTEND existing `pydantic-settings` `Settings` (`bot/config.py`) — add `VISION_MODEL`. No new config system.
  - Session: REUSE `AsyncSessionLocal` (`bot/db/session.py`) exactly as `handlers/start.py` does (`async with AsyncSessionLocal() as session:`). No new session plumbing.
  - Repository: EXTEND `bot/db/repository.py` following its stated "add only what this phase's handler needs" YAGNI pattern — add `create_prescription_with_medications` (atomic Prescription+Medication+DoseTime). Existing `create_medication` / `add_dose_time` stay untouched (used by existing tests).
  - Schema / service / handler: NEW logic inside the existing STUB files (docstrings already present, style established).
  - Tests: REUSE `conftest.py` `session`/`engine` fixtures + `asyncio_mode = auto`; establish the new pattern for mocking the Anthropic client and a Telegram photo `Update`.
- **Complexity:** moderate — one external API integration (Anthropic vision) + one new Telegram message handler + one atomic multi-table write. No migration, no new infra.
- **No Alembic migration required:** `db/models.py` + migration `6a38fcd083a7` already create all six tables and every column this phase writes (`Prescription`, `Medication`, `DoseTime`). Phase 1 is purely additive at the code layer.

## Dependencies

- **Blocked by:** nothing — Phase 0 scaffold (config, db, session, models, migration, `/start`) is complete.
- **Blocks:** Phase 2 (Confirm/Edit/Discard) consumes the persisted `Prescription` (status `pending_confirm`) + the `format_summary()` output this phase produces.
- **Internal ordering (critical path):** 1a → 1b → 1c → 1e ; 1d parallel-safe after 1b ; 1f after 1c+1d+1e.
  - 1b (schema) is the contract shared by 1c (service output) and 1e (handler input) — fix it first (contract-first).
  - 1a (deps) must land before 1c can import `anthropic`.
- **File ownership is disjoint** — no two phases edit the same file except `tests/test_repository.py` (1d designs the function, 1f adds the test; sequence 1d→1f).

## Phase 2 seam (shape the output so buttons attach later)

- Persist with `Prescription.status = "pending_confirm"` (model default already does this) — Phase 2 flips it to `confirmed` / `discarded`.
- Phase 1 sends exactly ONE reply built by a reusable `format_summary(prescription) -> str` helper. Phase 2 re-sends/edits that same message with an `InlineKeyboardMarkup` whose `callback_data` carries `prescription_id`. Keep `format_summary` a standalone function so Phase 2 imports it unchanged.
- Phase 1 MUST NOT schedule reminders or activate notifications (that is Phase 3/4) — `Medication.is_active` defaults `True` but no scheduler runs yet; the human confirm gate (Phase 2) is the safety interlock before anything fires.

## Risk Assessment

| Risk | Likelihood (1-5) | Impact (1-5) | Score | Mitigation |
|------|-----------------|--------------|-------|------------|
| Vision mis-extracts dosage/drug (medical-safety error) | 3 | 5 | **15 — HIGH** | Human confirm gate is architectural: status `pending_confirm`; Phase 1 shows every extracted value in the summary for user review and **never schedules/notifies**. Scheduling only after Phase 2 confirm. **Mitigation is mandatory before this feature is user-facing.** |
| API failure / latency crashes the handler | 3 | 4 | 12 | Retry transient 2× + backoff (D4); wrap the whole call in try/except; graceful "resend or type manually" reply; never let an exception bubble out of the handler. |
| `DoseTime.time_of_day` non-null with no stated clock time | 4 | 3 | 12 | `DEFAULT_MEAL_ANCHORS` named constant + explicit-time override in `resolve_dose_times`; unit-tested; flagged for per-user `MealAnchorTime` override in a later phase. |
| Anthropic model ID / SDK version drift | 3 | 3 | 9 | `VISION_MODEL` is config, not hardcoded; verify exact ID + SDK major at implement time; pin `anthropic>=…` conservatively. |
| Tool-use returns schema-invalid data → Pydantic `ValidationError` | 3 | 3 | 9 | Forced tool-use schema (D2) + `model_validate`; catch `ValidationError` → same graceful failure path as D4. |
| Non-prescription / unreadable image | 3 | 2 | 6 | `is_prescription: bool` top-level flag in the tool schema + empty-medications guard → reply asking for a clearer prescription photo. |
| Cost blow-up (expensive model on every photo) | 2 | 3 | 6 | Default `claude-sonnet-4-5`, not Opus; configurable per D1. |
| Large photo memory / download | 2 | 2 | 4 | Use Telegram's largest pre-downscaled variant (`photo[-1]`); base64 in memory is fine for phone photos. |
| Two photos from same user concurrently | 2 | 2 | 4 | Each handler opens its own `AsyncSessionLocal`; writes are independent Prescriptions. Acceptable for Phase 1. |

**Any score ≥ 15 mandates mitigation before that phase ships.** The vision mis-extraction risk (15) is mitigated by the Phase-2 confirm gate and the Phase-1 "no scheduling/notification" rule — both are load-bearing and must not be shortcut.

## Backwards compatibility

- **Additive only.** New handler + new repo function + new service/schema bodies. No schema/migration change (all columns already exist). No change to `/start` behavior.
- **Integration switch:** the single `MessageHandler(filters.PHOTO, …)` line in `bot/main.py` turns the feature on; removing it fully disables Phase 1 with zero residual effect.

## Rollback plan

| Phase | Rollback |
|-------|----------|
| 1a | Revert `requirements.txt` / `config.py` / `.env.example` lines; no runtime coupling until 1c imports `anthropic`. |
| 1b–1d | Revert file to its stub/prior state; nothing imports the new symbols until 1e. |
| 1e | Remove the `MessageHandler` line in `main.py` (feature off) and/or revert `prescription.py` to stub. DB rows already written are harmless (`pending_confirm`, never scheduled). |
| 1f | Tests are additive; delete the new files / revert the `test_repository.py` additions. |

## Timeline

| Phase | Effort | Notes |
|-------|--------|-------|
| 1a Dependencies + config | S | No blocker; must precede 1c import. |
| 1b Extraction schema | M | Contract-first; blocks 1c + 1e. |
| 1c Vision service | M | Blocked by 1a + 1b. External-API integration. |
| 1d Repository persistence | S | Blocked by 1b; parallel-safe with 1c. |
| 1e Handler + registration + resolver | M | Blocked by 1b, 1c, 1d. |
| 1f Tests | M | Blocked by 1c + 1d + 1e. Establishes mock patterns. |
| **Total** | **~M–L** | **Critical path: 1a → 1b → 1c → 1e → 1f.** 1d runs parallel to 1c. |

---

## Behavioral checklist (verified for this plan)

- [x] Data flow traced: photo → `context.bot.get_file` → bytes → `extract_prescription` → `ExtractedPrescription` → `resolve_dose_times` → `MedicationSpec[]` → `create_prescription_with_medications` (single commit) → `format_summary` → reply.
- [x] Dependency graph explicit; critical path + parallel-safe phase (1d) labeled.
- [x] Risk assessment scored; the one ≥15 has mandated mitigation.
- [x] Backwards compat: additive, no migration; integration switch documented.
- [x] Test matrix: every phase has a pass/fail `pytest` command (see phase files + 1f).
- [x] Rollback per phase documented.
- [x] File ownership disjoint (only `test_repository.py` shared, sequenced 1d→1f).
- [x] Success criteria objective: `pytest tests/ -v` green, incl. new service/handler/repo tests.

## Cook handoff

`/t1k:cook C:\Users\Admin\Desktop\tele\plans\phase-1-vision-extraction\plan.md`

> D1–D4 confirmed with the user 2026-07-04 (see "Design decisions — CONFIRMED" above). Ready to cook.
