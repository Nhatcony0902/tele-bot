# Telegram Medication Reminder Bot

A Telegram bot that reads prescriptions from photos, schedules dose reminders around meal times, and tracks adherence. This is Phase 0 (bootstrap/scaffold): real `config`/`db` layer, async Alembic migrations, and a working `/start` handler; vision extraction, confirm flow, scheduler, and stats are stubbed for later phases.

## Running

Copy `.env.example` to `.env` and fill in `BOT_TOKEN` (from [@BotFather](https://t.me/BotFather)) and `ANTHROPIC_API_KEY`, then install [`uv`](https://astral.sh/uv/) if you don't have it, create the environment and install dependencies with `uv venv --python 3.12 .venv` followed by `.\.venv\Scripts\Activate.ps1` (PowerShell) and `uv pip install -r requirements.txt`, apply database migrations with `alembic upgrade head`, run the test suite with `pytest tests/test_repository.py -v`, and finally start the bot with `python -m bot.main` (send `/start` to your bot in Telegram to confirm it's live).
