"""Environment-driven backend configuration with safe local defaults."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def load_dotenv_file(path: str | Path | None = None) -> int:
    """Load KEY=VALUE entries from a local .env file without overriding existing os.environ keys."""
    env_path = Path(path) if path else Path(__file__).resolve().parents[2] / ".env"
    if not env_path.is_file():
        return 0
    loaded = 0
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    value = int(raw)
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _csv(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    # Storage
    db_path: str = ".faultlens/workspace.sqlite3"
    database_url: str = ""

    # Queue / Worker
    redis_url: str = ""
    redis_queue_key: str = "faultlens:investigations"
    redis_dlq_key: str = "faultlens:investigations:dlq"
    run_embedded_worker: bool = True
    outbox_poll_interval_s: float = 0.5
    outbox_max_attempts: int = 5
    worker_concurrency: int = 1

    # Auth & Network Security
    auth_mode: str = "local"  # "local" or "required"
    jwt_secret: str = field(default_factory=lambda: secrets.token_hex(32))
    jwt_ttl_s: int = 3600 * 12
    loopback_only: bool = True
    allowed_origins: list[str] = field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ]
    )
    cors_origins: list[str] = field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    allowed_hosts: list[str] = field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )
    allow_registration: bool = True
    open_registration: bool = False

    # Runner & Limits
    runner_mode: str = "local"
    max_concurrent_checkouts: int = 2
    max_patch_bytes: int = 64 * 1024
    max_evidence_items: int = 100
    max_investigation_attempts: int = 2
    investigation_timeout_s: int = 60

    # Optional LLM provider
    model_key: str = ""
    model_name: str = ""
    model_url: str = "https://api.openai.com/v1/chat/completions"
    model_timeout_s: float = 12.0

    # External Telemetry Connectors
    loki_url: str = ""
    jaeger_url: str = ""
    telemetry_timeout_s: float = 5.0

    # GitHub Integration
    github_webhook_secret: str = ""
    github_token: str = ""
    allowed_repos: list[str] = field(default_factory=list)

    # Observability
    metrics_enabled: bool = True
    log_json: bool = False
    rate_limit_per_min: int = 60
    retention_days: int = 30

    # Password Reset / Optional SMTP Delivery
    reset_token_ttl_s: int = 1800
    expose_reset_token: bool = False
    frontend_url: str = "http://127.0.0.1:3000"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True
    resend_api_key: str = ""

    @property
    def db_backend(self) -> str:
        url = self.database_url.strip().lower()
        if url.startswith(("postgres://", "postgresql://")):
            return "postgres"
        return "sqlite"

    @property
    def queue_backend(self) -> str:
        return "redis" if self.redis_url.strip() else "memory"

    @property
    def model_configured(self) -> bool:
        return bool(self.model_key and self.model_name)

    @property
    def telemetry_backends(self) -> list[str]:
        backends = ["local"]
        if self.loki_url:
            backends.append("loki")
        if self.jaeger_url:
            backends.append("jaeger")
        return backends

    @classmethod
    def from_env(
        cls,
        *,
        db_path: str | None = None,
        runner_mode: str | None = None,
    ) -> Settings:
        load_dotenv_file()
        auth_mode = os.getenv("FAULTLENS_AUTH_MODE", "local").strip().lower()
        if auth_mode not in {"local", "required"}:
            raise ValueError("FAULTLENS_AUTH_MODE must be 'local' or 'required'")

        jwt_secret = os.getenv("FAULTLENS_JWT_SECRET", "").strip()
        if not jwt_secret:
            if auth_mode == "required":
                raise ValueError("FAULTLENS_JWT_SECRET is required when FAULTLENS_AUTH_MODE=required")
            jwt_secret = secrets.token_hex(32)

        cors_origins = _csv(
            "FAULTLENS_CORS_ORIGINS",
            ["http://localhost:3000", "http://127.0.0.1:3000"],
        )
        allowed_origins = _csv(
            "FAULTLENS_ALLOWED_ORIGINS",
            [*cors_origins, "http://127.0.0.1:8000", "http://localhost:8000"],
        )
        default_loopback = auth_mode == "local"
        return cls(
            db_path=db_path or os.getenv("FAULTLENS_DB", ".faultlens/workspace.sqlite3"),
            database_url=os.getenv("FAULTLENS_DATABASE_URL", "").strip(),
            redis_url=os.getenv("FAULTLENS_REDIS_URL", "").strip(),
            redis_queue_key=os.getenv("FAULTLENS_REDIS_QUEUE_KEY", "faultlens:investigations"),
            redis_dlq_key=os.getenv("FAULTLENS_REDIS_DLQ_KEY", "faultlens:investigations:dlq"),
            run_embedded_worker=_bool("FAULTLENS_EMBEDDED_WORKER", True),
            outbox_poll_interval_s=float(os.getenv("FAULTLENS_OUTBOX_POLL_INTERVAL_S", "0.5")),
            outbox_max_attempts=_int("FAULTLENS_OUTBOX_MAX_ATTEMPTS", 5),
            worker_concurrency=_int("FAULTLENS_WORKER_CONCURRENCY", 1),
            auth_mode=auth_mode,
            jwt_secret=jwt_secret,
            jwt_ttl_s=_int("FAULTLENS_JWT_TTL_S", 3600 * 12, minimum=60),
            loopback_only=_bool("FAULTLENS_LOOPBACK_ONLY", default_loopback),
            allowed_origins=allowed_origins,
            cors_origins=cors_origins,
            allowed_hosts=_csv(
                "FAULTLENS_ALLOWED_HOSTS",
                ["localhost", "127.0.0.1", "testserver"],
            ),
            allow_registration=_bool("FAULTLENS_ALLOW_REGISTRATION", True),
            open_registration=_bool("FAULTLENS_OPEN_REGISTRATION", False),
            runner_mode=runner_mode or os.getenv("FAULTLENS_RUNNER", "local"),
            max_concurrent_checkouts=_int("FAULTLENS_MAX_CONCURRENT_CHECKOUTS", 2),
            max_patch_bytes=_int("FAULTLENS_MAX_PATCH_BYTES", 64 * 1024, minimum=256),
            max_evidence_items=_int("FAULTLENS_MAX_EVIDENCE_ITEMS", 100),
            max_investigation_attempts=_int("FAULTLENS_MAX_ATTEMPTS", 2),
            investigation_timeout_s=_int("FAULTLENS_INVESTIGATION_TIMEOUT_S", 60, minimum=5),
            model_key=os.getenv("FAULTLENS_MODEL_KEY", "").strip(),
            model_name=os.getenv("FAULTLENS_MODEL", "").strip(),
            model_url=os.getenv(
                "FAULTLENS_MODEL_URL",
                "https://api.openai.com/v1/chat/completions",
            ).strip(),
            model_timeout_s=float(os.getenv("FAULTLENS_MODEL_TIMEOUT_S", "12.0")),
            loki_url=os.getenv("FAULTLENS_LOKI_URL", "").strip().rstrip("/"),
            jaeger_url=os.getenv("FAULTLENS_JAEGER_URL", "").strip().rstrip("/"),
            telemetry_timeout_s=float(os.getenv("FAULTLENS_TELEMETRY_TIMEOUT_S", "5.0")),
            github_webhook_secret=os.getenv("FAULTLENS_GITHUB_WEBHOOK_SECRET", "").strip(),
            github_token=os.getenv("FAULTLENS_GITHUB_TOKEN", "").strip(),
            allowed_repos=_csv("FAULTLENS_ALLOWED_REPOS", []),
            metrics_enabled=_bool("FAULTLENS_METRICS_ENABLED", True),
            log_json=_bool("FAULTLENS_LOG_JSON", False),
            rate_limit_per_min=_int("FAULTLENS_RATE_LIMIT_PER_MIN", 60, minimum=1),
            retention_days=_int("FAULTLENS_RETENTION_DAYS", 30, minimum=1),
            reset_token_ttl_s=_int("FAULTLENS_RESET_TOKEN_TTL_S", 1800, minimum=60),
            expose_reset_token=_bool("FAULTLENS_EXPOSE_RESET_TOKEN", False),
            frontend_url=os.getenv("FAULTLENS_FRONTEND_URL", "http://127.0.0.1:3000").strip().rstrip("/"),
            smtp_host=os.getenv("FAULTLENS_SMTP_HOST", "").strip(),
            smtp_port=_int("FAULTLENS_SMTP_PORT", 587, minimum=1),
            smtp_user=os.getenv("FAULTLENS_SMTP_USER", "").strip(),
            smtp_password=os.getenv("FAULTLENS_SMTP_PASSWORD", ""),
            smtp_from=os.getenv("FAULTLENS_SMTP_FROM", "").strip(),
            smtp_use_tls=_bool("FAULTLENS_SMTP_USE_TLS", True),
            resend_api_key=os.getenv("FAULTLENS_RESEND_API_KEY", "").strip(),
        )

