from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator


def normalize_database_url(value: str) -> str:
    """Use the installed psycopg 3 driver for standard PostgreSQL URL schemes."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text.startswith("postgres://"):
        text = "postgresql://" + text[len("postgres://"):]
    if text.startswith("postgresql://"):
        return "postgresql+psycopg://" + text[len("postgresql://"):]
    return text


class Settings(BaseSettings):
    app_name: str = "Gomrok Management System"
    app_version: str = "0.6.21"
    app_time_zone: str = "Asia/Tehran"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://gomrok:change-me@localhost:5432/gomrok"
    jwt_secret_key: str = Field(default="CHANGE_THIS_SECRET_BEFORE_DEPLOYMENT_CHANGE_THIS_SECRET", min_length=32)
    jwt_algorithm: str = "HS256"
    # Shared key for encrypted backups. The Docker backup service requires it; in production
    # the in-app backup endpoints refuse to create an unencrypted backup without it.
    backup_encryption_key: str = ""
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    upload_dir: str = "./var/documents"
    export_dir: str = "./var/exports"
    # Shared folder between GOMROK and the accounting app. Every verified export ZIP
    # is copied here with a stable name (<batch_number>.zip) for hand-off import.
    accounting_inbox_dir: str = "./var/accounting_inbox"
    max_upload_bytes: int = 15 * 1024 * 1024
    # Optional ClamAV daemon (clamd) for antivirus scanning of every upload. Empty host
    # skips scanning; when set, uploads fail closed if clamd is unavailable or finds malware.
    clamav_host: str = ""
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 10.0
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
    # Shared Redis store for rate limits across API workers and systems. Empty keeps
    # the PostgreSQL/in-memory fallback (local development and tests).
    redis_url: str = ""
    rate_limit_redis_prefix: str = "gomrok:rate_limit"
    redis_socket_timeout_seconds: float = 1.0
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
    # Keep slow-request ranking queries bounded to this many rows by default.
    slow_request_top_default: int = 20
    # Short in-process cache for expensive report calculations; cleared after every commit.
    report_cache_seconds: int = 15
    # Precomputed report summaries shared by all workers through the system database.
    # Any write clears them; 0 turns the shared summary cache off.
    report_summary_seconds: int = 60
    report_summary_max_bytes: int = 1_000_000
    # Report limits: maximum date span (days) and maximum rows in one report or export.
    report_max_range_days: int = 366
    report_max_rows: int = 50_000
    # Multi-system mode: registry lives in the main database, each extra system has its own database
    # (SQLite file or PostgreSQL database) and its own folder for documents/exports under this directory.
    systems_dir: str = "./var/systems"
    default_system_slug: str = "default"
    default_system_name: str = "سامانه اصلی"
    # Optional admin PostgreSQL URL with CREATEDB permission used when creating a new system database.
    systems_admin_database_url: str = ""
    # Per-worker SQLAlchemy connection pool for PostgreSQL (tune with the worker count).
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    # Start the automatic-backup and export-job loops in this process. Docker turns this off
    # on the API workers and runs the dedicated `worker` service instead.
    run_background_jobs: bool = True

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("database_url", "systems_admin_database_url", mode="before")
    @classmethod
    def _normalize_database_urls(cls, value):
        return normalize_database_url(value)

    @property
    def cors_origin_list(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]


settings = Settings()
