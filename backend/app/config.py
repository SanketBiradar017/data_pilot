from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_name: str = "DataPilot AI"
    app_env: str = "development"
    debug: bool = False
    secret_key: str = "development-only-change-me"
    access_token_minutes: int = 60 * 12

    # PostgreSQL in production (postgresql+psycopg://user:pw@host/db); SQLite for quick local dev.
    database_url: str = f"sqlite:///{(ROOT / 'data' / 'app.db').as_posix()}"
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    upload_directory: Path = ROOT / "data" / "uploads"
    processed_directory: Path = ROOT / "data" / "processed"
    report_directory: Path = ROOT / "storage" / "reports"

    max_upload_mb: int = 100
    max_query_rows: int = 10_000
    query_timeout_seconds: int = 30
    allow_registration: bool = True
    # Existing accounts with these emails are promoted to super_admin at startup (comma-separated).
    super_admin_emails: Annotated[list[str], NoDecode] = []
    usage_log_retention_days: int = 60

    # Optional LLM. Without a key every agent uses deterministic logic.
    llm_provider: str = "none"  # none | anthropic | google
    llm_model: str = ""
    llm_temperature: float = 0.1
    anthropic_api_key: str = ""
    google_api_key: str = ""

    # Master key(s) protecting admin-managed API keys at rest: Fernet keys (`python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`),
    # comma-separated for rotation (first encrypts, all decrypt). Required in production; in development it is derived from SECRET_KEY.
    api_key_encryption_key: str = ""

    # Google Sheets integration (OAuth 2.0 web client from Google Cloud Console). Empty = the integration reports itself as not configured.
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""            # default: <platform public URL>/api/v1/integrations/google/callback
    google_max_rows: int = 200_000
    # Background jobs (refresh, scheduled reports). The loop runs inside the API process; set false to run it elsewhere or in tests.
    # Direct database connections
    db_allow_private_hosts: bool = False       # True lets users connect to hosts on private networks / localhost (self-hosted deployments)
    db_allowed_hosts: str = ""                 # comma-separated hosts or CIDRs that are always allowed (e.g. "10.0.5.0/24,db.internal.corp")
    db_connect_timeout: int = 10
    db_query_timeout: int = 30
    db_query_max_rows: int = 5_000
    db_import_max_rows: int = 500_000
    db_max_connections_per_user: int = 10
    scheduler_enabled: bool = True
    scheduler_tick_seconds: int = 30

    # Secrets stay in the environment (never in the DB / admin UI).
    smtp_password: str = ""
    payment_gateway_secret: str = ""

    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"), env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    @field_validator("cors_origins", "super_admin_emails", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                import json

                return json.loads(v)
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("upload_directory", "processed_directory", "report_directory", mode="after")
    @classmethod
    def _abs_dirs(cls, v: Path) -> Path:
        # "./data/uploads" in .env must mean <project>/data/uploads regardless of where the server is launched
        return v if v.is_absolute() else (ROOT / v).resolve()

    @field_validator("database_url")
    @classmethod
    def _normalize_db(cls, v: str) -> str:
        if v.startswith("postgres://"):
            v = v.replace("postgres://", "postgresql+psycopg://", 1)
        elif v.startswith("postgresql://"):
            v = v.replace("postgresql://", "postgresql+psycopg://", 1)
        if v.startswith("sqlite:///"):
            rel = v[len("sqlite:///"):].replace("\\", "/")
            if rel.startswith("./"):  # relative to the project, not to wherever the server was started
                v = f"sqlite:///{(ROOT / rel[2:]).as_posix()}"
        return v

    def ensure_dirs(self) -> None:
        for p in (self.upload_directory, self.processed_directory, self.report_directory):
            p.mkdir(parents=True, exist_ok=True)

    @property
    def llm_enabled(self) -> bool:
        if self.llm_provider == "anthropic":
            return bool(self.anthropic_api_key)
        if self.llm_provider == "google":
            return bool(self.google_api_key)
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
