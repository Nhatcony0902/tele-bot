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


settings = Settings()
