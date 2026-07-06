# Phase 3a — Dependencies + Config

**Effort:** S · **Blocked by:** none · **Blocks:** 3b (imports `settings`) · **Parallel-safe with:** 3d

## Files owned

- `requirements.txt` (add)
- `bot/config.py` (add settings)
- `.env.example` (add documented vars)

## Steps

1. **`requirements.txt`** — pin APScheduler. **3.x is stable; 4.x is alpha — avoid.**
   ```
   APScheduler>=3.11,<4
   ```
   > No new test dependency: the scheduler tests use the already-present `pytest` +
   > `pytest-asyncio` plus APScheduler's own `MemoryJobStore` (ships with the package).

2. **`bot/config.py`** — add two settings to `Settings`, keeping the existing UPPER_SNAKE +
   typed-default style (no reformatting of other lines):
   ```python
   JOBS_DATABASE_URL: str = "sqlite:///jobs.sqlite"   # APScheduler SQLAlchemyJobStore — SYNC sqlite, SEPARATE from DATABASE_URL
   MISFIRE_GRACE_TIME_SECONDS: int = 3600             # generous: a late medication reminder is still valuable (not the ~1s default)
   ```
   - `JOBS_DATABASE_URL` MUST use a **sync** `sqlite:///` driver (no `+aiosqlite`) — the
     `SQLAlchemyJobStore` is sync-only and must stay entirely separate from the app's async
     `DATABASE_URL` engine in `db/session.py` (plan R5).
   - `extra="ignore"` is already set, so an unknown env var won't break; the defaults make both
     optional.

3. **`.env.example`** — add commented, optional lines (placeholder style, no real value):
   ```
   # JOBS_DATABASE_URL=sqlite:///jobs.sqlite   # APScheduler job store — separate sync SQLite file, NOT the app DATABASE_URL
   # MISFIRE_GRACE_TIME_SECONDS=3600
   ```
   Do not touch existing vars.

### D2=B delta (only if D2 resolves to "reminder + companion stub")

Also add `MISSED_DOSE_GRACE_MINUTES: int = 60` to `Settings` (and a commented `.env.example` line).
Under the recommended **D2=A this setting is deferred to Phase 4** — do not add it.

## Verification

```bash
uv pip install -r requirements.txt          # APScheduler 3.11.x resolves & installs
python -c "from bot.config import settings; print(settings.JOBS_DATABASE_URL, settings.MISFIRE_GRACE_TIME_SECONDS)"
python -c "import apscheduler; print(apscheduler.__version__)"   # 3.11 <= v < 4
```

Pass: install succeeds; prints the sync jobs URL + grace seconds; APScheduler major is 3.

## Rollback

Revert the three files' added lines. Nothing imports APScheduler or the new settings until 3b.
