# Plan: Phase 4 — Notifier

## Status: READY — D1 = A (ownership check mandatory) confirmed by user 2026-07-06

> Phase 3 turned each confirmed `DoseTime` into a recurring `CronTrigger` job whose fire-callback,
> the top-level picklable `fire_dose_reminder(dose_time_id)`, is a **logging-only stub**. Phase 4
> fills that single sanctioned seam with a real body: it (a) sends the actual Telegram reminder
> message with an inline "✅ Đã uống" button, (b) creates a `DoseLog` row per fire, (c) wires the
> Taken-button callback that flips `DoseLog.status → taken` + sets `taken_at`, and (d) schedules a
> per-dose **missed-check** follow-up job that auto-marks a still-`pending` `DoseLog` as `missed`
> after `MISSED_DOSE_GRACE_MINUTES`. Phase 5 (`/stats`) stays out of scope and unimported.
>
> Created: 2026-07-06. Branch: `feature/phase-4-notifier` (already checked out — do NOT branch).
> Two live correctness surfaces recur from Phase 3 — **picklable job callbacks** (the new
> `check_missed_dose` is a second one, R3) and a **forgeable-callback-data** security surface on the
> Taken button (R1, D1) — both handled as mandatory requirements, not afterthoughts.

---

## Scope boundary (fixed by the user — do NOT re-litigate)

- **In scope (Phase 4):**
  - `MISSED_DOSE_GRACE_MINUTES` config (default 60, `.env`-overridable).
  - `notifier.py`: a module-level `Bot` singleton (`_bot` / `set_bot` / `get_bot`) + the actual
    send logic (`format_reminder_text`, `send_dose_reminder`).
  - `dose_log.py`: the `dl:` wire-format SSOT, `build_taken_keyboard`, and the Taken-button
    `CallbackQueryHandler` (`handle_dose_log_callback`) — replaces the stub.
  - `scheduler_service.py`: fill `fire_dose_reminder`'s body (create `DoseLog` → send message →
    schedule missed-check) and add a top-level picklable `check_missed_dose(dose_log_id)`.
  - `main.py`: `set_bot(application.bot)` in `_on_startup`; register the `^dl:` `CallbackQueryHandler`.
  - `repository.py`: additive loaders/writers for the dose-log lifecycle.
  - Tests: `test_notifier.py` (new), `test_dose_log_handler.py` (new), and a **required update** to
    `test_scheduler_service.py` (the log-only stub test + the no-notifier-import test).
- **OUT of scope (stays stubbed / unbuilt):** Phase 5 — `/stats`, adherence reporting.
  `AIORateLimiter` (deliberately deferred, see "Deferred concerns"). Localization of the English
  `meal_relation` tokens (see Design decisions). No new schema/migration.
- **Decoupling seam (mandatory, mirrors Phase 3):** `scheduler_service.py`'s **module-top** import
  list stays free of `notifier` — `fire_dose_reminder` imports the notifier via a **deferred import
  inside the function body** (the sanctioned Phase-4 seam-fill). Neither `scheduler_service.py` nor
  `notifier.py` imports anything from `bot/handlers/stats.py`.

---

## Design decisions

### OPEN — must be confirmed before cook

| # | Decision | Options | Recommendation | Blast radius |
|---|----------|---------|----------------|--------------|
| **D1** | **Whether the Taken-button handler enforces an explicit chat-id ownership check** parallel to `confirm.py`'s D2 (which treated a missing ownership check as a **mandatory** security requirement). The callback carries only `dose_log_id`; a forged `dl:taken:{n}` can be sent to the bot **without ever seeing the inline button**. | **A. Include the check (recommended).** `handle_dose_log_callback` loads `DoseLog → DoseTime → Medication → User` via `get_dose_log_with_owner` and compares `user.telegram_chat_id` to `update.effective_chat.id`; on mismatch → the same neutral answer `confirm.py` uses (no id-existence oracle). **B. Omit the check** — rely solely on "only the recipient's chat renders that button." | **A (recommended, and mandated by R1 ≥ 15).** `callback_data` is user-forgeable, so "only the recipient sees the button" is not an access control. Marking **another** user's dose `taken` is a cross-user **health-integrity** violation (they may skip real medication). `confirm.py` already set the precedent that this class of check is mandatory; parity keeps the security posture consistent. Choose **B** only with a compensating control you name explicitly. | A: 4c also consumes `get_dose_log_with_owner` (added in 4b) — a second eager-load path; no new file collision. B: drops one loader + one branch; leaves R1 unmitigated. |

**The rest of this plan is written for the recommended path (D1 = A).** The affected sub-phases (4b
loader set; 4c handler) note the Option-B delta inline. D1 **blocks cook-readiness**.

### RESOLVED-BY-CONVENTION (non-blocking notes)

- **Message text follows `format_summary`'s mechanical join convention** (task-fixed, point 2): include
  `dosage` only if present; include `(meal_relation)` only if present **and** not `"none"`, rendering
  it via `meal_relation.replace('_', ' ')`. The stored `meal_relation` values are English
  (`before` / `after` / `empty_stomach` / `bedtime` / `none`), so the rendered token is English
  (e.g. `(after)`), while the fixed reminder **prefix** `"⏰ Đến giờ uống: "` is Vietnamese. This mixed
  language is an **accepted** consequence of reusing the existing convention verbatim; building a
  `meal_relation` translation table is **out of scope** (YAGNI, no such table exists today). Flagged
  here honestly rather than silently — it carries **no security or migration cost**, so it is resolved
  by convention, not surfaced as a cook-blocking decision.
- **Grace default = 60 min** — `MISSED_DOSE_GRACE_MINUTES: int = 60`, matching Phase 3's D2 working
  assumption; `.env`-overridable. Not re-asked (already anchored in Phase 3's discussion).

---

## Phases

| Phase | Name | Files owned | Effort |
|-------|------|-------------|--------|
| 4a | Config | `bot/config.py`, `.env.example` | S |
| 4b | Repository dose-log lifecycle | `bot/db/repository.py` (additions only) | S |
| 4c | Taken-button handler + keyboard (wire-format SSOT) | `bot/handlers/dose_log.py` (replace stub) | M |
| 4d | Notifier (Bot singleton + send logic) — **contract hub** | `bot/services/notifier.py` (replace stub) | M |
| 4e | Fill `fire_dose_reminder` + `check_missed_dose` | `bot/services/scheduler_service.py` | M |
| 4f | Main wiring (`set_bot` + `dl:` handler) | `bot/main.py` | S |
| 4g | Tests | `tests/test_notifier.py` (new), `tests/test_dose_log_handler.py` (new), `tests/test_scheduler_service.py` (update) | M |

Per-phase detail files: `phase-4a-config.md` … `phase-4g-tests.md` in this directory.

## Feasibility

- **Reuse check:**
  - Bot singleton: **NEW** `notifier.py` body — `_bot: Bot | None`, `set_bot`, `get_bot` (raises if
    `None` — errors-over-silent-fallbacks, no silent no-send). Caching `application.bot` for the
    process lifetime is verified-safe (not per-request scoped). **NOT** `bot_data` (PTB's persistence
    replaces cached `Bot` instances with a placeholder on serialize).
  - Send logic: **NEW** `send_dose_reminder` + `format_reminder_text` in `notifier.py`. Message text
    **reuses `prescription.py::format_summary`'s convention** (dosage/meal_relation join), not a new
    format. `format_reminder_text` takes **primitives** (name, dosage, meal_relation) so `notifier.py`
    stays free of an ORM-model import.
  - Taken keyboard + wire format: **NEW** `build_taken_keyboard` + `dl:` SSOT in `dose_log.py`,
    **mirroring** `confirm.py`'s `build_confirm_keyboard` + `rx:` SSOT (imported by `notifier.py`,
    exactly as `prescription.py` imports `build_confirm_keyboard` from `confirm.py`).
  - Taken handler: **NEW** `handle_dose_log_callback`, **mirroring** `confirm.py`'s parse →
    guards → act → `_safe_edit` + `answer` shape, the idempotency guard, the neutral-message pattern,
    and the last-resort `try/except Exception` outer boundary.
  - Fire seam: **EXTEND** the top-level `fire_dose_reminder(dose_time_id)` — still top-level, still
    `args=[dose_time_id]` (picklability preserved, R3). Opens its own `AsyncSessionLocal`.
  - Missed-check: **NEW** top-level `check_missed_dose(dose_log_id: int)` — a **second** picklable
    job callback (no closure/lambda/partial), scheduled by `fire_dose_reminder` via a one-shot
    `DateTrigger`.
  - Repository: **EXTEND** per the file's YAGNI charter — add 6 thin async functions; the existing
    functions stay untouched.
  - Config: **EXTEND** `Settings` with `MISSED_DOSE_GRACE_MINUTES: int = 60`.
  - Lifecycle: **REUSE** the existing `_on_startup` (`post_init`) — `set_bot(application.bot)` runs
    beside the already-present `start_scheduler()` (loop already running there).
  - Tests: **REUSE** `conftest.py`'s temp-file-SQLite `session` fixture, the `MemoryJobStore`-swap
    `test_scheduler` fixture, `_SessionLocalStub` from `tests.test_prescription_handler`, and the
    `MagicMock`-update / `AsyncMock`-spy style.
- **Complexity:** moderate. No new dependency (APScheduler + PTB already pinned). One new cross-module
  live handle (the `Bot` singleton) with a single well-understood surface (set-before-use, R4), one
  new picklable callback (R3), one forgeable-callback-data security surface (R1/D1).
- **Migration:** **none** — `dose_logs` already exists in the schema/migration history.

## Dependencies

- **Blocked by:** nothing external — Phase 3 is COMPLETE (the `fire_dose_reminder` stub is exactly
  the seam this phase fills). **D1 must be confirmed** before cook.
- **Blocks:** Phase 5 (`/stats`) — which reads the `DoseLog` rows this phase writes. Phase 4 must
  **not** import `bot/handlers/stats.py`.
- **Internal ordering (critical path):** `4a ∥ 4b → 4c → 4d → (4e ∥ 4f) → 4g`.
  - **4d (`notifier.py`) is the contract hub** (contract-first): its `set_bot`/`get_bot` +
    `send_dose_reminder`/`format_reminder_text` surface is consumed by 4e (fire) and 4f (main). Pin
    it before 4e/4f/4g.
  - **4c (`dose_log.py`) is the wire-format SSOT**: `build_taken_keyboard` + the `dl:` format are
    consumed by 4d (send attaches the keyboard) and 4f (handler registration). Pin it before 4d.
  - 4b (repo loaders) blocks 4c (Taken handler) and 4e (fire body). 4a (grace config) blocks 4e.
  - 4e (fire body) and 4f (main wiring) are **parallel-safe** (disjoint files; both depend only on
    the 4c/4d surfaces).
- **File ownership is disjoint** — no two sub-phases edit the same file (D1 = A). *Under D1 = B, 4b
  drops `get_dose_log_with_owner` and 4c drops the ownership branch — still disjoint.*

## Integration contract (pin before 4e/4f/4g)

```python
# bot/services/notifier.py  — SSOT for the live Bot handle + send logic (4d, contract hub)
_bot: Bot | None = None
def set_bot(bot: Bot) -> None: ...                       # called from main._on_startup (post_init)
def get_bot() -> Bot: ...                                # raises RuntimeError if _bot is None (no silent no-send)
def format_reminder_text(name: str, dosage: str | None, meal_relation: str | None) -> str: ...
async def send_dose_reminder(chat_id: int, dose_log_id: int, text: str) -> bool: ...
#   builds build_taken_keyboard(dose_log_id); wraps bot.send_message in try/except TelegramError;
#   returns True on send, False on a caught TelegramError (log-and-continue, no rate limiter — YAGNI)

# bot/handlers/dose_log.py  — SSOT for the Taken-button wire format (4c)
_CB_PREFIX = "dl"; _ACTION_TAKEN = "taken"
# callback_data format:  f"dl:taken:{dose_log_id}"   e.g. "dl:taken:88"  (well under Telegram's 64-byte cap)
def build_taken_keyboard(dose_log_id: int) -> InlineKeyboardMarkup: ...   # "✅ Đã uống"
async def handle_dose_log_callback(update, context) -> None: ...          # registered on pattern r"^dl:"

# bot/services/scheduler_service.py  — job callbacks (4e)
async def fire_dose_reminder(dose_time_id: int) -> None: ...   # TOP-LEVEL, picklable; REAL body (Phase 4)
async def check_missed_dose(dose_log_id: int) -> None: ...     # TOP-LEVEL, picklable, one-shot; idempotent
# missed-check job id (SSOT):  f"missed:{dose_log_id}"   e.g. "missed:88"

# bot/db/repository.py  — additive thin CRUD (4b)
async def get_dose_time_for_reminder(session, dose_time_id) -> DoseTime | None: ...   # eager: DoseTime→Medication→User
async def create_dose_log(session, dose_time_id, scheduled_at) -> DoseLog: ...        # status defaults 'pending'
async def get_dose_log(session, dose_log_id) -> DoseLog | None: ...                   # plain (check_missed_dose)
async def get_dose_log_with_owner(session, dose_log_id) -> DoseLog | None: ...        # eager owner (D1=A)
async def mark_dose_taken(session, dose_log_id) -> DoseLog | None: ...                # status→taken, taken_at=now
async def mark_dose_missed(session, dose_log_id) -> DoseLog | None: ...               # status→missed (unconditional setter)
```

## Data flow (traced source → sink)

**Fire path:** at the cron instant APScheduler loads the reminder job on PTB's asyncio loop →
`fire_dose_reminder(dose_time_id)` opens `AsyncSessionLocal` → `get_dose_time_for_reminder` loads
`DoseTime → Medication → User` → **defensive guard** (dose_time missing / medication `is_active`
False → log + return; the discard path normally already removed this job) → `create_dose_log(
dose_time_id, scheduled_at=datetime.now())` commits (naive local, per the models' wall-clock
convention) → **deferred import** `from bot.services import notifier` → `text =
notifier.format_reminder_text(med.name, med.dosage, med.meal_relation)` →
`notifier.send_dose_reminder(user.telegram_chat_id, dose_log.id, text)` (try/except `TelegramError`
**inside** — a `RetryAfter`/blocked-user error is logged and swallowed, flow continues) →
`scheduler.add_job(check_missed_dose, DateTrigger(run_date = tz_aware_now +
timedelta(minutes=MISSED_DOSE_GRACE_MINUTES)), args=[dose_log.id], id=f"missed:{dose_log.id}",
replace_existing=True, misfire_grace_time=MISFIRE_GRACE_TIME_SECONDS)`.

**Taken path:** user taps ✅ → `callback_data = "dl:taken:{dose_log_id}"` → `handle_dose_log_callback`
parses → opens `AsyncSessionLocal` → **[D1=A]** `get_dose_log_with_owner` → **ownership check**
(`dose_log.dose_time.medication.user.telegram_chat_id != update.effective_chat.id` → neutral answer,
no oracle) → **idempotency guard** (`status != "pending"` → informative "already recorded" answer, no
flip) → `mark_dose_taken` (`status="taken"`, `taken_at=datetime.now()`, commit) → `_safe_edit`
appends a `✅` marker to the message (keyboard removed) → `query.answer()`.

**Missed path:** at `now + grace` the one-shot `DateTrigger` fires `check_missed_dose(dose_log_id)`
on the loop → opens `AsyncSessionLocal` → `get_dose_log` → **idempotency re-check**: only if
`status == "pending"` → `mark_dose_missed` (`status="missed"`, commit); otherwise skip (a late-tapped
Taken racing the missed-check must never un-take a dose). No message is sent. The one-shot job
auto-removes itself after firing.

**Lifecycle:** `main._on_startup` (`post_init`, loop running) calls `set_bot(application.bot)`
**and** `start_scheduler()`; the `application.bot` handle is cached for the whole process lifetime.

## Risk Assessment

| # | Risk | Likelihood (1-5) | Impact (1-5) | Score | Mitigation |
|---|------|-----------------|--------------|-------|------------|
| **R1** | **Forgeable `dl:taken:{n}` callback_data lets one user mark ANOTHER user's dose `taken`** (they never see the button — raw callback data is user-craftable). A false "taken" can cause a real skipped dose. | 3 | 5 | **15 — HIGH** | **D1 = A (mandated by this score):** ownership check via `get_dose_log_with_owner` + neutral answer on mismatch, exactly parallel to `confirm.py`'s mandatory D2. D1 = B is not acceptable without a named compensating control. 4g asserts a mismatched chat is rejected. |
| R2 | `check_missed_dose` not idempotent → a late-tapped Taken racing the missed-check gets **un-taken** (flipped back to `missed`) | 2 | 4 | 8 | The missed-check body re-reads `status` and flips **only** if `== "pending"`. 4g: schedule then mark taken, run `check_missed_dose` → stays `taken`. |
| R3 | `check_missed_dose` non-picklable (nested/closure/lambda/partial) → `SQLAlchemyJobStore` raises at `add_job` or fails to deserialize on restart | 2 | 5 | 10 | **Top-level** module function, `args=[dose_log_id]` (int only). 4g pickles the stored missed job + asserts `func is check_missed_dose`, `args == (dose_log_id,)`. |
| R4 | `get_bot()` called before `set_bot()` (e.g. a job fires during a window where the singleton is unset) → reminder silently never sends | 2 | 4 | 8 | `set_bot(application.bot)` in `_on_startup` (`post_init`, loop running — same place `start_scheduler` runs, before polling). `get_bot()` **raises** `RuntimeError` (errors-over-silent-fallbacks) so the failure is loud, not a silent no-send. |
| R5 | A `TelegramError` (`RetryAfter`, blocked user, chat-not-found) escapes the job → the job crashes and the missed-check is never scheduled | 3 | 3 | 9 | `send_dose_reminder` wraps `bot.send_message` in `try/except telegram.error.TelegramError` (log + return `False`); `fire_dose_reminder` schedules the missed-check **regardless** of send success. A DoseLog whose reminder failed stays `pending` and is correctly marked `missed` after grace. |
| R6 | Phase-3 `test_scheduler_service.py` breaks — `test_fire_dose_reminder_logs_only` (body is no longer log-only) and `test_scheduler_service_has_no_notifier_or_stats_import` (notifier is now a **deferred** import, which `ast.walk` sees) | 5 | 2 | 10 | 4g **updates** both (expected, owned by 4g): replace the log-only test with fire-body tests; retarget the import test to assert notifier is **absent from module-top** (`tree.body`) but still absent-anywhere for `stats`. Called out in Backwards compat. |
| R7 | Naive `DateTrigger` `run_date` localized to the scheduler tz shifts the absolute fire instant if the server tz ≠ `DEFAULT_TIMEZONE` | 2 | 3 | 6 | Compute a **tz-aware** now: `datetime.now(ZoneInfo(settings.DEFAULT_TIMEZONE)) + timedelta(minutes=...)`. 4g asserts the missed job's `run_date` is ≈ grace-minutes ahead. |
| R8 | Duplicate `DoseLog` rows if a misfired reminder job coalesces into multiple runs | 2 | 2 | 4 | APScheduler `coalesce=True` (default) collapses a misfire backlog to one run; `misfire_grace_time` bounds lateness. One fire → one `DoseLog` is the intended cardinality. |
| R9 | Double-tap Taken (or a tap after `missed`) crashes / double-writes | 3 | 2 | 6 | Handler idempotency guard (`status != "pending"` → informative answer, no flip), mirroring `confirm.py`. 4g: second Taken tap → neutral answer, one write. |

**R1 = 15 (HIGH)** → its mitigation (the D1 = A ownership check) is **mandated before 4c ships**;
D1 = B requires an explicit compensating control. All other scores < 15.

## Backwards compatibility

- **Additive at the code layer:** one new config setting, two new service/handler bodies (each
  replacing a stub), one filled seam (`fire_dose_reminder`), 6 new repo functions, two `main.py`
  wiring lines. Nothing existing is modified in `repository.py`, `confirm.py`, or `prescription.py`.
- **Schema/migration:** **none** — `dose_logs` already exists (models + migration history). No column
  is added.
- **⚠ Phase-3 test impact (mandatory, R6):** filling `fire_dose_reminder` **inverts** two Phase-3
  tests in `tests/test_scheduler_service.py`. 4g **must** update that file:
  1. Replace `test_fire_dose_reminder_logs_only` (the body no longer merely logs — it creates a
     `DoseLog`, sends, and schedules a missed-check) with fire-body tests (spy on
     `notifier.send_dose_reminder`; assert a `DoseLog` row is created; assert a `missed:{id}` job is
     scheduled).
  2. Retarget `test_scheduler_service_has_no_notifier_or_stats_import` → assert the notifier import is
     **deferred** (absent from module-top `tree.body`, present only inside `fire_dose_reminder`) and
     that **no** `stats` import exists anywhere. The Phase-3 no-import guarantee for `notifier`
     legitimately changes here (the deferred import is the sanctioned seam-fill).
  This is the one place Phase 4 is **not** purely additive to existing tests — expected, owned by 4g.
- **Phase-1/2 tests:** untouched — `confirm.py`, `prescription.py`, and `repository.py`'s existing
  functions are unchanged, so `test_confirm_handler.py` / `test_prescription_handler.py` /
  `test_repository.py` are unaffected.
- **Integration switch:** reverting the two `main.py` wiring lines + restoring the four stub bodies
  fully disables Phase 4 → Phase-3 behavior (reminders log only). The `missed:{id}` jobs are one-shot
  `DateTrigger` jobs that self-remove after firing; `jobs.sqlite` remains a throwaway file.

## Rollback plan

| Phase | Rollback |
|-------|----------|
| 4a | Revert the `MISSED_DOSE_GRACE_MINUTES` line in `config.py` + the commented `.env.example` line. Nothing reads it until 4e. |
| 4b | Delete the 6 added repo functions. Existing functions + Phase 1/2/3 tests unaffected (nothing imports them until 4c/4e). |
| 4c | Restore `dose_log.py` to its stub docstring. `notifier.py` (4d) and `main.py` (4f) import its surface, so roll 4c back only together with 4d/4f. |
| 4d | Restore `notifier.py` to its stub docstring. `fire_dose_reminder` (4e) + `main.py` (4f) reference it — roll back together. |
| 4e | Restore `fire_dose_reminder` to its logging-only body and delete `check_missed_dose` + the `AsyncSessionLocal`/`DateTrigger`/repo imports it added. Scheduler reverts to Phase-3 log-only fires. |
| 4f | Remove `set_bot(application.bot)` from `_on_startup` and the `^dl:` `CallbackQueryHandler` + the two imports. Bot handle is never cached; Taken taps go unrouted (harmless — no such buttons are sent once 4e/4d are also rolled back). |
| 4g | Delete `tests/test_notifier.py` + `tests/test_dose_log_handler.py`; revert `tests/test_scheduler_service.py` to its Phase-3 state. |

## Timeline

| Phase | Effort | Notes |
|-------|--------|-------|
| 4a Config | S | No blocker; must precede 4e (reads the grace setting). Parallel-safe with 4b. |
| 4b Repository dose-log lifecycle | S | No blocker (additive); must precede 4c + 4e. Parallel-safe with 4a. |
| 4c Taken handler + keyboard (wire-format SSOT) | M | Blocked by 4b. Pins the `dl:` format + `build_taken_keyboard` consumed by 4d/4f. |
| 4d Notifier (Bot singleton + send) — contract hub | M | Blocked by 4c (imports `build_taken_keyboard`). Blocks 4e + 4f. |
| 4e Fill `fire_dose_reminder` + `check_missed_dose` | M | Blocked by 4a + 4b + 4d. Parallel-safe with 4f. |
| 4f Main wiring | S | Blocked by 4c (handler) + 4d (`set_bot`). Parallel-safe with 4e. |
| 4g Tests | M | Blocked by 4a–4f. New notifier + dose-log suites **and** the Phase-3 scheduler-suite update (R6). |
| **Total** | **~M** | **Critical path: 4a/4b → 4c → 4d → 4e/4f → 4g.** 4a ∥ 4b; 4e ∥ 4f. |

---

## Behavioral checklist (verified for this plan)

- [x] Data flow traced end-to-end for all three paths (fire → DoseLog + send + schedule-missed;
  Taken → ownership + idempotency + flip; missed → idempotent re-check + flip). (see "Data flow")
- [x] Dependency graph explicit; critical path + parallel-safe phases (4a ∥ 4b, 4e ∥ 4f) labeled; 4d
  flagged as the contract hub and 4c as the wire-format SSOT.
- [x] Risk assessment scored; the one score ≥ 15 (R1, forgeable callback → cross-user tamper) has a
  mandated mitigation (D1 = A) gating 4c; picklability (R3) and set-before-use (R4) covered.
- [x] Backwards compat: additive code layer; **no migration**; the one non-additive test impact (R6,
  Phase-3 scheduler suite) is called out and owned by 4g; integration switch documented.
- [x] Test matrix: 4g enumerates notifier (singleton/send/format), dose-log handler
  (taken/idempotent/ownership/malformed/unknown), and scheduler (fire-creates-log/sends/schedules-missed,
  missed idempotent, picklability, deferred-import) cases — each a pytest assertion.
- [x] Rollback per sub-phase documented (with the 4c/4d/4f co-dependency called out).
- [x] File ownership disjoint under the recommended D1 = A; the D1 = B delta is additive-subtractive
  only (no new collision).
- [x] Success criteria objective: `pytest tests/ -v` green (new notifier + dose-log suites + updated
  Phase-3 scheduler suite + unchanged Phase-1/2 suites).
- [x] Open decision surfaced (D1, Taken-button ownership check) — **not** silently resolved; flagged
  as blocking cook-readiness with its security cost stated. The localization + grace-default calls are
  resolved-by-convention with honest non-blocking notes.

## Deferred concerns (deliberately out of scope, not silently omitted)

- **`AIORateLimiter`** — not added. A single-user reminder cadence never approaches Telegram's flood
  limits; `RetryAfter` (if it ever occurs) is already caught by the `send_dose_reminder` try/except.
  Revisit only if the bot becomes multi-tenant at scale (YAGNI today).
- **`meal_relation` localization** — the English enum tokens render untranslated (see Design
  decisions). A translation table is a separate, non-blocking follow-up.

## Cook handoff

`/t1k:cook C:\Users\Admin\Desktop\tele\plans\phase-4-notifier\plan.md`

> D1 = A (ownership check mandatory, mitigates R1 = 15) confirmed with the user 2026-07-06. Ready
> to cook. Work stays on branch `feature/phase-4-notifier`.
