# Plan: Phase 5 — `/stats` adherence summary

## Status: READY — D1 confirmed as A (ignore `is_active`; historically accurate, no code delta)

> Phases 0–4 turned prescriptions into recurring reminder jobs that write one `DoseLog` per fire
> (`status` = pending → flips to `taken` on the ✅ button or `missed` after the grace window). Phase 5
> is the **first read side** of that data: a `/stats` command that replies with an **overall adherence
> %** plus a **per-medication breakdown** over a trailing window — `/stats` = last 7 days, `/stats
> month` = last 30 days. Adherence = `taken / (taken + missed)` over `DoseLog` rows whose
> `scheduled_at` falls in the window; `pending`/`skipped` rows are excluded from both numerator and
> denominator; a window with no resolved doses replies **"no data yet"** rather than dividing by zero.
>
> Created: 2026-07-06. Branch: **create `feature/phase-5-stats` at cook start** (currently on
> `master`; per project memory each phase gets its own feature branch — never commit straight to
> master). This is the final planned phase — it **blocks nothing** downstream.

---

## Scope boundary (fixed by the user — do NOT re-litigate)

- **In scope (Phase 5):**
  - `repository.py`: one additive read function `get_adherence_stats(session, user_id, window_start,
    window_end)` + two result dataclasses (`MedicationAdherence`, `AdherenceStats`) — mirrors the
    existing `MedicationSpec` dataclass-in-repository precedent.
  - `stats.py` (replace the stub docstring): the `/stats` `CommandHandler` — argument parse
    (`""`→7d, `"month"`→30d, anything else→usage hint), the trailing-window computation, the
    message formatter, and the reply.
  - `main.py`: register `CommandHandler("stats", stats)` (one import + one line).
  - Tests: `tests/test_stats_repository.py` (new — the aggregation query) and
    `tests/test_stats_handler.py` (new — arg parsing, window bounds, message content, no-data reply).
- **OUT of scope (do NOT build):** week-over-week / historical trend charts, per-day breakdowns,
  graphs/images, CSV/export, admin or multi-user aggregation, streaks/badges, localization of the
  English UI labels, any new schema or migration. `/stats` only ever reports the **calling chat's own**
  data.
- **Decoupling / read-only seam:** Phase 5 is purely additive and read-only against `DoseLog`. It
  imports **nothing** from `notifier.py` / `scheduler_service.py` / `confirm.py` / `dose_log.py`, and
  those modules already (by Phase-3/4 design) import **nothing** from `stats.py`. No write path, no
  status mutation.

---

## Design decisions

### OPEN — must be confirmed before cook

| # | Decision | Options | Recommendation | Blast radius |
|---|----------|---------|----------------|--------------|
| **D1** | **Does the stats window include `DoseLog` rows of medications now `is_active=False`?** The fixed scope says "overall % across all the user's **active** medications", but it ALSO says "include any medication with ≥1 dose_log in the window." These pull opposite ways for a med a user **discarded** mid-window: `discard_prescription` sets `is_active=False`, so a literal `is_active=True` filter would make a med you faithfully took for 6 days then discarded today show **zero** in your 7-day stats. | **A. Ignore `is_active` (recommended).** Count every med with ≥1 resolved log in the window regardless of `is_active`. Adherence is a **historical record** — a dose you took last week still happened even if the med was later discarded. | **B. Filter `is_active=True`.** Literal reading of "active"; discarded meds' historical logs vanish from stats. | **A:** `get_adherence_stats` filters only on `user_id` + window + status; no `is_active` predicate. Historically accurate; matches "≥1 dose_log in window". **B:** adds `Medication.is_active == True` to the WHERE — one line — but silently drops real adherence history for recently-discarded meds. The choice changes user-facing numbers, so it is surfaced rather than silently picked. |

**D1 = A confirmed by the user (2026-07-06).** This plan is cooked as written: no `is_active` predicate
in `get_adherence_stats`; Option B's WHERE-predicate delta is dropped.

### RESOLVED-BY-CONVENTION (non-blocking notes)

- **Unrecognized argument → neutral usage hint (not a silent 7-day fallback).** `/stats week`,
  `/stats 2024`, `/stats foo` → reply `"Usage: /stats (last 7 days) or /stats month (last 30
  days)."` and return. Chosen over silently defaulting to 7 days (errors-over-silent-fallbacks spirit:
  don't hand a user 7-day data when they asked for something else). The literal argument is matched
  **case-insensitively** (`"Month"` works). Small UX call, made without re-asking per the task.
- **Window computed in naive local wall-clock** (`date.today()` / `datetime.combine(..., time.min)`),
  **matching `DoseLog.scheduled_at`** which Phase 4b writes via naive `datetime.now()`. No timezone
  conversion — consistent with the models' documented "all DateTime columns store timezone-naive local
  wall-clock" convention. Introducing tz-aware arithmetic here would drift the window off the clock the
  data was written in (R4). Non-blocking.
- **Half-open window `[start, end)`**, `end = midnight after today`, so all of today's doses are
  included and there is no microsecond off-by-one at the upper edge (R1). `scheduled_at >= start AND
  scheduled_at < end`.
- **Per-medication filter = "≥1 *resolved* (taken/missed) log"**, not "≥1 log of any status." This is
  the direct operationalization of the fixed "don't show a confusing 0/0" clause: a med with only
  `pending`/`skipped` logs would compute `0/0`, so it is excluded. Falls out for free — the query's
  `status IN ('taken','missed')` filter means such meds never appear. Non-blocking (a consequence of
  the fixed scope, not a new choice).
- **Ownership: no explicit check needed, and here's the proof.** The `rx:`/`dl:` callbacks needed an
  ownership check because their `callback_data` carries a **forgeable foreign id** (a user could craft
  `dl:taken:{someone-elses-id}`). `/stats` is a plain text command carrying **no id** — it reads only
  `update.effective_chat.id → get_or_create_user → user.id`, and `get_adherence_stats` is scoped to
  that `user_id`. There is no untrusted id to validate, so the `user_id` scope **is** the access
  boundary. (This reasoning is asserted explicitly rather than assumed — see R2.)
- **Percent rendering: rounded whole number** (`round(100*taken/(taken+missed))` → `"86%"`). KISS;
  one-decimal precision is unnecessary for a personal adherence glance. Overall totals are **summed at
  the format site** from `per_medication` (SSOT — not stored on the dataclass; no derived field).
- **UI language: English labels** (`"📊 Adherence — last 7 days"`, `"Overall"`, `"No data yet"`),
  matching `start.py` / `confirm.py`'s English UI. Only the Phase-4 reminder **prefix** is Vietnamese;
  stats reuse the dominant English convention. Non-blocking, no localization built (YAGNI).

---

## Phases

| Phase | Name | Files owned | Effort |
|-------|------|-------------|--------|
| 5a | Repository aggregation query + result dataclasses | `bot/db/repository.py` (additions only) | S |
| 5b | `/stats` command handler (arg parse + window + format + reply) | `bot/handlers/stats.py` (replace stub) | M |
| 5c | Main wiring (`CommandHandler("stats")`) | `bot/main.py` | S |
| 5d | Tests | `tests/test_stats_repository.py` (new), `tests/test_stats_handler.py` (new) | M |

Per-phase detail files: `phase-5a-repository.md` … `phase-5d-tests.md` in this directory.

## Feasibility

- **Reuse check:**
  - Aggregation query: **NEW** `get_adherence_stats` in `repository.py`. Uses SQL-side `func.count()` +
    `GROUP BY Medication.id, DoseLog.status` — one round trip returning exactly the needed shape (no
    over-fetch of full `DoseLog` rows). `func` is the only new import on the existing `sqlalchemy`
    import line; `select` / `AsyncSession` / `datetime` are already imported. **Rationale for SQL-side
    over Python-side counting:** it returns the per-med/per-status tally directly and keeps the handler
    free of counting logic; the dataset is tiny (personal use) so this is about *shape clarity*, not
    optimization. (This is the first `GROUP BY` in the repo — a deliberate, isolated addition; the
    existing ORM-object loaders are untouched.)
  - Result dataclasses: **NEW** `MedicationAdherence` + `AdherenceStats`, **mirroring** the existing
    `MedicationSpec` dataclass-in-`repository.py` precedent (keeps the pydantic/ORM shapes out of the
    handler; the handler imports plain dataclasses).
  - Command handler: **NEW** `stats`, **mirroring** `start.py`'s `CommandHandler` shape
    (`update.effective_chat.id → get_or_create_user → AsyncSessionLocal → reply_text`). No outer
    try/except wrapper (matches `start.py`; a command has no callback spinner to clear, and PTB's
    default error handler catches escapes) — KISS.
  - User resolution: **REUSE** `get_or_create_user` (a `/stats` from a never-`/start`-ed chat creates
    the row then replies "no data yet" — robust, same idiom as `start.py`).
  - Session / lifecycle: **REUSE** `AsyncSessionLocal`. No Bot handle, no scheduler, no new lifecycle.
  - Tests: **REUSE** `conftest.py`'s temp-file-SQLite `session` fixture, `_SessionLocalStub` from
    `tests.test_prescription_handler`, and the `MagicMock`-update / `AsyncMock`-reply style.
- **Complexity:** simple. Pure read path; no new dependency, no schema, no scheduler/Bot surface, no
  forgeable-id security surface. The only genuinely thoughtful bits are the window boundary math (R1)
  and the user-scope isolation (R2) — both covered by explicit tests.
- **Migration:** **none** — reads existing `dose_logs`; no column added.

## Dependencies

- **Blocked by:** Phase 4 (which WRITES the `taken`/`missed` `DoseLog` rows this phase reads) —
  **COMPLETE**. D1 confirmed as A.
- **Blocks:** nothing — this is the last planned phase.
- **Internal ordering (critical path):** `5a → 5b → (5c ∥ 5d)`.
  - 5a (repo query + dataclasses) blocks 5b (handler imports `AdherenceStats` + `get_adherence_stats`)
    and 5d (repo tests import them).
  - 5b (handler) blocks 5c (wiring registers `stats`) and 5d (handler tests import `stats` +
    `_window_bounds` + `_format_stats`).
  - 5c (main wiring) and 5d (tests) are **parallel-safe** (disjoint files, both depend only on the
    5a/5b surfaces).
- **File ownership is disjoint** — no two sub-phases edit the same file.

## Integration contract (pin before 5b/5c/5d)

```python
# bot/db/repository.py  — additive read layer (5a)
@dataclass
class MedicationAdherence:            # one med's resolved-dose tally over the window
    name: str; taken: int; missed: int
@dataclass
class AdherenceStats:                 # per_medication == [] means "no data yet"
    per_medication: list[MedicationAdherence]     # only meds with >=1 taken/missed log, ordered by name
async def get_adherence_stats(
    session: AsyncSession, user_id: int, window_start: datetime, window_end: datetime
) -> AdherenceStats: ...
#   counts status IN ('taken','missed') only; scheduled_at in [window_start, window_end);
#   scoped to Medication.user_id == user_id (R2); GROUP BY Medication.id, DoseLog.status.

# bot/handlers/stats.py  — command handler + pure helpers (5b)
_DEFAULT_DAYS = 7; _MONTH_DAYS = 30; _MONTH_ARG = "month"
_USAGE = "Usage: /stats (last 7 days) or /stats month (last 30 days)."
def _window_bounds(days: int, today: date) -> tuple[datetime, datetime]: ...   # half-open [start, end)
def _percent(taken: int, missed: int) -> str: ...                              # "86%" (caller ensures denom>0)
def _format_stats(stats: AdherenceStats, days: int) -> str: ...                # header + overall + per-med, or "no data yet"
async def stats(update, context) -> None: ...                                  # registered as CommandHandler("stats")

# bot/main.py  — one registration line (5c)
application.add_handler(CommandHandler("stats", stats))
```

## Data flow (traced source → sink)

**Read path:** user sends `/stats` (optionally `/stats month`) → PTB routes to `stats(update,
context)` → **arg parse** (`context.args`: empty → `days=7`; `["month", ...]` case-insensitive →
`days=30`; any other first token → reply `_USAGE` and **return**, no DB touch) → **window compute**
`_window_bounds(days, date.today())` = `[combine(today-(days-1), 00:00), combine(today+1, 00:00))`
(naive local, half-open) → open `AsyncSessionLocal` → `get_or_create_user(session,
update.effective_chat.id)` → `get_adherence_stats(session, user.id, window_start, window_end)` runs
one `SELECT Medication.id, Medication.name, DoseLog.status, COUNT(*) … JOIN DoseTime JOIN DoseLog WHERE
Medication.user_id = :uid AND scheduled_at >= :start AND scheduled_at < :end AND status IN
('taken','missed') GROUP BY Medication.id, DoseLog.status ORDER BY Medication.name` → rows folded into
`{med_id → MedicationAdherence(name, taken, missed)}` → `AdherenceStats(per_medication=[…])` →
`_format_stats(adherence, days)` sums per-med counts for the overall line and renders each med (or
returns the **"no data yet"** message when `per_medication == []`) → `update.message.reply_text(text)`.

No write occurs anywhere on this path; `DoseLog.status` is only ever read.

## Risk Assessment

| # | Risk | Likelihood (1-5) | Impact (1-5) | Score | Mitigation |
|---|------|-----------------|--------------|-------|------------|
| **R2** | **Cross-user data leak** — a query not scoped to the caller's `user_id` would tally (and reveal) another user's adherence, a health-privacy breach. | 2 | 5 | **10** | `get_adherence_stats` hard-filters `Medication.user_id == user_id`; the handler derives `user_id` from `update.effective_chat.id` (never a request-supplied id). 5d asserts a two-user isolation test: user B's logs never appear in user A's stats. **Mandatory** (the scope predicate is the access boundary). |
| R1 | **Window boundary off-by-one** — inclusive/exclusive confusion drops or double-counts doses at the day edges (esp. a dose scheduled exactly at midnight or "today 23:59"). | 3 | 3 | 9 | Half-open `[start, end)` with `end = midnight after today`; boundary math isolated in the pure `_window_bounds(days, today)` helper. 5d tests rows at `start` (in), just before `start` (out), late-today (in), and at `end` (out) for both 7-day and 30-day windows. |
| R3 | **Divide-by-zero** when the window has no resolved doses (brand-new user, or only pending/skipped) → crash instead of a message. | 2 | 4 | 8 | `_format_stats` branches to "no data yet" when `per_medication == []` **before** any division; every listed med has ≥1 resolved log so per-med and overall denominators are always > 0. 5d covers the empty-window and only-pending cases. |
| R4 | **Naive-clock / tz mismatch** — computing "today" in a different clock than `scheduled_at` was written in shifts near-midnight doses into the wrong window. | 2 | 2 | 4 | `date.today()` (naive local) matches Phase-4b `create_dose_log`'s naive `datetime.now()`. No tz conversion. Documented as resolved-by-convention. |
| R5 | **`is_active` scope wrong (D1)** — a discarded med's history unexpectedly present (or a recently-discarded med's real adherence silently missing). | 2 | 3 | 6 | Gated on **D1**. Plan built for D1 = A (ignore `is_active`, historically accurate); Option B is a one-line WHERE delta noted in 5a with its own 5d regression test. |
| R6 | **`pending`/`skipped` accidentally counted** → inflated denominator, understated %. | 2 | 3 | 6 | Query WHERE `status IN ('taken','missed')`; 5d seeds `pending` + `skipped` rows and asserts they change neither the counts nor the medication set. |
| R7 | **Two medications with the same `name` merged** if grouped by name → wrong per-med tally. | 2 | 2 | 4 | `GROUP BY Medication.id` (not name); `name` is carried for display. 5d seeds two same-named meds and asserts two distinct breakdown rows. |
| R8 | **Silent wrong-window** if an unrecognized arg defaulted to 7 days. | 1 | 2 | 2 | Resolved-by-convention: unrecognized arg → `_USAGE` hint + return (no silent default). 5d asserts `/stats week` replies the hint and runs no query. |

**No score ≥ 15.** R2 (cross-user leak, 10) and R1 (boundary, 9) carry mandatory mitigations
(user-scope predicate + isolation test; half-open window + boundary tests). All mitigations are
design-level (WHERE predicates + a pure helper) verified by 5d — none is deferred.

## Backwards compatibility

- **Purely additive:** two new dataclasses + one read function in `repository.py`; one handler body
  replacing a stub docstring; one import + one registration line in `main.py`; two new test files.
- **No existing code is modified** other than the additive `main.py` line and the previously-stub
  `stats.py`. `repository.py`'s existing functions, `confirm.py`, `notifier.py`,
  `scheduler_service.py`, `start.py`, `prescription.py` are untouched.
- **No existing test changes** — unlike Phase 4 (whose R6 inverted two Phase-3 tests), Phase 5 touches
  no prior test file; the whole existing suite must stay green unchanged.
- **Schema/migration:** **none** — reads existing `dose_logs`.
- **Integration switch:** removing the one `main.py` line (and its import) fully disables `/stats`
  (unknown command → PTB no-op); nothing else references the new surface.

## Rollback plan

| Phase | Rollback |
|-------|----------|
| 5a | Delete `get_adherence_stats` + the two dataclasses + the `func` addition to the `sqlalchemy` import. Existing functions + all prior tests unaffected (nothing imports them until 5b/5d). |
| 5b | Restore `stats.py` to its stub docstring. `main.py` (5c) imports `stats`, so roll 5b back together with 5c. |
| 5c | Remove the `CommandHandler("stats", stats)` line + the `from bot.handlers.stats import stats` import. `/stats` becomes an unhandled command (harmless no-op). |
| 5d | Delete `tests/test_stats_repository.py` + `tests/test_stats_handler.py`. |

## Timeline

| Phase | Effort | Notes |
|-------|--------|-------|
| 5a Repository query + dataclasses | S | No blocker (additive). Blocks 5b + 5d. Gated by D1 (A = built; B = +1 WHERE predicate). |
| 5b `/stats` handler | M | Blocked by 5a (imports `AdherenceStats` + `get_adherence_stats`). Blocks 5c + 5d. |
| 5c Main wiring | S | Blocked by 5b (imports `stats`). Parallel-safe with 5d. |
| 5d Tests | M | Blocked by 5a + 5b. Parallel-safe with 5c. Repo isolation/boundary/pending tests + handler arg/window/format/no-data tests. |
| **Total** | **~S–M** | **Critical path: 5a → 5b → 5d (5c ∥ 5d).** |

---

## Behavioral checklist (verified for this plan)

- [x] Data flow traced end-to-end (arg parse → window → user-scoped aggregation → format → reply);
  no write path exists (read-only against `DoseLog`).
- [x] Dependency graph explicit; critical path `5a → 5b → 5d` and the `5c ∥ 5d` parallel pair labeled.
- [x] Risk assessment scored; no score ≥ 15; the two notable risks (R2 cross-user leak 10, R1 boundary
  9) have mandatory design-level mitigations verified by 5d.
- [x] Backwards compat: purely additive; **no migration**, **no existing-test changes**; integration
  switch is the single `main.py` line.
- [x] Test matrix: 5d enumerates repo (isolation, boundary in/out, pending+skipped excluded, same-name
  meds, empty window, mixed counts) and handler (`""`→7d, `"month"`→30d, case-insensitive,
  unrecognized→hint, no-data reply, `_window_bounds` + `_format_stats` + `_percent` units) — each a
  pytest assertion.
- [x] Rollback per sub-phase documented (5b/5c co-dependency called out).
- [x] File ownership disjoint (`repository.py` / `stats.py` / `main.py` / two new test files).
- [x] Success criteria objective: `pytest tests/ -v` green including the two new suites, with every
  prior suite unchanged.
- [x] Open decision surfaced (D1, `is_active` window scope) — **not** silently resolved; flagged as
  blocking cook-readiness with its user-facing cost stated. The arg-fallback, tz/wall-clock, half-open
  window, per-med filter, ownership-not-needed, percent, and language calls are resolved-by-convention
  with honest non-blocking notes.

## Deferred concerns (deliberately out of scope, not silently omitted)

- **Historical trends / per-day or per-week charts, graphs, streaks, export** — YAGNI; the fixed scope
  is a single trailing-window snapshot.
- **Localization of the English UI labels** — the bot already mixes a Vietnamese reminder prefix with
  English UI; a translation table is a separate, non-blocking follow-up.
- **Multi-user / admin aggregation** — out of scope; `/stats` is strictly self-service per chat.

## Cook handoff

`/t1k:cook C:\Users\Admin\Desktop\tele\plans\phase-5-stats\plan.md`

> D1 confirmed as A — plan is ready to cook as written. Branch `feature/phase-5-stats` already created
> (currently checked out, off `master`).
