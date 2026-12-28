from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ATS_DATASET_URL = "https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: str
    openrouter_model: str = "openai/gpt-6-luna"  # chosen by scripts/benchmark_models.py, see README
    poll_interval_hours: int = 48
    session_idle_minutes: int = 30
    secret_key: str = ""  # reserved; currently unused (sessions are opaque random tokens stored hashed in the DB)
    database_url: str = "sqlite+aiosqlite:///data/lighthouse.db"
    himalayas_api_key: str = ""
    retention_days: int = 90
    lookback_days: int = 60
    ats_dataset_url: str = ATS_DATASET_URL  # empty disables the automatic company-board import
    ats_dataset_refresh_days: int = 30
    fetch_concurrency: int = Field(default=1, ge=1)  # company boards fetched at once; 1 keeps memory lowest


@lru_cache
def get_settings() -> Settings:
    return Settings()
