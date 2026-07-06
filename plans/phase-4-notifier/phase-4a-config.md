# Phase 4a — Config

**Effort:** S · **Blocked by:** none · **Blocks:** 4e (reads the grace setting) · **Parallel-safe with:** 4b

Add the missed-dose grace-period setting. No new dependency — APScheduler + python-telegram-bot are
already pinned in `requirements.txt` (Phase 0/3); `requirements.txt` is **not** touched.

## Files owned

- `bot/config.py` (add one setting)
- `.env.example` (add one documented, optional var)

## Steps

1. **`bot/config.py`** — add one setting to `Settings`, keeping the existing UPPER_SNAKE +
   typed-default style (no reformatting of other lines):
   ```python
   MISSED_DOSE_GRACE_MINUTES: int = 60   # auto-mark a still-pending DoseLog 'missed' this many minutes after firing
   ```
   - Default `60` matches Phase 3's D2 working assumption. `.env`-overridable (the model already sets
     `extra="ignore"`, so an unknown env var never breaks; the default makes it optional).

2. **`.env.example`** — add a commented, optional line (placeholder style, no real value):
   ```
   # MISSED_DOSE_GRACE_MINUTES=60   # minutes after a reminder before a still-pending dose is auto-marked missed
   ```
   Do not touch existing vars.

## Verification

```bash
python -c "from bot.config import settings; print(settings.MISSED_DOSE_GRACE_MINUTES)"   # -> 60
```

Pass: prints `60` (or the `.env` override).

## Rollback

Revert the added `config.py` line + the `.env.example` line. Nothing reads the setting until 4e.
