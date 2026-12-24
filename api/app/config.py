from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, prefix ``SF_``. Nothing secret has a usable default."""

    model_config = SettingsConfigDict(env_prefix="SF_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://syntforge_app@localhost/syntforge"
    public_origin: str = "http://localhost:4200"
    cookie_secure: bool = True
    session_days: int = 14
    storage_dir: Path = Path("/var/lib/syntforge")
    s3_bucket: str = ""
    s3_prefix: str = "packages/"
    anthropic_api_key: SecretStr = SecretStr("")
    allow_signup: bool = True
    # Safeguards for whoever pays for the server, per team and calendar month. 0 means no limit.
    monthly_builds: int = Field(default=0, ge=0)
    monthly_ai_usd: float = Field(default=10, ge=0)
    job_timeout_s: int = 1500
    web_dir: Path | None = None


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()
