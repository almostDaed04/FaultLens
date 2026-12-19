"""Unified SQLite (WAL) and PostgreSQL (psycopg3) database adapter."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SQLITE_SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT,
    name TEXT NOT NULL,
    prefix TEXT NOT NULL,
    key_hash TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS incidents (
    seq INTEGER PRIMARY KEY,
    id TEXT UNIQUE,
    item TEXT,
    scenario TEXT,
    observed TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    incident TEXT REFERENCES incidents(id),
    state TEXT,
    report TEXT,
    patch TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS requests (
    key TEXT PRIMARY KEY,
    fingerprint TEXT,
    result TEXT
);
CREATE TABLE IF NOT EXISTS reviews (
    patch TEXT PRIMARY KEY,
    created TEXT,
    decision TEXT,
    digest TEXT,
    comment TEXT
);
CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    kind TEXT NOT NULL,
    service TEXT NOT NULL,
    trace_id TEXT,
    observed_at TEXT NOT NULL,
    locator TEXT NOT NULL,
    digest TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    why_relevant TEXT
);
CREATE TABLE IF NOT EXISTS hypotheses (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    claim TEXT NOT NULL,
    rank INTEGER NOT NULL,
    confidence REAL NOT NULL,
    status TEXT NOT NULL,
    supporting_ids TEXT NOT NULL,
    counter_ids TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS execution_results (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    phase TEXT NOT NULL,
    command_id TEXT NOT NULL,
    fixture_id TEXT,
    revision TEXT,
    image_digest TEXT,
    exit_code INTEGER,
    passed INTEGER NOT NULL DEFAULT 0,
    matched_expected_failure INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER,
    output TEXT,
    output_digest TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS patches (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    base_sha TEXT NOT NULL,
    unified_diff TEXT NOT NULL,
    diff_digest TEXT NOT NULL,
    changed_paths TEXT NOT NULL,
    rationale TEXT,
    source TEXT,
    status TEXT NOT NULL DEFAULT 'proposed',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_events (
    id TEXT PRIMARY KEY,
    patch_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    incident_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    actor_id TEXT NOT NULL,
    actor_email TEXT,
    decision TEXT NOT NULL,
    diff_digest TEXT NOT NULL,
    comment TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    metadata TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    topic TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    dispatched_at TEXT
);
CREATE TABLE IF NOT EXISTS telemetry_logs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    trace_id TEXT NOT NULL,
    span_id TEXT,
    service TEXT NOT NULL,
    level TEXT NOT NULL,
    event TEXT NOT NULL,
    payload TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS telemetry_spans (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    trace_id TEXT NOT NULL,
    parent_id TEXT,
    service TEXT NOT NULL,
    name TEXT NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    offset_ms REAL NOT NULL DEFAULT 0,
    duration_ms REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok',
    http_status INTEGER,
    attributes TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS repositories (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    owner TEXT NOT NULL,
    name TEXT NOT NULL,
    local_path TEXT NOT NULL,
    default_branch TEXT NOT NULL DEFAULT 'main',
    allowed_paths TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, owner, name)
);
CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL,
    revoked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    expires_at INTEGER NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL
);
"""

# Columns added on top of the legacy MVP SQLite schema so upgrades are lossless.
_SQLITE_MIGRATIONS: list[tuple[str, str, str]] = [
    ("incidents", "tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("incidents", "fingerprint", "TEXT"),
    ("incidents", "environment", "TEXT NOT NULL DEFAULT 'lab'"),
    ("incidents", "service", "TEXT NOT NULL DEFAULT 'payment'"),
    ("incidents", "severity", "TEXT NOT NULL DEFAULT 'high'"),
    ("incidents", "status", "TEXT NOT NULL DEFAULT 'detected'"),
    ("incidents", "repository_owner", "TEXT"),
    ("incidents", "repository_name", "TEXT"),
    ("incidents", "commit_sha", "TEXT"),
    ("incidents", "first_seen", "TEXT"),
    ("incidents", "last_seen", "TEXT"),
    ("incidents", "occurrences", "INTEGER NOT NULL DEFAULT 1"),
    ("runs", "tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("runs", "repository_revision", "TEXT"),
    ("runs", "workflow_version", "TEXT"),
    ("runs", "status", "TEXT"),
    ("runs", "started_at", "TEXT"),
    ("runs", "completed_at", "TEXT"),
    ("runs", "updated_at", "TEXT"),
    ("runs", "attempt", "INTEGER NOT NULL DEFAULT 1"),
    ("runs", "max_attempts", "INTEGER NOT NULL DEFAULT 2"),
    ("runs", "error_class", "TEXT"),
    ("runs", "retryable", "INTEGER NOT NULL DEFAULT 0"),
    ("requests", "tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("requests", "created_at", "TEXT"),
]

_SQLITE_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_incidents_tenant_seq ON incidents(tenant_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_incidents_fingerprint ON incidents(tenant_id, fingerprint);
CREATE INDEX IF NOT EXISTS idx_runs_incident ON runs(incident);
CREATE INDEX IF NOT EXISTS idx_evidence_run ON evidence(run_id);
CREATE INDEX IF NOT EXISTS idx_hypotheses_run ON hypotheses(run_id);
CREATE INDEX IF NOT EXISTS idx_exec_results_run ON execution_results(run_id);
CREATE INDEX IF NOT EXISTS idx_patches_run ON patches(run_id);
CREATE INDEX IF NOT EXISTS idx_review_events_patch ON review_events(patch_id);
CREATE INDEX IF NOT EXISTS idx_audit_tenant_seq ON audit_events(tenant_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_outbox_pending ON outbox_events(status, created_at);
CREATE INDEX IF NOT EXISTS idx_tlogs_trace ON telemetry_logs(tenant_id, trace_id);
CREATE INDEX IF NOT EXISTS idx_tspans_trace ON telemetry_spans(tenant_id, trace_id);
CREATE INDEX IF NOT EXISTS idx_users_tenant ON users(tenant_id);
CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id);
CREATE INDEX IF NOT EXISTS idx_revoked_tokens_exp ON revoked_tokens(expires_at);
CREATE INDEX IF NOT EXISTS idx_pw_reset_user ON password_reset_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_pw_reset_exp ON password_reset_tokens(expires_at);
"""


def _translate_qmarks(sql: str) -> str:
    """Convert sqlite '?' markers into psycopg '%s', respecting escaped '' quotes."""
    out: list[str] = []
    in_single = False
    i = 0
    length = len(sql)
    while i < length:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < length and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PostgresSession:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        cur = self._conn.cursor()
        cur.execute(_translate_qmarks(sql), params)
        return cur

    def executescript(self, script: str) -> None:
        cur = self._conn.cursor()
        cur.execute(script)


class Database:
    """Dual-backend connection wrapper supporting SQLite (default) and PostgreSQL."""

    def __init__(self, path: str | Path | None = None, database_url: str = "") -> None:
        self.database_url = (database_url or "").strip()
        self.backend = (
            "postgres"
            if self.database_url.lower().startswith(("postgres://", "postgresql://"))
            else "sqlite"
        )
        self.path = Path(path or ".faultlens/workspace.sqlite3")
        if self.backend == "sqlite":
            self.path.parent.mkdir(exist_ok=True, parents=True)
            self._init_sqlite()
        else:
            self._init_postgres()

    def _init_sqlite(self) -> None:
        with self.connect(write=True) as db:
            db.executescript(SQLITE_SCHEMA)
            for table, column, coldef in _SQLITE_MIGRATIONS:
                cols = {row[1] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
                if column not in cols:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coldef}")
            db.executescript(_SQLITE_INDEXES)
            db.execute(
                "INSERT OR IGNORE INTO tenants(id, name, slug, created_at) VALUES (?, ?, ?, ?)",
                ("default", "Default Workspace", "default", "2026-01-01T00:00:00.000Z"),
            )

    def _init_postgres(self) -> None:
        migration = (
            Path(__file__).resolve().parents[1] / "migrations" / "001_initial_postgres.sql"
        )
        sql = migration.read_text(encoding="utf-8")
        with self.connect(write=True) as db:
            db.executescript(sql)

    def ping(self) -> bool:
        try:
            with self.connect() as db:
                row = db.execute("SELECT 1").fetchone()
                return bool(row and row[0] == 1)
        except Exception:
            return False

    @contextmanager
    def connect(self, write: bool = False) -> Iterator[Any]:
        if self.backend == "postgres":
            try:
                import psycopg  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL backend requires psycopg. Install services/requirements-prod.txt."
                ) from exc
            conn = psycopg.connect(self.database_url)
            try:
                with conn:
                    yield _PostgresSession(conn)
            finally:
                conn.close()
        else:
            conn = sqlite3.connect(self.path, timeout=15)
            try:
                with conn:
                    conn.execute("PRAGMA foreign_keys=ON")
                    if write:
                        conn.execute("BEGIN IMMEDIATE")
                    yield conn
            finally:
                conn.close()

