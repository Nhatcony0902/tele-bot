"""Application configuration loaded from environment variables / .env."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the medication reminder bot."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    BOT_TOKEN: str
    ANTHROPIC_API_KEY: str
    DATABASE_URL: str
    DEFAULT_TIMEZONE: str = "Asia/Ho_Chi_Minh"
    VISION_MODEL: str = "claude-sonnet-4-5"  # D1 — verify exact ID at implement time
    JOBS_DATABASE_URL: str = "sqlite:///jobs.sqlite"   # APScheduler SQLAlchemyJobStore — SYNC sqlite, SEPARATE from DATABASE_URL
    MISFIRE_GRACE_TIME_SECONDS: int = 3600             # generous: a late medication reminder is still valuable (not the ~1s default)
    MISSED_DOSE_GRACE_MINUTES: int = 60   # auto-mark a still-pending DoseLog 'missed' this many minutes after firing


settings = Settings()
