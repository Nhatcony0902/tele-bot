# Plan: Phase 6 — `/medications` list, edit, delete

## Status: READY — D1/D2/D3 confirmed by the user (2026-07-14)

> Phases 0–5 cover adding a prescription (vision → Confirm/Edit/Discard), scheduling and firing dose
> reminders, and reading adherence stats. There is still no way for a user to see what's currently
> scheduled, correct a dosage/time after confirming, or stop reminders for one medication without
> touching the rest. Phase 6 fills `bot/handlers/medications.py` (currently a stub) with three
> capabilities: **list** active medications (`/medications`), **edit** a medication's dosage text or one
> dose time (`/editmed`), and **delete** (soft-delete/deactivate) a medication via an inline button —
> cancelling its APScheduler reminder jobs in the process.
>
> Created: 2026-07-14. Branch: **`feature/phase-6-medications`** (already created off `master`; per
> project memory each phase gets its own feature branch — never commit straight to master).

---

## Scope boundary (fixed by the user — do NOT re-litigate)

- **In scope (Phase 6):**
  - `repository.py`: `get_active_medications_for_user`, `get_medication_with_owner`,
    `get_medication_for_scheduling`, `deactivate_medication`, `update_medication_dosage`,
    `update_dose_time` (additions only).
  - `scheduler_service.py`: `cancel_medication_reminders` + `schedule_medication_reminders`
    (medication-scoped siblings of the existing prescription-scoped functions), extracting the shared
    per-medication CronTrigger-building loop into a private `_schedule_one_medication` helper reused by
    both the existing `schedule_prescription_reminders` and the new function (pure refactor, no
    behavior change to the existing path).
  - `medications.py` (replace the stub docstring): `/medications` `CommandHandler` (list + inline
    Delete button), `handle_medication_callback` (`med:delete:<id>` `CallbackQueryHandler`), `/editmed`
    `CommandHandler` (`dosage` and `time` sub-commands).
  - `main.py`: register the two new `CommandHandler`s + one new `CallbackQueryHandler`.
  - Tests: `tests/test_medications_repository.py` (new), `tests/test_medications_handler.py` (new),
    additive cases in `tests/test_scheduler_service.py` (medication-scoped cancel/schedule).
- **OUT of scope (do NOT build):** hard delete, adding a brand-new medication outside the
  vision-extraction flow, renaming a medication, adding/removing individual dose times (only *editing
  an existing* dose time's `time_of_day` is supported), a conversation-state/inline edit UI, pagination
  of the medications list, undo/restore of a deactivated medication, any new schema or migration.
- **Confirmed design decisions (D1–D3, user 2026-07-14):**
  - **D1 = Soft delete.** "Delete" sets `Medication.is_active = False` and cancels its scheduler jobs;
    it does **not** call the existing (Phase-0, test-only) hard-delete `delete_medication`. Hard delete
    was rejected: `DoseLog.dose_time_id` has no `ondelete=CASCADE`, so hard-deleting a `Medication` with
    any recorded `DoseLog` history would raise a SQLite `IntegrityError` under `PRAGMA
    foreign_keys=ON`. Soft delete is also consistent with `discard_prescription`'s existing precedent
    and Phase 5's D1 ("adherence is a historical record — don't erase it").
  - **D2 = Command-args edit.** `/editmed <id> dosage <text>` and `/editmed <id> time <dose_time_id>
    <HH:MM>` — mirrors `/stats`'s arg-parsing style. No `ConversationHandler` / `context.user_data`
    state machine (never used elsewhere in this codebase; would be the first).
  - **D3 = Single-tap delete.** No second "Confirm Delete" step — matches the existing `rx:`/`dl:`
    single-tap convention. Reversibility risk is low: it's a soft delete (D1), so nothing is destroyed.

---

## Design decisions

### RESOLVED-BY-CONVENTION (non-blocking, discovered during scouting)

- **`is_active` alone cannot gate the medications list.** `Medication.is_active` defaults to `True` at
  **creation** (`create_prescription_with_medications`), i.e. *before* the user has even tapped
  Confirm/Edit/Discard on Phase 1's photo-extraction reply. A naive `WHERE is_active = true` filter
  would therefore list (and let a user edit/delete) medications from a still-`pending_confirm`
  prescription that was never confirmed and has no scheduled reminder yet. Fix: `get_active_medications_for_user`
  joins `Prescription` and additionally requires `Prescription.status == "confirmed"`. This is a
  correction, not a fresh design fork — the alternative (showing unconfirmed meds) is simply wrong
  given the existing Confirm/Edit/Discard contract, so it is applied directly rather than re-asked.
  The same confirmed-status check is re-applied inside `handle_medication_callback` and `editmed`
  (via the eager-loaded `Medication.prescription` relationship) so a forged/stale `medication_id` can't
  bypass the list-time filter.
- **Ownership check needed for `/editmed` and `med:delete:` (unlike `/stats`).** `/stats` needed no
  ownership check because it carries no caller-suppliable foreign id (rationale documented in Phase
  5's plan). `/editmed <id> ...` and the `med:delete:<id>` callback **do** carry a foreign id a user
  could guess or copy from someone else's message, so both mirror `confirm.py`/`dose_log.py`'s
  neutral-message ownership check (`medication.user.telegram_chat_id == update.effective_chat.id`) —
  same reasoning as those two, not re-litigated per-decision.
- **Dose-time ownership within a medication.** `/editmed <id> time <dose_time_id> <HH:MM>` additionally
  checks `dose_time_id` belongs to the **already-ownership-verified** `medication_id` (not just "exists
  in the DB somewhere") — otherwise a user could edit another user's `DoseTime` row by guessing its id
  while supplying their own `medication_id`.
- **Editing a dose time reschedules the WHOLE medication's jobs, not just the one job.** After
  `update_dose_time` changes `time_of_day`, the handler calls `cancel_medication_reminders` then
  `schedule_medication_reminders` for the owning medication (not a single targeted
  cancel+reschedule of one job). Simpler and provably correct at this bot's personal-use scale (a
  handful of dose times per medication); avoids a second, narrower code path that would need its own
  start/end-date + misfire-grace logic duplicated from `_schedule_one_medication`.
- **`update_dose_time` mutates the existing `DoseTime` row in place** (same `id`) rather than
  delete-and-recreate. This is why editing a dose time is safe against the same FK/history concern as
  D1: the row (and any `DoseLog`s referencing it) is never deleted, only its `time_of_day` changes.
- **No new settings/config, no migration.** `is_active` already exists on `Medication`; no schema change
  needed.

---

## Phases

| Phase | Name | Files owned | Effort |
|-------|------|-------------|--------|
| 6a | Repository: list/owner loaders + soft-delete + dosage/time updates | `bot/db/repository.py` (additions only) | M |
| 6b | Scheduler: medication-scoped cancel/schedule + shared-loop extraction | `bot/services/scheduler_service.py` (additions + pure refactor) | M |
| 6c | `/medications`, `med:delete:` callback, `/editmed` handlers | `bot/handlers/medications.py` (replace stub) | M |
| 6d | Main wiring | `bot/main.py` | S |
| 6e | Tests | `tests/test_medications_repository.py` (new), `tests/test_medications_handler.py` (new), `tests/test_scheduler_service.py` (additive) | M |

Per-phase detail files: `phase-6a-repository.md` … `phase-6e-tests.md` in this directory.

## Feasibility

- **Reuse check:**
  - List/owner loaders: **NEW**, mirror the existing `get_prescription_with_medications` /
    `get_dose_log_with_owner` eager-load-then-check idiom (join for the list query is new — first
    explicit `join()` in `repository.py` alongside the existing `GROUP BY`/aggregation additions from
    Phase 5).
  - Soft-delete / dosage / dose-time update: **NEW**, all follow the existing `session.get → mutate →
    commit → refresh → return` shape used by `confirm_prescription` / `mark_dose_taken`.
  - Scheduler: **REUSE** `scheduler.add_job` / `scheduler.remove_job` / `JobLookupError` guard exactly
    as `cancel_prescription_reminders` / `schedule_prescription_reminders` already do; the only new
    code is the medication-scoped entry points plus the extraction of the shared per-medication loop
    body into `_schedule_one_medication` (pure move, identical trigger/args/misfire-grace construction).
  - Handler: **REUSE** the `confirm.py`/`dose_log.py` callback-routing shape (`_CB_PREFIX`, `_safe_edit`,
    neutral not-available message, blanket `except Exception` last-resort guard) and the `stats.py`
    arg-parsing/usage-hint shape for `/editmed`.
  - Session/lifecycle: **REUSE** `AsyncSessionLocal`, `get_or_create_user`. No new Bot handle, no new
    scheduler instance.
  - Tests: **REUSE** `conftest.py`'s temp-file-SQLite fixture and the existing `MagicMock`-update /
    `AsyncMock`-reply test style from `test_confirm_handler.py` / `test_dose_log_handler.py`.
- **Complexity:** moderate — the ownership + confirmed-status double-check (list-time AND action-time)
  and the shared-loop extraction are the two genuinely careful pieces; both are isolated and each has a
  dedicated risk entry below.
- **Migration:** none — reuses the existing `is_active` column; no new column or table.

## Dependencies

- **Blocked by:** Phase 3 (`scheduler_service.py`'s job-lifecycle primitives) and Phase 1/2 (the
  `Medication`/`Prescription`/`DoseTime` shapes and the Confirm/Discard status contract) — both
  **COMPLETE**.
- **Blocks:** nothing currently planned — no Phase 7 exists yet.
- **Internal ordering (critical path):** `6a → 6b → 6c → (6d ∥ 6e)`.
  - 6a (repo loaders/mutators) blocks 6b (scheduler functions call `get_medication_for_scheduling`) and
    6c (handler imports the repo functions) and 6e (repo tests).
  - 6b (scheduler functions) blocks 6c (handler imports `cancel_medication_reminders` /
    `schedule_medication_reminders`) and 6e (scheduler tests).
  - 6c (handler) blocks 6d (wiring registers the new handlers) and 6e (handler tests import
    `medications` / `editmed` / `handle_medication_callback`).
  - 6d (main wiring) and 6e (tests) are **parallel-safe** once 6c lands (disjoint files).
- **File ownership is disjoint** except `scheduler_service.py` (6b) makes a pure internal refactor to
  code Phase 3 wrote — no other in-flight phase touches that file.

## Integration contract (pin before 6c/6d/6e)

```python
# bot/db/repository.py  — additive (6a)
async def get_active_medications_for_user(session: AsyncSession, user_id: int) -> list[Medication]: ...
#   WHERE Medication.user_id == user_id AND Medication.is_active == True
#         AND Prescription.status == "confirmed" (via join)  -- dose_times eager-loaded, ordered by name
async def get_medication_with_owner(session: AsyncSession, medication_id: int) -> Medication | None: ...
#   eager-loads dose_times, user, prescription -- for ownership + confirmed-status re-checks
async def get_medication_for_scheduling(session: AsyncSession, medication_id: int) -> Medication | None: ...
#   eager-loads dose_times only -- mirrors get_prescription_for_scheduling, used by scheduler_service
async def deactivate_medication(session: AsyncSession, medication_id: int) -> Medication | None: ...
#   is_active -> False; commit; refresh. Returns None if absent (idempotent no-op on repeat calls).
async def update_medication_dosage(session: AsyncSession, medication_id: int, dosage: str) -> Medication | None: ...
async def update_dose_time(session: AsyncSession, dose_time_id: int, time_of_day: time) -> DoseTime | None: ...
#   mutates the EXISTING row's time_of_day in place (same id) -- never deletes/recreates.

# bot/services/scheduler_service.py  — additive + pure refactor (6b)
def _schedule_one_medication(medication: Medication) -> None: ...
#   extracted from schedule_prescription_reminders's existing per-medication loop body (no behavior change)
async def cancel_medication_reminders(session: AsyncSession, medication_id: int) -> None: ...
#   mirrors cancel_prescription_reminders, scoped via get_medication_for_scheduling
async def schedule_medication_reminders(session: AsyncSession, medication_id: int) -> None: ...
#   mirrors schedule_prescription_reminders, scoped via get_medication_for_scheduling + _schedule_one_medication

# bot/handlers/medications.py  — command + callback handlers (6c)
_CB_PREFIX = "med"; _ACTION_DELETE = "delete"     # callback_data: f"med:delete:{medication_id}"
def build_delete_keyboard(medication_id: int) -> InlineKeyboardMarkup: ...
async def medications(update, context) -> None: ...              # CommandHandler("medications")
async def handle_medication_callback(update, context) -> None: ...  # CallbackQueryHandler(pattern=r"^med:")
async def editmed(update, context) -> None: ...                  # CommandHandler("editmed")

# bot/main.py  — three registration lines (6d)
application.add_handler(CommandHandler("medications", medications))
application.add_handler(CommandHandler("editmed", editmed))
application.add_handler(CallbackQueryHandler(handle_medication_callback, pattern=r"^med:"))
```

## Data flow (traced source → sink)

**List:** `/medications` → `medications(update, context)` → `get_or_create_user` →
`get_active_medications_for_user(session, user.id)` (join `Prescription`, filter `is_active=True AND
status='confirmed'`, eager-load `dose_times`) → one reply message per medication, each with a
`build_delete_keyboard(medication.id)` button → no reply at all if the list is empty (`_NO_MEDS`).

**Delete:** tap "🗑️ Delete" → `handle_medication_callback` → parse `med:delete:<id>` → load via
`get_medication_with_owner` → not-found / ownership-mismatch / not-confirmed / already-inactive all
short-circuit to the same neutral `_NOT_AVAILABLE` answer (no oracle) → `cancel_medication_reminders`
(removes every APScheduler job for this medication's dose_times, nulls `apscheduler_job_id`) →
`deactivate_medication` (`is_active → False`) → edit the message (keyboard removed, `_DELETED_MARKER`
appended).

**Edit dosage:** `/editmed <id> dosage <text>` → `editmed` → same ownership/confirmed/active guard →
`update_medication_dosage` → reply confirmation. No scheduler call (dosage is display-only text).

**Edit time:** `/editmed <id> time <dose_time_id> <HH:MM>` → `editmed` → same guard → verify
`dose_time_id` belongs to `medication.dose_times` → parse `HH:MM` (invalid → usage hint, no write) →
`update_dose_time` (mutate in place) → `cancel_medication_reminders` → `schedule_medication_reminders`
(rebuilds every job for this medication from the now-updated `DoseTime` rows, via
`_schedule_one_medication`) → reply confirmation.

## Risk Assessment

| # | Risk | Likelihood (1-5) | Impact (1-5) | Score | Mitigation |
|---|------|-----------------|--------------|-------|------------|
| **R1** | **Hard-delete FK crash** — deleting a `Medication` with existing `DoseLog` history raises `IntegrityError` (`DoseLog.dose_time_id` has no `ondelete=CASCADE`), taking down the callback handler. | 3 | 4 | **12** | D1: soft-delete only. `deactivate_medication` never calls `session.delete`. 6e asserts deleting a medication that already has `taken`/`missed` `DoseLog` rows succeeds and those rows are untouched. |
| **R2** | **Cross-user tamper via forged `medication_id`/`dose_time_id`** — `/editmed`/`med:delete:` carry ids a user could guess/copy, unlike `/stats`. | 2 | 5 | **10** | Ownership check (`medication.user.telegram_chat_id == update.effective_chat.id`) on every action path, neutral `_NOT_AVAILABLE` on mismatch (no oracle) — mirrors `confirm.py`/`dose_log.py`. 6e asserts a second user's id is rejected identically to a nonexistent id. |
| **R3** | **Listing/acting on an unconfirmed medication** — `is_active` defaults `True` before Confirm/Discard resolves the prescription, so a naive filter would expose still-`pending_confirm` medications to edit/delete. | 3 | 3 | 9 | `get_active_medications_for_user` joins `Prescription` and requires `status == "confirmed"`; the same check is re-applied action-side via the eager-loaded `prescription` relationship. 6e seeds a `pending_confirm` medication and asserts it's absent from the list AND rejected by `/editmed`/delete. |
| R4 | **Stale scheduler jobs after edit** — if `schedule_medication_reminders` ran without a prior `cancel_medication_reminders`, `replace_existing=True` on the *same* dose_time still overwrites correctly, but any job whose `time_of_day` changed keeps its old `CronTrigger` unless the DB row was updated first. | 2 | 3 | 6 | `update_dose_time` commits before `cancel_medication_reminders`/`schedule_medication_reminders` run, so the reschedule always reads the new time. 6e asserts the rebuilt job's trigger reflects the new `HH:MM`, not the old one. |
| R5 | **Dose-time cross-medication edit** — `/editmed <own-med-id> time <someone-elses-dose-time-id> <HH:MM>` lets a user retime a `DoseTime` row that isn't theirs by pairing their own (valid) `medication_id` with a foreign `dose_time_id`. | 2 | 4 | 8 | `editmed` checks `dose_time_id in {dt.id for dt in medication.dose_times}` (loaded from the already-ownership-verified medication) before calling `update_dose_time`. 6e asserts a foreign `dose_time_id` is rejected even with a valid, owned `medication_id`. |
| R6 | **Invalid `HH:MM` silently accepted or crashes** — a malformed time string reaching `time(hour, minute)` raises `ValueError` inside the handler. | 2 | 2 | 4 | `_parse_hhmm` catches `ValueError`/`AttributeError` and returns `None`; the handler replies the usage hint and performs no write on `None`. 6e covers out-of-range (`25:00`), non-numeric, and missing-colon inputs. |
| R7 | **Deactivating an already-inactive medication double-answers or double-cancels** — a repeat tap (double-click, or acting on a stale message after the first delete already succeeded). | 2 | 2 | 4 | The callback re-checks `medication.is_active` and treats `False` as `_NOT_AVAILABLE` (same neutral path, idempotent no-op) before calling cancel/deactivate again. 6e asserts a second delete tap is a no-op with the same neutral answer. |

**No score ≥ 15.** R1 (hard-delete crash, 12) and R2 (cross-user tamper, 10) carry mandatory,
already-designed mitigations (soft-delete-only; ownership check on every action path) verified by 6e.

## Backwards compatibility

- **Additive to `repository.py` and `scheduler_service.py`** except one **pure refactor**: the body of
  `schedule_prescription_reminders`'s per-medication loop moves into `_schedule_one_medication`, called
  from both the existing function and the new `schedule_medication_reminders`. Behavior is identical —
  same `CronTrigger` args, same `replace_existing=True`, same `misfire_grace_time` — so all of Phase 3's
  existing `test_scheduler_service.py` cases must stay green **unchanged**.
- **`medications.py`** replaces its stub docstring entirely (nothing currently imports the stub).
- **`main.py`** gains three additive registration lines; no existing handler registration changes.
- **No schema/migration** — `is_active` already exists; no new column, table, or Alembic revision.
- **Integration switch:** removing the three `main.py` lines (and their imports) fully disables
  `/medications`, `/editmed`, and the `med:` callback; nothing else references the new surface. The
  `_schedule_one_medication` refactor is not separately toggleable — reverting it means reverting 6b
  as a whole (see rollback).

## Rollback plan

| Phase | Rollback |
|-------|----------|
| 6a | Delete the six new repository functions. Existing functions + all prior tests unaffected (nothing imports the new ones until 6b/6c/6e). |
| 6b | Revert `schedule_prescription_reminders` to its pre-refactor inline loop body (git revert of this sub-phase's commit restores it verbatim) and delete `cancel_medication_reminders` / `schedule_medication_reminders` / `_schedule_one_medication`. Must roll back together with 6c (6c imports these). |
| 6c | Restore `medications.py` to its stub docstring. Roll back together with 6d (6d imports `medications`/`editmed`/`handle_medication_callback`) and 6b (imports the scheduler functions). |
| 6d | Remove the three registration lines + their imports from `main.py`. The three commands/callback become unhandled (harmless no-op / PTB default "unknown command"). |
| 6e | Delete `tests/test_medications_repository.py` + `tests/test_medications_handler.py`; revert the additive cases in `tests/test_scheduler_service.py`. |

## Timeline

| Phase | Effort | Notes |
|-------|--------|-------|
| 6a Repository | M | No blocker (additive). Blocks 6b + 6c + 6e. |
| 6b Scheduler | M | Blocked by 6a. Includes the pure-refactor extraction — verify Phase-3 tests stay green before adding new ones. Blocks 6c + 6e. |
| 6c Handlers | M | Blocked by 6a + 6b. Blocks 6d + 6e. |
| 6d Main wiring | S | Blocked by 6c. Parallel-safe with 6e. |
| 6e Tests | M | Blocked by 6a + 6b + 6c. Parallel-safe with 6d. |
| **Total** | **~M** | **Critical path: 6a → 6b → 6c → 6e (6d ∥ 6e).** |

---

## Behavioral checklist (verified for this plan)

- [x] Data flow traced end-to-end for all three actions (list / delete / edit-dosage / edit-time); no
  path leaves a scheduler job orphaned or a `DoseTime` edit unscheduled.
- [x] Dependency graph explicit; critical path `6a → 6b → 6c → 6e` and the `6d ∥ 6e` parallel pair
  labeled.
- [x] Risk assessment scored; no score ≥ 15; the two highest risks (R1 hard-delete crash 12, R2
  cross-user tamper 10) have mandatory, already-designed mitigations verified by 6e.
- [x] Backwards compat: additive except one pure, behavior-preserving refactor in
  `scheduler_service.py`, called out explicitly with its own rollback step.
- [x] Test matrix: 6e enumerates repo (confirmed-status filter, soft-delete idempotency, dose-time
  in-place mutation), scheduler (medication-scoped cancel/schedule, job trigger reflects new time,
  Phase-3 regression suite unchanged), and handler (ownership on both actions, cross-medication
  dose-time rejection, invalid `HH:MM`, repeat-delete no-op) cases — each a pytest assertion.
- [x] Rollback per sub-phase documented, including the 6b/6c co-dependency and the 6b refactor's own
  revert step.
- [x] File ownership disjoint except `scheduler_service.py`'s pure refactor, called out explicitly.
- [x] Success criteria objective: `pytest tests/ -v` green including the new/extended suites, with
  every prior suite (esp. `test_scheduler_service.py`) unchanged in behavior.
- [x] All three open design decisions (D1 soft-delete, D2 command-args edit, D3 single-tap delete)
  were surfaced via `AskUserQuestion` and confirmed by the user (2026-07-14) before this plan was
  finalized — not silently picked.
- [x] The `is_active`-before-confirm gap (R3) was discovered during scouting and resolved by
  convention (join on confirmed `Prescription.status`), stated explicitly rather than silently baked
  in.

## Deferred concerns (deliberately out of scope, not silently omitted)

- **Hard delete / permanent removal** — rejected (D1, R1); would need a separate "purge" path that
  also deletes dependent `DoseLog` rows, discarding adherence history. Not requested.
- **Add-medication outside the vision-extraction flow, rename, add/remove individual dose times** —
  YAGNI; the fixed scope is list/edit-existing/deactivate only.
- **Conversation-state or inline-button edit UX** — rejected (D2); command-args is simpler and matches
  existing conventions. Could be revisited if `/editmed`'s argument format proves too fiddly in
  practice.
- **Restore/undo a deactivated medication** — no `/reactivate` command; out of scope, not requested.

## Cook handoff

`/t1k:cook C:\Users\Admin\Desktop\tele\plans\phase-6-medications\plan.md`

> D1/D2/D3 confirmed by the user (2026-07-14) — plan is ready to cook as written. Branch
> `feature/phase-6-medications` already created (currently checked out, off `master`).
