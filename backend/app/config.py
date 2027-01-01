from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # database
    postgres_user: str
    postgres_password: str
    postgres_db: str
    postgres_host: str = "postgres"
    postgres_port: int = 5432

    # auth
    jwt_secret_key: str
    jwt_access_token_expire_minutes: int = 60
    authorized_users: str = ""
    cookie_secure: bool = False
    frontend_base_url: str = ""
    public_base_url: str = ""
    mcp_public_base_url: str = ""

    app_host: str = "0.0.0.0"
    app_port: int = 8000

    # cors
    cors_origins: str = "http://localhost:3000,http://localhost:5173"

    # secrets at rest (Fernet; required to store OpenRouter/Investec credentials)
    encryption_key: str = ""

    # google sheets / gcs (optional)
    gcp_service_account_credentials: str = ""
    google_spreadsheet_id: str | None = None
    google_fx_range: str = "BudgetHQ_FX!A2:B"
    investments_fx_base_currency: str = "ZAR"
    investments_fx_cache_seconds: int = 900
    gcs_payslips_bucket_name: str | None = None

    # "log_only" lists the re-issued Investec rows sync would merge; "apply" merges them
    investec_sync_merge_mode: Literal["log_only", "apply"] = "log_only"

    # logging (optional)
    log_dir: str | None = None
    log_format: str = ""
    request_logging: str = ""

    @field_validator("investments_fx_cache_seconds", mode="before")
    @classmethod
    def _fx_cache_seconds_fallback(cls, value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return 900

    @property
    def database_url(self) -> str:
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def authorized_users_list(self) -> list[str]:
        return [u.strip() for u in self.authorized_users.split(",") if u.strip()]

    @property
    def mcp_oauth_base_url(self) -> str:
        """Public origin of the MCP process, with no trailing path."""
        if self.mcp_public_base_url.strip():
            return self.mcp_public_base_url.strip().rstrip("/")
        return "https://budgethq.andrewallkin.com"


@lru_cache
def get_settings() -> Settings:
    return Settings()
