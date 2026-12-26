from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    app_name: str = "Gomrok Management System"
    app_version: str = "0.6.21"
    app_time_zone: str = "Asia/Tehran"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://gomrok:change-me@localhost:5432/gomrok"
    jwt_secret_key: str = Field(default="CHANGE_THIS_SECRET_BEFORE_DEPLOYMENT_CHANGE_THIS_SECRET", min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    upload_dir: str = "./var/documents"
    export_dir: str = "./var/exports"
    # Shared folder between GOMROK and the accounting app. Every verified export ZIP
    # is copied here with a stable name (<batch_number>.zip) for hand-off import.
    accounting_inbox_dir: str = "./var/accounting_inbox"
    max_upload_bytes: int = 15 * 1024 * 1024
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str = "admin"
    bootstrap_admin_name: str = "مدیر سامانه"
    bootstrap_admin_reset: bool = False
    service_log_file: str = "backend.log"
    # When true the API itself writes service_log_file (Docker). The desktop launcher
    # redirects stdout to the file instead, so it leaves this off.
    service_log_to_file: bool = False
    ai_diagnose_url: str = "https://project--b1e6559b-d7f4-444c-b6fc-6bd7bd79c5a4.lovable.app/api/public/gomrok-diagnose"
    ai_diagnose_token: str = ""
    ai_settings_file: str = "ai-settings.json"
    # Single-user edition: one person uses every feature (all roles in one account) on a dedicated
    # local database. The app signs the owner in automatically unless the owner turned the lock on.
    single_user_mode: bool = False
    # Random per-launch secret the desktop shell shares with the page; /auth/local-session needs it.
    local_session_token: str = ""
    # Error monitoring (Sentry). Empty disables it.
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.0
    # Per-client-IP request limit for /api paths, in a one-minute window. 0 disables it.
    rate_limit_per_minute: int = 600
    # Stricter per-client-IP limit for expensive actions (backup, file exports, AI diagnosis).
    # Each heavy route has its own bucket. 0 disables this extra limit.
    heavy_rate_limit_per_minute: int = 10
    # Comma-separated IPs/CIDRs of reverse proxies allowed to name the client in
    # X-Forwarded-For / X-Real-IP. The Docker deployment sets the internal network.
    trusted_proxies: str = ""
    # API requests slower than this are recorded in the error monitor. 0 disables slow-request capture.
    slow_request_ms: int = 1500
    # Short in-process cache for expensive report calculations; cleared after every commit.
    report_cache_seconds: int = 15
    # Multi-system mode: registry lives in the main database, each extra system has its own database
    # (SQLite file or PostgreSQL database) and its own folder for documents/exports under this directory.
    systems_dir: str = "./var/systems"
    default_system_slug: str = "default"
    default_system_name: str = "سامانه اصلی"
    # Optional admin PostgreSQL URL with CREATEDB permission used when creating a new system database.
    systems_admin_database_url: str = ""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]


settings = Settings()
