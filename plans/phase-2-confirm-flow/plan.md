# Plan: Phase 2 — Confirm / Edit / Discard Flow

## Status: COMPLETE

**Implemented 2026-07-04.** All 5 sub-phases (2a–2e) done.

- **Tests:** 27/27 passing (15 pre-existing + 12 new).
- **Code review:** `t1k-code-reviewer` — score 9/10; no blocking findings; one minor
  non-blocking suggestion (test-hardening for an `ast` import-guard edge case) noted, not required.
- **Verification:** independently verified by `t1k-tester`.

> Phase 1 (Vision Extraction) persists a `Prescription` (status `pending_confirm`) plus its
> `Medication` + `DoseTime` rows and replies with a **plain-text** summary built by the
> standalone `format_summary(prescription) -> str`. Phase 2 makes that reply **interactive**:
> it attaches a Confirm / Edit / Discard `InlineKeyboardMarkup` to the same summary, and adds a
> `CallbackQueryHandler` that flips the persisted `Prescription.status` in response to a tap —
> **without** waking the still-stubbed scheduler (Phase 3) or notifier (Phase 4).
>
> Created: 2026-07-04 (`260704-1551`). Mode: `--auto` (auto-detected research, standard rigor).
> A real authorization surface (callback replay across users) appears here — it is handled as a
> **mandatory requirement**, not a red-team afterthought (see D2).

---

## Design decisions — CONFIRMED

Confirmed with the user via `AskUserQuestion` on 2026-07-04. D1 went with the recommended option.
D2 was always mandatory regardless of confirmation.

| # | Decision | Confirmed choice | Rationale | Blast radius if changed |
|---|----------|----------------|-----------|-------------------------|
| **D1** | **Edit-button mechanism** (the genuinely open scope) | **Minimal "resend a corrected photo" re-extract.** The Edit button edits the message to `"✏️ Send a corrected or clearer photo and I'll read it again."`, **removes the keyboard**, and leaves the old prescription `pending_confirm` but neutralized (no scheduler runs, so it is inert). The resent photo flows through the **existing** Phase-1 `handle_prescription_photo` → a fresh `pending_confirm` Prescription with its own buttons. | KISS / YAGNI: reuses the entire Phase-1 pipeline with **zero** new state machine. A full per-field `ConversationHandler` (Option C) or a free-text-correction merge-LLM (Option B) is significant new surface — conversation state, prompts, extra API cost — not justified before real usage shows *which* fields users actually correct. Phase 2's job is the button plumbing + status lifecycle; per-field editing is a later phase if demand appears. | 2b: one `elif action == "edit"` branch (a few lines). Switching to Option B/C later is **additive** — the `rx:edit:<id>` route and the button already exist; only the branch body changes. |
| **D2** | **Ownership authorization on Confirm / Discard** | **MANDATORY REQUIREMENT — not optional. In the build regardless of confirmation.** Before any state change, verify `update.effective_chat.id == prescription.user.telegram_chat_id`. On mismatch, answer a **neutral** `"This prescription isn't available."` (do not confirm/deny existence). | `callback_data` carries a **guessable sequential integer** `Prescription.id`; a forwarded or replayed callback could let user B confirm/discard user A's prescription. Security correctness is not a toggle. The neutral message avoids turning the handler into an id-enumeration oracle. Surfaced here only for transparency (per the plan-style), not because it is optional. | 2a eager-loads `prescription.user`; 2b adds the guard. Removing the guard re-opens the gap — do not. |

**D1 sub-note (folded in):** the recommendation leaves the edited-away prescription `pending_confirm`
rather than auto-discarding it. Alternative — auto-`discard` the old one on Edit so there is exactly
one live pending prescription. Recommendation keeps it non-destructive (user may still have wanted it);
because nothing schedules in Phase 2, a stray pending row is harmless. Confirm alongside D1.

---

## Phases

| Phase | Name | Files owned | Effort |
|-------|------|-------------|--------|
| 2a | Repository additions | `bot/db/repository.py` (additions only) | S |
| 2b | Callback handler + keyboard builder | `bot/handlers/confirm.py` (replace stub) | M |
| 2c | Attach keyboard to Phase-1 reply | `bot/handlers/prescription.py` (2 surgical edits) | S |
| 2d | Register `CallbackQueryHandler` | `bot/main.py` | S |
| 2e | Tests | `tests/test_confirm_handler.py` (new) | M |

Per-phase detail files: `phase-2a-repository.md` … `phase-2e-tests.md` in this directory.

## Feasibility

- **Reuse check:**
  - Repository: **EXTEND** `bot/db/repository.py` following its stated YAGNI pattern ("more methods
    land alongside the handlers that need them"). Add exactly 3 functions the callback handler needs;
    the 6 existing functions stay untouched (existing tests depend on them).
  - Summary: **REUSE** `format_summary` unchanged as the source of the message text. Phase 2 does **not**
    re-import it into `confirm.py` — the callback handler edits the message via `query.message.text`
    (the already-rendered summary), which also **breaks the potential circular import** (see Risks).
  - Keyboard: **NEW** `build_confirm_keyboard(prescription_id) -> InlineKeyboardMarkup` + the
    `callback_data` format constants live in `confirm.py` (SSOT next to the parser); `prescription.py`
    imports the builder (one-directional import, no cycle).
  - Session: **REUSE** `AsyncSessionLocal` exactly as the photo handler does (`async with … as session:`).
  - Handler registration: **REUSE** the `application.add_handler(...)` pattern already in `main.py`;
    PTB 22.8 ships `CallbackQueryHandler` / `InlineKeyboardButton` / `InlineKeyboardMarkup`.
  - Tests: **REUSE** the established `_SessionLocalStub` + MagicMock/AsyncMock pattern from
    `tests/test_prescription_handler.py` (import the stub), extended for a `CallbackQuery` update.
- **Complexity:** simple–moderate. No external API, no new infra, one new handler + 3 thin repo functions.
- **No Alembic migration required:** `Prescription.status` and `Medication.is_active` already exist
  (models + migration `6a38fcd083a7`). Phase 2 only **writes** those existing columns — purely additive
  at the code layer.

## Dependencies

- **Blocked by:** nothing — Phase 1 is COMPLETE (persisted `pending_confirm` Prescription + `format_summary`
  + a single photo reply are exactly the seam this phase consumes).
- **Blocks:** Phase 3 (scheduler) — which will hook onto the `confirmed` status this phase produces. Phase 2
  must **not** call into scheduler/notifier (still empty stubs).
- **Internal ordering (critical path):** `2a → 2b → (2c ∥ 2d) → 2e`.
  - **2b is the contract hub** (contract-first): it defines the `callback_data` format + `build_confirm_keyboard`
    consumed by 2c, and `handle_confirm_callback` registered by 2d. Fix 2b's public surface before 2c/2d.
  - 2b's handler calls 2a's repo functions — fix 2a's signatures first.
  - 2c and 2d are parallel-safe (disjoint files, both depend only on 2b).
- **File ownership is disjoint** — no two phases edit the same file.

## Integration contract (2b's public surface — pin before 2c/2d)

```python
# bot/handlers/confirm.py  — SSOT for the callback wire format
_CB_PREFIX = "rx"                       # kept short: Telegram caps callback_data at 64 bytes
# wire format:  "rx:<action>:<prescription_id>"   e.g. "rx:confirm:17" (~12 bytes)
#   actions: "confirm" | "discard" | "edit"

def build_confirm_keyboard(prescription_id: int) -> InlineKeyboardMarkup: ...
async def handle_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None: ...

# main.py registers:  CallbackQueryHandler(handle_confirm_callback, pattern=r"^rx:")
```

## Data flow (traced source → sink)

Tap button → Telegram sends `CallbackQuery(data="rx:confirm:<id>")` → `handle_confirm_callback` →
parse `action` + `prescription_id` → `AsyncSessionLocal()` → `get_prescription_with_medications`
(eager-loads `user` + `medications`) → **guards** (not-found → neutral answer · ownership mismatch →
neutral answer (D2) · non-`pending_confirm` → "already {status}" answer, idempotent) → on confirm:
`confirm_prescription` (status→`confirmed`) · on discard: `discard_prescription` (status→`discarded`
**and** every child `Medication.is_active=False`) · on edit: resend prompt (D1) → `query.answer()` +
`query.edit_message_text(query.message.text + "\n\n✅ Confirmed" | "🗑️ Discarded")` with **no**
`reply_markup` (removes the keyboard).

## Risk Assessment

| Risk | Likelihood (1-5) | Impact (1-5) | Score | Mitigation |
|------|-----------------|--------------|-------|------------|
| Authorization bypass — user confirms/discards another's prescription via guessed/replayed `callback_data` (ids are sequential integers) | 3 | 4 | 12 | **D2 mandatory ownership check**: `effective_chat.id == prescription.user.telegram_chat_id` before any state change; neutral "not available" on mismatch (no id-enumeration oracle). Non-optional; in build. |
| Circular import `prescription.py` ↔ `confirm.py` | 3 | 3 | 9 | One-directional import: keyboard builder + `callback_data` constants live in `confirm.py`; `prescription.py` imports the builder. `confirm.py` imports **nothing** from `prescription.py` — it edits via `query.message.text`, not `format_summary`. |
| Stale / double-tap callback double-flips status or crashes | 3 | 3 | 9 | Handler status guard: if `status != "pending_confirm"` → friendly `"Already {status}."` answer, **no** write. Idempotent; `query.answer()` always called so the client spinner clears. |
| Edit-flow scope creep (building a `ConversationHandler` now) | 3 | 3 | 9 | **D1** scopes Edit to the minimal "resend a corrected photo" re-extract; per-field/merge mechanisms deferred, additive later. |
| Accidentally waking scheduler/notifier stubs | 2 | 3 | 6 | Explicit non-goal (task req #6): confirm only flips DB status; `confirm.py` imports neither `scheduler_service` nor `notifier`. Enforced by review + a test asserting no scheduler call. |
| `edit_message_text` raises `BadRequest("Message is not modified")` | 2 | 2 | 4 | Appended status marker (`✅`/`🗑️`/edit prompt) always changes the text; wrap the edit in a defensive try/except `BadRequest` that logs + swallows (the state change already committed). |
| `callback_data` exceeds Telegram's 64-byte cap | 1 | 3 | 3 | Compact `"rx:<action>:<id>"` — ~12–15 bytes even for large ids; well under 64. |
| Changing `format_summary` trailing line breaks a Phase-1 test | 1 | 2 | 2 | Existing tests assert only drug names + `reply_text` called once (positional arg 0 unchanged by adding a `reply_markup=` kwarg). Trailing "buttons coming soon" line is **not** asserted. Verify `pytest tests/ -v` green. |
| Edit races with a new photo → two live pending prescriptions | 2 | 2 | 4 | Acceptable in Phase 2 (no scheduler): each prescription is independent + inert. Revisit when scheduling lands. |

**No risk scores ≥ 15** (Phase 2 is lower-risk than Phase 1). The authorization risk (12) is the load-bearing
one and its mitigation (D2) is **mandatory** regardless of score.

## Backwards compatibility

- **Additive only.** New `confirm.py` body + 3 new repo functions + one `main.py` registration line +
  2 surgical edits to `prescription.py` (attach `reply_markup`; reword the trailing instruction line).
  No schema/migration change (`status`, `is_active` already exist).
- **Phase-1 tests stay green:** adding `reply_markup=` is a kwarg — `call_args[0][0]` (the summary text)
  is unchanged; no test asserts the reworded trailing line.
- **Integration switch:** the single `CallbackQueryHandler(...)` line in `main.py` turns the interactivity
  on; removing it (and the `reply_markup=` on the reply) fully disables Phase 2 with zero residual effect —
  rows already written are inert `pending_confirm` / `confirmed` / `discarded` with nothing scheduled.

## Rollback plan

| Phase | Rollback |
|-------|----------|
| 2a | Delete the 3 added repo functions; the 6 existing functions + their tests are unaffected (nothing imports the new symbols until 2b). |
| 2b | Revert `confirm.py` to its stub docstring; nothing imports it until 2c/2d land. |
| 2c | Revert the 2 edits in `prescription.py` (drop `reply_markup=`, restore trailing line). Reply reverts to plain-text — Phase-1 behavior. |
| 2d | Remove the `CallbackQueryHandler` line in `main.py` — buttons render but taps no-op (Telegram just shows a stale spinner until timeout). Full off = also revert 2c. |
| 2e | Tests are additive; delete `tests/test_confirm_handler.py`. |

## Timeline

| Phase | Effort | Notes |
|-------|--------|-------|
| 2a Repository additions | S | No blocker; must precede 2b (signatures). |
| 2b Callback handler + keyboard builder | M | Contract hub; blocked by 2a. Blocks 2c + 2d. |
| 2c Attach keyboard to reply | S | Blocked by 2b (imports `build_confirm_keyboard`). Parallel-safe with 2d. |
| 2d Register `CallbackQueryHandler` | S | Blocked by 2b (imports `handle_confirm_callback`). Parallel-safe with 2c. |
| 2e Tests | M | Blocked by 2a–2d. Establishes the `CallbackQuery`-update mock. |
| **Total** | **~M** | **Critical path: 2a → 2b → 2c/2d → 2e.** 2c ∥ 2d. |

---

## Behavioral checklist (verified for this plan)

- [x] Data flow traced: tap → callback parse → session → repo load + guards → status flip / is_active → message edit + answer. (see "Data flow")
- [x] Dependency graph explicit; critical path + parallel-safe phases (2c ∥ 2d) labeled.
- [x] Risk assessment scored; highest (auth, 12) has a **mandatory** mitigation (D2); no score ≥ 15.
- [x] Backwards compat: additive, no migration; Phase-1 tests stay green; integration switch documented.
- [x] Test matrix: 2e enumerates confirm/discard/edit/idempotent/ownership/malformed cases, each a pytest assertion.
- [x] Rollback per phase documented.
- [x] File ownership disjoint — every phase owns distinct files.
- [x] Success criteria objective: `pytest tests/ -v` green (incl. new confirm-handler tests + unchanged Phase-1 suite).
- [x] Open decisions surfaced (D1 Edit-mechanism; D2 flagged mandatory) — **not** silently defaulted.

## Cook handoff

`/t1k:cook C:\Users\Admin\Desktop\tele\plans\phase-2-confirm-flow\plan.md`

> D1 (Edit mechanism) confirmed with the user 2026-07-04; D2 (ownership check) is mandatory and in the build. Ready to cook.
