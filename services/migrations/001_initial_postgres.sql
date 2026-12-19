-- FaultLens PostgreSQL schema (001_initial_postgres.sql)
-- Matches the production data model in docs/ARCHITECTURE.md.

CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL
);

INSERT INTO tenants (id, name, slug, created_at)
VALUES ('default', 'Default Workspace', 'default', '2026-01-01T00:00:00.000Z')
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenants(id),
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'reviewer', 'viewer')),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_tenant ON users(tenant_id);

CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenants(id),
    user_id TEXT REFERENCES users(id),
    name TEXT NOT NULL,
    prefix TEXT NOT NULL,
    key_hash TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'reviewer', 'viewer')),
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id);

CREATE TABLE IF NOT EXISTS incidents (
    seq BIGSERIAL PRIMARY KEY,
    id TEXT UNIQUE NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    fingerprint TEXT,
    environment TEXT NOT NULL DEFAULT 'lab',
    service TEXT NOT NULL DEFAULT 'payment',
    severity TEXT NOT NULL DEFAULT 'high',
    status TEXT NOT NULL DEFAULT 'detected',
    item TEXT NOT NULL,
    scenario TEXT,
    observed TEXT,
    repository_owner TEXT,
    repository_name TEXT,
    commit_sha TEXT,
    first_seen TEXT,
    last_seen TEXT,
    occurrences INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_incidents_tenant_seq ON incidents(tenant_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_incidents_fingerprint ON incidents(tenant_id, fingerprint);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    incident TEXT NOT NULL REFERENCES incidents(id),
    tenant_id TEXT NOT NULL DEFAULT 'default',
    repository_revision TEXT,
    workflow_version TEXT,
    status TEXT,
    state TEXT NOT NULL,
    report TEXT,
    patch TEXT UNIQUE,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT,
    attempt INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    error_class TEXT,
    retryable INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_runs_incident ON runs(incident);
CREATE INDEX IF NOT EXISTS idx_runs_pending ON runs(report) WHERE report IS NULL;

CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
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
CREATE INDEX IF NOT EXISTS idx_evidence_run ON evidence(run_id);

CREATE TABLE IF NOT EXISTS hypotheses (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    tenant_id TEXT NOT NULL DEFAULT 'default',
    claim TEXT NOT NULL,
    rank INTEGER NOT NULL,
    confidence DOUBLE PRECISION NOT NULL,
    status TEXT NOT NULL,
    supporting_ids TEXT NOT NULL,
    counter_ids TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hypotheses_run ON hypotheses(run_id);

CREATE TABLE IF NOT EXISTS execution_results (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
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
CREATE INDEX IF NOT EXISTS idx_exec_results_run ON execution_results(run_id);

CREATE TABLE IF NOT EXISTS patches (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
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
CREATE INDEX IF NOT EXISTS idx_patches_run ON patches(run_id);

CREATE TABLE IF NOT EXISTS reviews (
    patch TEXT PRIMARY KEY,
    created TEXT NOT NULL,
    decision TEXT NOT NULL,
    digest TEXT NOT NULL,
    comment TEXT NOT NULL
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
CREATE INDEX IF NOT EXISTS idx_review_events_patch ON review_events(patch_id);

CREATE TABLE IF NOT EXISTS audit_events (
    seq BIGSERIAL PRIMARY KEY,
    id TEXT UNIQUE NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    metadata TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_tenant_seq ON audit_events(tenant_id, seq DESC);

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
CREATE INDEX IF NOT EXISTS idx_outbox_pending ON outbox_events(status, created_at);

CREATE TABLE IF NOT EXISTS requests (
    key TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    fingerprint TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at TEXT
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
CREATE INDEX IF NOT EXISTS idx_tlogs_trace ON telemetry_logs(tenant_id, trace_id);

CREATE TABLE IF NOT EXISTS telemetry_spans (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    trace_id TEXT NOT NULL,
    parent_id TEXT,
    service TEXT NOT NULL,
    name TEXT NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    offset_ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    duration_ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok',
    http_status INTEGER,
    attributes TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tspans_trace ON telemetry_spans(tenant_id, trace_id);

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
    expires_at BIGINT NOT NULL,
    revoked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_revoked_tokens_exp ON revoked_tokens(expires_at);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    token_hash TEXT UNIQUE NOT NULL,
    expires_at BIGINT NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pw_reset_user ON password_reset_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_pw_reset_exp ON password_reset_tokens(expires_at);

