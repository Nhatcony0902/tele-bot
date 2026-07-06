# Telegram Medication Reminder Bot

A Telegram bot that reads prescriptions from photos, schedules dose reminders around meal times, and tracks adherence. Phase 0 (bootstrap), Phase 1 (vision extraction), Phase 2 (Confirm/Edit/Discard), Phase 3 (APScheduler-backed dose-reminder scheduling), Phase 4 (the notifier: sending the Telegram reminder + "Taken" button + missed-dose detection), and Phase 5 (`/stats`: overall + per-medication adherence % over a trailing 7-day or, via `/stats month`, 30-day window) are implemented.

## Running

Copy `.env.example` to `.env` and fill in `BOT_TOKEN` (from [@BotFather](https://t.me/BotFather)) and `ANTHROPIC_API_KEY`, then install [`uv`](https://astral.sh/uv/) if you don't have it, create the environment and install dependencies with `uv venv --python 3.12 .venv` followed by `.\.venv\Scripts\Activate.ps1` (PowerShell) and `uv pip install -r requirements.txt`, apply database migrations with `alembic upgrade head`, run the test suite with `pytest tests/ -v`, and finally start the bot with `python -m bot.main` (send `/start` to your bot in Telegram to confirm it's live). Scheduled-job state persists to a separate `JOBS_DATABASE_URL` SQLite file (default `sqlite:///jobs.sqlite`), distinct from the app's `DATABASE_URL`.
