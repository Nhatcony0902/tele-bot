# Plan: Phase 3 — Scheduler

## Status: READY — D1=A, D2=A confirmed by user 2026-07-06

> Phase 2 (Confirm / Edit / Discard) flips a persisted `Prescription.status` to `confirmed`
> when the user taps Confirm — **without** waking the still-stubbed scheduler. Phase 3 replaces
> that stub with real **scheduling infrastructure**: a standalone `AsyncIOScheduler` singleton
> backed by a **persistent** `SQLAlchemyJobStore`, started/stopped on the bot's own asyncio loop,
> that turns each confirmed `DoseTime` into a recurring `CronTrigger` job. The fire-callback is a
> **logging-only stub** (`fire_dose_reminder(dose_time_id)`) — actually sending the Telegram
> reminder, the "Taken" button, and the acknowledgment loop are **Phase 4** and stay stubbed.
>
> Created: 2026-07-06 (`260706-0930`). Mode: `--auto` (research pre-completed; standard rigor).
> A real persistence-correctness surface (picklable job callbacks) and a loop-ownership surface
> (start the scheduler only after the loop is running) appear here — handled as **mandatory
> requirements**, not afterthoughts (see Risks R1, R3).

---

## Scope boundary (fixed by the user — do NOT re-litigate)

- **In scope (Phase 3):** APScheduler dependency + config; the `scheduler_service.py` singleton +
  jobstore + lifecycle; a top-level picklable `fire_dose_reminder` **stub**; a per-`DoseTime`
  `CronTrigger` reminder job with correct `end_date`/misfire/replace semantics; wiring
  `confirmed → schedule` and `discard → cancel`; tests.
- **OUT of scope (stays stubbed):** Phase 4 — sending the Telegram reminder message, the "Taken"
  button, DoseLog acknowledgment, marking a dose `missed`. Phase 5 — `/stats`.
- **Decoupling seam (mandatory, mirrors `confirm.py`'s non-goal docstring):** Phase 3 imports /
  implements **nothing** from `bot/services/notifier.py` or `bot/handlers/stats.py`. The single
  fill-in point for Phase 4 is the body of the top-level `fire_dose_reminder(dose_time_id)` stub.
- **Jobstore isolation:** APScheduler persists jobs to a **dedicated sync SQLite file**
  (`JOBS_DATABASE_URL`, a `sqlite:///` URL), entirely separate from the app's async
  `DATABASE_URL` / aiosqlite engine. **No Alembic migration** for that file — APScheduler
  auto-creates its own table.

---

## Design decisions — OPEN (must be confirmed before cook)

Two genuine scope-boundary calls carry real cost (a layering choice; a schema migration). Per the
plan-style and `always-ask-on-unresolved.md`, they are surfaced — **not** silently defaulted.
Both **block cook-readiness**.

| # | Decision | Options | Recommendation | Blast radius |
|---|----------|---------|----------------|--------------|
| **D1** | **Where the `confirmed → schedule` / `discard → cancel` wiring lives.** The research names `repository.confirm_prescription()` as the "natural hook point", but the repository's own charter is *thin CRUD, no side-effects*, and Phase 2's repo unit tests call those functions directly. | **A. Handler orchestrates** — `bot/handlers/confirm.py`, right after `confirm_prescription`/`discard_prescription` succeed, calls `scheduler_service.schedule_prescription_reminders(...)` / `cancel_prescription_reminders(...)`. Repository stays pure. **B. Repository calls the scheduler** — `confirm_prescription`/`discard_prescription` invoke the scheduler directly (the literal "hook point"). | **A (recommended).** Keeps `repository.py` a side-effect-free DB layer (its stated charter), keeps the scheduling orchestration in the handler/service tier, and keeps Phase 2's **repository** unit tests pure (they never touch the scheduler). Option B would make every direct `confirm_prescription` call in Phase 2's repo tests fire the scheduler singleton — a broader test break and a layering inversion. **Either way** Phase 2's *handler* test `test_confirm_does_not_touch_scheduler` must be updated (see Backwards compat). | A: 3e edits `confirm.py` only. B: 3e edits `repository.py` + `confirm.py` (2 files — no longer disjoint from 3d). Switching later is a small, mechanical move of two call sites. |
| **D2** | **How much of the missed-dose companion job Phase 3 builds.** The scope calls for "groundwork only"; the companion "grace-period" job has **no meaningful behavior** without the Phase-4 "Taken" button (it can't decide `missed` without knowing if the dose was acknowledged). | **A. Reminder job ONLY.** Phase 3 schedules just the `fire_dose_reminder` job per `DoseTime`, reusing the **existing** `DoseTime.apscheduler_job_id` column. The companion missed-check job + a second `missed_check_job_id` column + its Alembic migration are **Phase 4's**. **No migration in Phase 3.** **B. Reminder + companion stub.** Phase 3 also schedules a logging-only `fire_missed_check(dose_time_id)` companion job (`start + MISSED_DOSE_GRACE_MINUTES`), which requires a **new `DoseTime.missed_check_job_id` column → one Alembic migration**, plus `MISSED_DOSE_GRACE_MINUTES` config. | **A (recommended).** A companion job that only logs, whose new column nothing reads, plus a migration, is speculative scaffolding (YAGNI) — the missed/acknowledged distinction is inseparable from Phase 4's Taken-button loop. The seam stays clean: `schedule_prescription_reminders()` is the single function Phase 4 extends to also schedule the companion. Choose **B** only if you want the two-job-per-dose pattern proven end-to-end **now** and accept the migration cost. | A: no schema change, `MISSED_DOSE_GRACE_MINUTES` deferred. B: adds a migration + column + a second top-level stub callback + config; risk R10. |

**The rest of this plan is written for the recommended path (D1=A, D2=A).** The two affected
sub-phases (3e wiring location; 3a/3b/3d migration+companion) note the Option-B delta inline.

---

## Phases

| Phase | Name | Files owned | Effort |
|-------|------|-------------|--------|
| 3a | Dependencies + config | `requirements.txt`, `bot/config.py`, `.env.example` | S |
| 3b | Scheduler service (core + seam) | `bot/services/scheduler_service.py` (replace stub) | L |
| 3c | Scheduler lifecycle in main | `bot/main.py` | S |
| 3d | Repository scheduling loader | `bot/db/repository.py` (additions only) | S |
| 3e | Wire confirm→schedule / discard→cancel | `bot/handlers/confirm.py` (D1=A) | M |
| 3f | Tests | `tests/test_scheduler_service.py` (new) + `tests/test_confirm_handler.py` (update) | M |

Per-phase detail files: `phase-3a-deps-config.md` … `phase-3f-tests.md` in this directory.

## Feasibility

- **Reuse check:**
  - Scheduler: **NEW** `bot/services/scheduler_service.py` body — replaces the existing stub
    docstring. Standalone `AsyncIOScheduler` singleton (NOT PTB's `JobQueue`: JobQueue wraps
    AsyncIOScheduler but is not built for persistent stores and its jobs aren't picklable).
  - Jobstore: **NEW** `SQLAlchemyJobStore(url=settings.JOBS_DATABASE_URL)` on a **dedicated** sync
    `sqlite:///` file — kept entirely separate from the async app engine in `db/session.py`.
  - Config: **EXTEND** `bot/config.py` `Settings` in its existing UPPER_SNAKE + typed-default
    style (`JOBS_DATABASE_URL`, `MISFIRE_GRACE_TIME_SECONDS`).
  - Repository: **EXTEND** `bot/db/repository.py` per its stated YAGNI pattern — add **one** loader
    (`get_prescription_for_scheduling`) that eager-loads `medications → dose_times`. The 8 existing
    functions stay untouched (Phase 1/2 tests depend on them); the existing
    `get_prescription_with_medications` is **not** modified (it loads `user`+`medications`, not
    dose_times — changing it would ripple into Phase 2).
  - Lifecycle: **REUSE** PTB's `Application.builder().post_init(...).post_shutdown(...)` — start the
    scheduler on the running loop, never at import time (loop-ownership gotcha, R3).
  - Fire seam: **NEW** top-level `async def fire_dose_reminder(dose_time_id: int)` — logging-only
    stub; the **only** thing Phase 4 fills in. Args are a picklable `int`, never the `Application`
    or an ORM object (persistence constraint, R1).
  - Tests: **REUSE** the `conftest.py` temp-file-SQLite `session` fixture + pytest-asyncio style;
    a fresh `AsyncIOScheduler(MemoryJobStore())` per test for isolation from `jobs.sqlite`.
- **Complexity:** moderate. No external network API; one new infra component (scheduler) with two
  well-understood correctness surfaces (picklability, loop ownership) already de-risked by research.
- **APScheduler pin:** `APScheduler>=3.11,<4` (3.x stable; 4.x is alpha — avoid).
- **Migration:** **none** under D2=A (reuses `DoseTime.apscheduler_job_id`). D2=B adds exactly one.

## Dependencies

- **Blocked by:** nothing external — Phase 2 is COMPLETE (a `confirmed` status is exactly the seam
  this phase consumes). D1 + D2 must be **confirmed** before cook.
- **Blocks:** Phase 4 (send reminder + Taken button) — which fills in `fire_dose_reminder` and (D2)
  adds the missed-check companion. Phase 3 must **not** import `notifier.py` / `stats.py`.
- **Internal ordering (critical path):** `3a → 3d → 3b → (3c ∥ 3e) → 3f`.
  - **3b is the contract hub** (contract-first): it owns the public scheduler surface consumed by
    3c (lifecycle), 3e (schedule/cancel), and 3f (tests). Pin 3b's signatures before 3c/3e.
  - 3b imports `settings` (3a) and the repo loader (3d) — fix those first.
  - 3c (lifecycle) and 3e (wiring) are **parallel-safe** (disjoint files, both depend only on 3b).
- **File ownership is disjoint** — no two sub-phases edit the same file (D1=A). *Under D1=B, 3e also
  touches `repository.py`, colliding with 3d — a reason the recommendation is D1=A.*

## Integration contract (3b's public surface — pin before 3c/3e/3f)

```python
# bot/services/scheduler_service.py  — SSOT for the scheduler singleton + job seam
scheduler: AsyncIOScheduler          # module-level singleton; jobstore=SQLAlchemyJobStore(JOBS_DATABASE_URL)

def start_scheduler() -> None: ...            # called from main.post_init (loop already running)
def shutdown_scheduler() -> None: ...         # called from main.post_shutdown

async def fire_dose_reminder(dose_time_id: int) -> None: ...   # TOP-LEVEL, picklable, LOGGING-ONLY stub (Phase 4 fills in)

async def schedule_prescription_reminders(session: AsyncSession, prescription_id: int) -> None: ...
async def cancel_prescription_reminders(session: AsyncSession, prescription_id: int) -> None: ...

# job id format (SSOT):  f"dose:{dose_time_id}"   e.g. "dose:41"
# add_job(fire_dose_reminder, trigger=CronTrigger(...), id=f"dose:{id}", args=[dose_time_id],
#         replace_existing=True, misfire_grace_time=settings.MISFIRE_GRACE_TIME_SECONDS)
```

## Data flow (traced source → sink)

**Schedule path:** Confirm tap (Phase-2 `handle_confirm_callback`) → `confirm_prescription` commits
`status=confirmed` → **[D1=A]** handler calls `schedule_prescription_reminders(session, id)` →
`get_prescription_for_scheduling` loads `medications → dose_times` → for each `DoseTime`: compute
`start = medication.start_date or date.today()`, `end_date = start + timedelta(days=duration_days-1)`
if `duration_days` else `None` (off-by-one: last fire is day `duration_days`) → build
`CronTrigger(hour, minute, start_date, end_date, timezone=DEFAULT_TIMEZONE)` →
`scheduler.add_job(fire_dose_reminder, args=[dose_time.id], id=f"dose:{dose_time.id}",
replace_existing=True, misfire_grace_time=...)` → persist `dose_time.apscheduler_job_id`, commit →
`SQLAlchemyJobStore` pickles `(fire_dose_reminder, [dose_time_id])` into `jobs.sqlite`.

**Fire path (Phase 3 slice):** at the cron instant APScheduler loads the job on PTB's asyncio loop
(default `AsyncIOExecutor`, no `run_coroutine_threadsafe` needed) → `fire_dose_reminder(dose_time_id)`
→ **logs only** (Phase 4 replaces the body to send the Telegram message + "Taken" button).

**Cancel path:** Discard tap → `discard_prescription` (status→`discarded`, meds `is_active=False`) →
**[D1=A]** handler calls `cancel_prescription_reminders(session, id)` → load dose_times → for each
with an `apscheduler_job_id`: `scheduler.remove_job(job_id)` guarded against `JobLookupError` → null
the `apscheduler_job_id` column, commit.

**Lifecycle:** `main.build_application()` registers `post_init=_on_startup` (calls
`start_scheduler()` — loop is running) and `post_shutdown=_on_shutdown` (`shutdown_scheduler()`).
The scheduler singleton is **constructed** at import but **started** only in `post_init` (R3).

## Risk Assessment

| # | Risk | Likelihood (1-5) | Impact (1-5) | Score | Mitigation |
|---|------|-----------------|--------------|-------|------------|
| R1 | Non-picklable job callback (lambda / bound method / closure over `Application` or an ORM object) → `SQLAlchemyJobStore` raises at `add_job` or fails to deserialize on restart | 2 | 5 | 10 | **Top-level** `fire_dose_reminder(dose_time_id: int)`; `args=[dose_time_id]` — primitive int only, **never** the `Application`/ORM object. 3f test pickles the stored job + asserts `job.args == (dose_time_id,)`. |
| R2 | Phase-2 `test_confirm_handler.py` breaks — `confirm.py` now calls the scheduler, inverting `test_confirm_does_not_touch_scheduler` and firing the singleton in confirm/discard tests | 4 | 3 | 12 | 3f **updates** that suite: invert/replace the abstinence test (confirm now schedules), and monkeypatch `schedule_prescription_reminders`/`cancel_prescription_reminders` to spies in the confirm/discard tests so no real jobstore is touched. Called out in Backwards compat. |
| R3 | Scheduler started at import / before the loop is running → `RuntimeError: no running event loop` | 3 | 4 | 12 | Construct the singleton at import; **`start()` only in `post_init`**, `shutdown()` in `post_shutdown`. Never `start()` at module top level or before `run_polling()`. |
| R4 | Off-by-one `end_date` — last fire lands on day `duration_days+1` (or `duration_days-1`) | 3 | 3 | 9 | `end_date = start + timedelta(days=duration_days - 1)`; `duration_days is None → end_date=None` (indefinite). 3f asserts the computed `end_date` for a 5-day course. |
| R5 | Jobstore accidentally pointed at the async `DATABASE_URL` (aiosqlite) instead of a sync `sqlite:///` URL → APScheduler's sync store errors | 2 | 4 | 8 | Dedicated `JOBS_DATABASE_URL: str = "sqlite:///jobs.sqlite"` (plain sync driver), documented as **separate** from `DATABASE_URL`; `.env.example` notes the distinction. |
| R6 | Partial state — status committed `confirmed` but scheduling then raises → a confirmed prescription with no jobs | 2 | 3 | 6 | Schedule immediately after the status commit in the same handler path; log clearly on failure (errors-over-silent-fallbacks). `replace_existing=True` makes a re-confirm/reschedule idempotent, so recovery is a repeat tap. |
| R7 | `ConflictingIdError` on restart / reschedule (same `dose:{id}` added twice) | 2 | 3 | 6 | `replace_existing=True` on **every** `add_job`. 3f test schedules twice → one job, no error. |
| R8 | `misfire_grace_time` left at the tiny (~1s) default → after any downtime, due reminders are dropped instead of firing late | 2 | 3 | 6 | Explicit generous `MISFIRE_GRACE_TIME_SECONDS: int = 3600` (a late medication reminder is still valuable). Configurable. |
| R9 | `remove_job` on an already-gone / never-scheduled job raises `JobLookupError` | 3 | 2 | 6 | Guard every `remove_job` in `try/except JobLookupError` (log-and-continue), then null the column regardless. 3f test cancels a missing job → no raise. |
| R10 | (D2=B only) Companion missed-check job scope creep — a migration + column + stub with no live behavior | 2 | 2 | 4 | **D2=A recommended** — defer the companion + column + migration to Phase 4. If D2=B: the companion callback is logging-only and the migration is a single additive nullable column. |

**No risk scores ≥ 15.** The two load-bearing risks are R2 (Phase-2 test breakage, 12) and R3
(loop-ownership, 12); both have concrete, mandatory mitigations in 3f and 3c respectively.

## Backwards compatibility

- **Additive at the code layer:** new dependency, 2 new config settings, a new service body
  (replacing a stub), one `main.py` lifecycle wiring, one new repo loader, and (D1=A) two new call
  sites in `confirm.py`. The existing `get_prescription_with_medications` is **not** modified.
- **Schema/migration:** **none under D2=A** — scheduling reuses the existing
  `DoseTime.apscheduler_job_id` column (already in migration history). *D2=B adds exactly one
  additive nullable column `DoseTime.missed_check_job_id` + one Alembic migration.*
- **⚠ Phase-2 test impact (mandatory, R2):** wiring the scheduler into `confirm.py` **inverts**
  `tests/test_confirm_handler.py::test_confirm_does_not_touch_scheduler` and makes the confirm/discard
  handler tests invoke the scheduler singleton. 3f **must** update that file: replace the abstinence
  assertion with "confirm schedules / discard cancels" spy assertions, and stub the scheduler
  functions in the pre-existing confirm/discard tests so they don't touch a real jobstore. This is
  the one place Phase 3 is **not** purely additive to existing tests — it is expected and owned by 3f.
- **Integration switch:** removing the two `confirm.py` call sites (D1=A) + the `post_init`/
  `post_shutdown` wiring fully disables Phase 3 with zero residual effect — confirmed rows are inert
  and no jobs are written. `jobs.sqlite` is a throwaway file (delete to reset all persisted jobs).
- **Phase 1 tests:** untouched — Phase 3 changes nothing they exercise.

## Rollback plan

| Phase | Rollback |
|-------|----------|
| 3a | Revert the `requirements.txt` pin + the 2 `config.py` settings + `.env.example` lines. Nothing imports APScheduler until 3b. |
| 3b | Restore `scheduler_service.py` to its stub docstring. Nothing imports its symbols until 3c/3e land. |
| 3c | Remove `post_init`/`post_shutdown` from the builder chain in `main.py`. Scheduler is constructed but never started — jobs neither fire nor persist. |
| 3d | Delete the added `get_prescription_for_scheduling` loader. Existing repo functions + Phase 1/2 tests unaffected (nothing imports it until 3b). |
| 3e | Remove the two scheduler call sites (+ the scheduler import) from `confirm.py`; restore the original non-goal docstring line. Confirm/discard revert to pure status flips — Phase-2 behavior. |
| 3f | Revert `test_confirm_handler.py` to its Phase-2 state; delete `tests/test_scheduler_service.py`. |

## Timeline

| Phase | Effort | Notes |
|-------|--------|-------|
| 3a Dependencies + config | S | No blocker; must precede 3b (imports `settings`). |
| 3d Repository scheduling loader | S | No blocker (additive); must precede 3b (which calls it). Parallel-safe with 3a. |
| 3b Scheduler service (core + seam) | L | Contract hub; blocked by 3a + 3d. Blocks 3c, 3e, 3f. |
| 3c Scheduler lifecycle in main | S | Blocked by 3b (imports `start`/`shutdown`). Parallel-safe with 3e. |
| 3e Wire confirm→schedule / discard→cancel | M | Blocked by 3b (imports `schedule`/`cancel`). Parallel-safe with 3c. |
| 3f Tests | M | Blocked by 3a–3e. New scheduler suite **and** the Phase-2 confirm-suite update (R2). |
| **Total** | **~L** | **Critical path: 3a/3d → 3b → 3c/3e → 3f.** 3a ∥ 3d; 3c ∥ 3e. |

---

## Behavioral checklist (verified for this plan)

- [x] Data flow traced: tap → confirm commit → load meds+dose_times → CronTrigger (start/end_date) → add_job (picklable stub) → persist job id → jobstore pickle; fire path (log-only); cancel path (guarded remove). (see "Data flow")
- [x] Dependency graph explicit; critical path + parallel-safe phases (3a ∥ 3d, 3c ∥ 3e) labeled; 3b flagged as the contract hub.
- [x] Risk assessment scored; highest (R2, R3 at 12) have mandatory mitigations; no score ≥ 15.
- [x] Backwards compat: additive code layer; **no migration under D2=A**; the one non-additive test impact (R2, Phase-2 confirm suite) is called out and owned by 3f; integration switch documented.
- [x] Test matrix: 3f enumerates schedule/end-date/indefinite/reschedule/cancel/missing-job/picklability/no-notifier-import cases + the Phase-2 suite update, each a pytest assertion.
- [x] Rollback per phase documented.
- [x] File ownership disjoint under the recommended D1=A (3e touches only `confirm.py`); the D1=B collision with 3d is noted as a reason to prefer A.
- [x] Success criteria objective: `pytest tests/ -v` green (new scheduler suite + updated Phase-2 confirm suite + unchanged Phase-1 suite).
- [x] Open decisions surfaced (D1 wiring location; D2 missed-check scope) — **not** silently defaulted; both flagged as blocking cook-readiness.

## Cook handoff

`/t1k:cook C:\Users\Admin\Desktop\tele\plans\phase-3-scheduler\plan.md`

> D1 (wiring location = A: handler orchestrates) and D2 (missed-check scope = A: reminder job only,
> no migration) confirmed with the user 2026-07-06. Ready to cook.
