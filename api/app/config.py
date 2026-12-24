from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment, prefix ``SF_``. Nothing secret has a usable default."""

    model_config = SettingsConfigDict(env_prefix="SF_", env_file=".env", extra="ignore", populate_by_name=True)

    database_url: str = "postgresql+psycopg://syntforge_app@localhost/syntforge"
    public_origin: str = "http://localhost:4200"
    app_url: str = ""  # the page people open, if another site embeds the app; everything else here then redirects to it
    cookie_path: str = "/"
    cookie_secure: bool = True
    session_days: int = 14
    storage_dir: Path = Path("/var/lib/syntforge")
    s3_bucket: str = ""
    s3_prefix: str = "packages/"
    vercel_blob: bool = False  # keep packages in a private Vercel Blob store
    anthropic_api_key: SecretStr = Field(SecretStr(""), validation_alias=AliasChoices("SF_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"))
    operator: str = ""  # who runs this server, named where people ask for an account
    allow_signup: bool = True
    # New accounts keep guest limits until someone approves them by email, which needs the mail endpoint.
    require_approval: bool = False
    mail_url: str = ""
    mail_token: SecretStr = SecretStr("")
    # Guests use the app without an account. Their limits count per network address and calendar day (UTC).
    allow_guests: bool = False
    guest_daily_ai_usd: float = Field(default=10, ge=0)
    guest_daily_builds: int = Field(default=5, ge=0)
    # Safeguards for whoever pays for the server, per team. 0 means no limit.
    daily_ai_usd: float = Field(default=0, ge=0)
    monthly_builds: int = Field(default=0, ge=0)
    monthly_ai_usd: float = Field(default=10, ge=0)
    monthly_ai_usd_server: float = Field(default=0, ge=0)  # everyone together, guests included
    # Start a Vercel Sandbox from this image for each build instead of relying on a running worker.
    sandbox_image: str = ""
    sandbox_region: str = ""
    sandbox_vcpus: int = 2
    job_timeout_s: int = 1500
    web_dir: Path | None = None

    @property
    def home(self) -> str:
        return self.app_url or f"{self.public_origin.rstrip('/')}/"


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
