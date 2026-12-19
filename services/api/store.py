"""Tenant-scoped persistence layer with transactional outbox, audit trail, and secret redaction."""

from __future__ import annotations

import json
import re
import secrets
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException

from .db import Database
from .lab import FAULTS, digest
from .security import generate_api_key, hash_api_key, hash_password, redact_obj, redact_secrets, verify_password
from .workflow import new_run, now, passed

DEFAULT_TENANT = "default"


def decode(row: Any) -> Any:
    if row is None:
        raise HTTPException(404, "Resource not found")
    return json.loads(row[0])


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or f"tenant-{uuid.uuid4().hex[:8]}"


class Store:
    def __init__(self, path: str | Path | None = None, database_url: str = "") -> None:
        self.db_wrapper = Database(path=path, database_url=database_url)
        self.path = self.db_wrapper.path
        self.backend = self.db_wrapper.backend

    @contextmanager
    def db(self, write: bool = False):
        with self.db_wrapper.connect(write=write) as connection:
            yield connection

    def ping(self) -> bool:
        return self.db_wrapper.ping()

    # ── Audit & Transactional Outbox helpers ──────────────────────────────────

    def _audit(
        self,
        db: Any,
        *,
        tenant_id: str,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        db.execute(
            """INSERT INTO audit_events(id, tenant_id, actor_id, action, resource_type, resource_id, metadata, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                str(uuid.uuid4()),
                tenant_id,
                actor_id,
                action,
                resource_type,
                resource_id,
                json.dumps(redact_obj(metadata or {})),
                now(),
            ),
        )

    def _enqueue_outbox(
        self,
        db: Any,
        *,
        tenant_id: str,
        topic: str,
        payload: dict[str, Any],
    ) -> str:
        event_id = str(uuid.uuid4())
        db.execute(
            """INSERT INTO outbox_events(id, tenant_id, topic, payload, status, attempts, last_error, created_at, dispatched_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (event_id, tenant_id, topic, json.dumps(payload), "pending", 0, None, now(), None),
        )
        return event_id

    # ── Idempotency ───────────────────────────────────────────────────────────

    def once(
        self,
        key: str,
        payload: Any,
        action: Callable[[Any], Any],
        tenant_id: str = DEFAULT_TENANT,
    ) -> tuple[Any, bool]:
        scoped_key = key if tenant_id == DEFAULT_TENANT else f"{tenant_id}:{key}"
        fingerprint = digest(json.dumps(payload, sort_keys=True))
        with self.db(True) as db:
            row = db.execute(
                "SELECT fingerprint, result FROM requests WHERE key=?",
                (scoped_key,),
            ).fetchone()
            if row:
                if row[0] != fingerprint:
                    raise HTTPException(409, "Idempotency key reused with a different request")
                return json.loads(row[1]), False
            result = action(db)
            db.execute(
                "INSERT INTO requests(key, fingerprint, result, tenant_id, created_at) VALUES (?,?,?,?,?)",
                (scoped_key, fingerprint, json.dumps(result), tenant_id, now()),
            )
            return result, True

    # ── Tenants, Users, API Keys ──────────────────────────────────────────────

    def create_user(
        self,
        *,
        email: str,
        password: str,
        tenant_name: str,
        role: str = "reviewer",
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        email_norm = email.strip().lower()
        ts = now()
        with self.db(True) as db:
            if db.execute("SELECT 1 FROM users WHERE email=?", (email_norm,)).fetchone():
                raise HTTPException(409, "Email already registered")
            if tenant_id is None:
                slug = _slugify(tenant_name)
                existing_tenant = db.execute(
                    "SELECT id FROM tenants WHERE slug=?", (slug,)
                ).fetchone()
                if existing_tenant:
                    slug = f"{slug}-{uuid.uuid4().hex[:6]}"
                tenant_id = str(uuid.uuid4())
                db.execute(
                    "INSERT INTO tenants(id, name, slug, created_at) VALUES (?,?,?,?)",
                    (tenant_id, tenant_name.strip(), slug, ts),
                )
            user_id = str(uuid.uuid4())
            db.execute(
                """INSERT INTO users(id, tenant_id, email, password_hash, role, active, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (user_id, tenant_id, email_norm, hash_password(password), role, 1, ts),
            )
            self._audit(
                db,
                tenant_id=tenant_id,
                actor_id=user_id,
                action="user.registered",
                resource_type="user",
                resource_id=user_id,
                metadata={"email": email_norm, "role": role},
            )
            return {
                "id": user_id,
                "tenant_id": tenant_id,
                "email": email_norm,
                "role": role,
                "created_at": ts,
            }

    def authenticate_user(self, email: str, password: str) -> dict[str, Any] | None:
        email_norm = email.strip().lower()
        with self.db() as db:
            row = db.execute(
                "SELECT id, tenant_id, email, password_hash, role, active FROM users WHERE email=?",
                (email_norm,),
            ).fetchone()
            if not row or not row[5] or not verify_password(password, row[3]):
                return None
            return {
                "id": row[0],
                "tenant_id": row[1],
                "email": row[2],
                "role": row[4],
            }

    def has_any_users(self) -> bool:
        with self.db() as db:
            row = db.execute("SELECT COUNT(*) FROM users").fetchone()
            return bool(row and row[0] > 0)

    def create_password_reset_token(
        self,
        email: str,
        *,
        ttl_s: int = 1800,
        now_epoch: int | None = None,
    ) -> tuple[str, str] | None:
        """Create a hashed single-use reset token for an active user. Returns (email, token) or None."""
        email_norm = email.strip().lower()
        epoch = now_epoch if now_epoch is not None else int(time.time())
        ts = now()
        with self.db(True) as db:
            row = db.execute(
                "SELECT id, tenant_id, email, active FROM users WHERE email=?",
                (email_norm,),
            ).fetchone()
            if not row or not row[3]:
                return None
            user_id, tenant_id, user_email = row[0], row[1], row[2]
            # Invalidate previous unused reset tokens for this user before issuing a new one.
            db.execute(
                "UPDATE password_reset_tokens SET used_at=? WHERE user_id=? AND used_at IS NULL",
                (ts, user_id),
            )
            raw_token = secrets.token_urlsafe(32)
            token_hash = hash_api_key(raw_token)
            db.execute(
                """INSERT INTO password_reset_tokens(id, user_id, token_hash, expires_at, used_at, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (str(uuid.uuid4()), user_id, token_hash, epoch + ttl_s, None, ts),
            )
            self._audit(
                db,
                tenant_id=tenant_id,
                actor_id=user_id,
                action="user.password_reset_requested",
                resource_type="user",
                resource_id=user_id,
                metadata={"email": user_email},
            )
            return user_email, raw_token

    def reset_password_with_token(
        self,
        token: str,
        new_password: str,
        *,
        now_epoch: int | None = None,
    ) -> dict[str, Any]:
        """Validate a single-use reset token and replace the user's password hash."""
        epoch = now_epoch if now_epoch is not None else int(time.time())
        token_hash = hash_api_key(token.strip())
        ts = now()
        with self.db(True) as db:
            row = db.execute(
                """SELECT p.id, p.user_id, p.expires_at, p.used_at, u.tenant_id, u.active
                   FROM password_reset_tokens p JOIN users u ON p.user_id=u.id
                   WHERE p.token_hash=?""",
                (token_hash,),
            ).fetchone()
            if not row:
                raise HTTPException(400, "Invalid or expired reset token")
            reset_id, user_id, expires_at, used_at, tenant_id, active = row
            if used_at is not None or int(expires_at) <= epoch or not active:
                raise HTTPException(400, "Invalid or expired reset token")
            db.execute(
                "UPDATE users SET password_hash=? WHERE id=?",
                (hash_password(new_password), user_id),
            )
            db.execute(
                "UPDATE password_reset_tokens SET used_at=? WHERE user_id=? AND used_at IS NULL",
                (ts, user_id),
            )
            self._audit(
                db,
                tenant_id=tenant_id,
                actor_id=user_id,
                action="user.password_reset_completed",
                resource_type="user",
                resource_id=user_id,
                metadata={"reset_id": reset_id},
            )
            return {"reset": True}

    def change_user_password(
        self,
        user_id: str,
        tenant_id: str,
        current_password: str,
        new_password: str,
    ) -> dict[str, bool]:
        with self.db(True) as db:
            row = db.execute(
                "SELECT password_hash, active FROM users WHERE id=? AND tenant_id=?",
                (user_id, tenant_id),
            ).fetchone()
            if not row or not row[1]:
                raise HTTPException(404, "User not found")
            if not verify_password(current_password, row[0]):
                raise HTTPException(401, "Current password is incorrect")
            db.execute(
                "UPDATE users SET password_hash=? WHERE id=?",
                (hash_password(new_password), user_id),
            )
            db.execute(
                "UPDATE password_reset_tokens SET used_at=? WHERE user_id=? AND used_at IS NULL",
                (now(), user_id),
            )
            self._audit(
                db,
                tenant_id=tenant_id,
                actor_id=user_id,
                action="user.password_changed",
                resource_type="user",
                resource_id=user_id,
            )
            return {"changed": True}

    def create_api_key(
        self,
        *,
        tenant_id: str,
        user_id: str,
        name: str,
        role: str,
    ) -> dict[str, Any]:
        plaintext, prefix, key_hash = generate_api_key()
        key_id = str(uuid.uuid4())
        ts = now()
        with self.db(True) as db:
            db.execute(
                """INSERT INTO api_keys(id, tenant_id, user_id, name, prefix, key_hash, role, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (key_id, tenant_id, user_id, name.strip(), prefix, key_hash, role, ts),
            )
            self._audit(
                db,
                tenant_id=tenant_id,
                actor_id=user_id,
                action="api_key.created",
                resource_type="api_key",
                resource_id=key_id,
                metadata={"name": name.strip(), "prefix": prefix, "role": role},
            )
        return {
            "id": key_id,
            "name": name.strip(),
            "prefix": prefix,
            "role": role,
            "api_key": plaintext,
            "created_at": ts,
        }

    def verify_api_key(self, plaintext: str) -> dict[str, Any] | None:
        key_hash = hash_api_key(plaintext)
        with self.db(True) as db:
            row = db.execute(
                """SELECT id, tenant_id, user_id, name, role, revoked_at
                   FROM api_keys WHERE key_hash=?""",
                (key_hash,),
            ).fetchone()
            if not row or row[5] is not None:
                return None
            db.execute("UPDATE api_keys SET last_used_at=? WHERE id=?", (now(), row[0]))
            return {
                "id": row[0],
                "tenant_id": row[1],
                "user_id": row[2] or row[0],
                "name": row[3],
                "role": row[4],
            }

    def list_api_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        with self.db() as db:
            rows = db.execute(
                """SELECT id, name, prefix, role, created_at, last_used_at, revoked_at
                   FROM api_keys WHERE tenant_id=? ORDER BY created_at DESC""",
                (tenant_id,),
            ).fetchall()
            return [
                {
                    "id": r[0],
                    "name": r[1],
                    "prefix": r[2],
                    "role": r[3],
                    "created_at": r[4],
                    "last_used_at": r[5],
                    "revoked_at": r[6],
                }
                for r in rows
            ]

    def revoke_api_key(self, tenant_id: str, actor_id: str, key_id: str) -> dict[str, Any]:
        ts = now()
        with self.db(True) as db:
            row = db.execute(
                "SELECT id, revoked_at FROM api_keys WHERE id=? AND tenant_id=?",
                (key_id, tenant_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "API key not found")
            if not row[1]:
                db.execute("UPDATE api_keys SET revoked_at=? WHERE id=?", (ts, key_id))
                self._audit(
                    db,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action="api_key.revoked",
                    resource_type="api_key",
                    resource_id=key_id,
                )
            return {"id": key_id, "revoked_at": row[1] or ts}

    # ── Incidents & Investigations ────────────────────────────────────────────

    def list(
        self,
        limit: int,
        cursor: int,
        *,
        tenant_id: str = DEFAULT_TENANT,
        service: str | None = None,
        severity: str | None = None,
        status: str | None = None,
        environment: str | None = None,
    ) -> dict[str, Any]:
        clauses = ["seq<?", "tenant_id=?"]
        params: list[Any] = [cursor, tenant_id]
        if service:
            clauses.append("service=?")
            params.append(service)
        if severity:
            clauses.append("severity=?")
            params.append(severity)
        if status:
            clauses.append("status=?")
            params.append(status)
        if environment:
            clauses.append("environment=?")
            params.append(environment)
        params.append(limit + 1)
        sql = f"SELECT seq, item FROM incidents WHERE {' AND '.join(clauses)} ORDER BY seq DESC LIMIT ?"
        with self.db() as db:
            rows = db.execute(sql, tuple(params)).fetchall()
            return {
                "items": [json.loads(row[1]) for row in rows[:limit]],
                "next_cursor": str(rows[limit - 1][0]) if len(rows) > limit else None,
            }

    def incident(self, incident_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any]:
        with self.db() as db:
            return decode(
                db.execute(
                    "SELECT item FROM incidents WHERE id=? AND tenant_id=?",
                    (incident_id, tenant_id),
                ).fetchone()
            )

    def read_run(
        self,
        run_id: str,
        report: bool = False,
        tenant_id: str = DEFAULT_TENANT,
    ) -> dict[str, Any]:
        with self.db() as db:
            row = db.execute(
                "SELECT state, report FROM runs WHERE id=? AND tenant_id=?",
                (run_id, tenant_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Investigation not found")
            if report and not row[1]:
                raise HTTPException(409, "Report not ready")
            return json.loads(row[int(report)])

    def _insert_incident_row(
        self,
        db: Any,
        *,
        item: dict[str, Any],
        tenant_id: str,
        fingerprint: str,
        environment: str,
        service: str,
        severity: str,
        status: str,
        scenario: str,
        observed_json: str,
        repository_owner: str,
        repository_name: str,
        commit_sha: str,
        first_seen: str,
        last_seen: str,
        occurrences: int,
    ) -> int:
        if self.backend == "postgres":
            row = db.execute(
                """INSERT INTO incidents(
                       id, tenant_id, fingerprint, environment, service, severity, status,
                       item, scenario, observed, repository_owner, repository_name, commit_sha,
                       first_seen, last_seen, occurrences
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING seq""",
                (
                    item["id"],
                    tenant_id,
                    fingerprint,
                    environment,
                    service,
                    severity,
                    status,
                    json.dumps(item),
                    scenario,
                    observed_json,
                    repository_owner,
                    repository_name,
                    commit_sha,
                    first_seen,
                    last_seen,
                    occurrences,
                ),
            ).fetchone()
            seq = int(row[0])
        else:
            seq = int(db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM incidents").fetchone()[0])
            item["display_id"] = f"INC-{seq:04}"
            db.execute(
                """INSERT INTO incidents(
                       seq, id, tenant_id, fingerprint, environment, service, severity, status,
                       item, scenario, observed, repository_owner, repository_name, commit_sha,
                       first_seen, last_seen, occurrences
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    seq,
                    item["id"],
                    tenant_id,
                    fingerprint,
                    environment,
                    service,
                    severity,
                    status,
                    json.dumps(item),
                    scenario,
                    observed_json,
                    repository_owner,
                    repository_name,
                    commit_sha,
                    first_seen,
                    last_seen,
                    occurrences,
                ),
            )
            return seq
        item["display_id"] = f"INC-{seq:04}"
        db.execute("UPDATE incidents SET item=? WHERE id=?", (json.dumps(item), item["id"]))
        return seq

    def create(
        self,
        db: Any,
        scenario: str,
        revision: str,
        observed: dict[str, Any],
        auto: bool,
        *,
        tenant_id: str = DEFAULT_TENANT,
        actor_id: str = "system",
    ) -> dict[str, Any]:
        fault = FAULTS[scenario]
        observed_clean = redact_obj(observed)
        ts = now()
        service = "order" if scenario == "timeout" else "payment"
        severity = "critical" if scenario == "retry" else "high"
        fingerprint = f"checkout-lab:{scenario}:{fault.signature}:{revision[:12]}"
        item = {
            "id": str(uuid.uuid4()),
            "display_id": "INC-0000",
            "summary": fault.title,
            "service": service,
            "severity": severity,
            "status": "detected",
            "environment": "lab",
            "observed_at": observed_clean["logs"][0]["at"],
            "updated_at": ts,
            "trace_id": observed_clean["trace_id"],
            "occurrences": 1,
            "repository": {"owner": "faultlens-lab", "name": "checkout", "commit_sha": revision},
            "latest_run_id": None,
            "description": (
                f"POST /checkout returned HTTP {fault.status} ({fault.signature}) "
                "on the isolated checkout fixture."
            ),
        }
        self._insert_incident_row(
            db,
            item=item,
            tenant_id=tenant_id,
            fingerprint=fingerprint,
            environment="lab",
            service=service,
            severity=severity,
            status="detected",
            scenario=scenario,
            observed_json=json.dumps(observed_clean),
            repository_owner="faultlens-lab",
            repository_name="checkout",
            commit_sha=revision,
            first_seen=item["observed_at"],
            last_seen=ts,
            occurrences=1,
        )
        self._audit(
            db,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action="incident.created",
            resource_type="incident",
            resource_id=item["id"],
            metadata={"scenario": scenario, "service": service, "revision": revision},
        )
        if auto:
            self.queue(db, item["id"], revision, tenant_id=tenant_id, actor_id=actor_id)
            item = decode(
                db.execute(
                    "SELECT item FROM incidents WHERE id=? AND tenant_id=?",
                    (item["id"], tenant_id),
                ).fetchone()
            )
        return item

    def create_alert_incident(
        self,
        db: Any,
        *,
        tenant_id: str,
        actor_id: str,
        service: str,
        severity: str,
        environment: str,
        summary: str,
        description: str,
        trace_id: str,
        repository: dict[str, str],
        fingerprint: str | None = None,
        auto_investigate: bool = True,
        observed: dict[str, Any] | None = None,
        deduplicate: bool = True,
    ) -> dict[str, Any]:
        ts = now()
        fp = fingerprint or digest(
            f"{environment}:{service}:{repository['owner']}/{repository['name']}:{summary}"
        )
        if deduplicate:
            existing = db.execute(
                """SELECT id, item, occurrences FROM incidents
                   WHERE tenant_id=? AND fingerprint=? AND status != 'resolved'
                   ORDER BY seq DESC LIMIT 1""",
                (tenant_id, fp),
            ).fetchone()
            if existing:
                item = json.loads(existing[1])
                occurrences = int(existing[2]) + 1
                item.update(occurrences=occurrences, updated_at=ts)
                db.execute(
                    "UPDATE incidents SET item=?, occurrences=?, last_seen=? WHERE id=?",
                    (json.dumps(item), occurrences, ts, existing[0]),
                )
                self._audit(
                    db,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action="incident.deduplicated",
                    resource_type="incident",
                    resource_id=existing[0],
                    metadata={"occurrences": occurrences, "fingerprint": fp},
                )
                return item

        resolved_trace = trace_id or uuid.uuid4().hex
        obs = redact_obj(observed or {"trace_id": resolved_trace, "logs": [], "spans": []})
        item = {
            "id": str(uuid.uuid4()),
            "display_id": "INC-0000",
            "summary": redact_secrets(summary),
            "service": service,
            "severity": severity,
            "status": "detected",
            "environment": environment,
            "observed_at": ts,
            "updated_at": ts,
            "trace_id": resolved_trace,
            "occurrences": 1,
            "repository": repository,
            "latest_run_id": None,
            "description": redact_secrets(description),
        }
        self._insert_incident_row(
            db,
            item=item,
            tenant_id=tenant_id,
            fingerprint=fp,
            environment=environment,
            service=service,
            severity=severity,
            status="detected",
            scenario="external",
            observed_json=json.dumps(obs),
            repository_owner=repository["owner"],
            repository_name=repository["name"],
            commit_sha=repository["commit_sha"],
            first_seen=ts,
            last_seen=ts,
            occurrences=1,
        )
        self._audit(
            db,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action="incident.alert_created",
            resource_type="incident",
            resource_id=item["id"],
            metadata={"service": service, "environment": environment, "fingerprint": fp},
        )
        if auto_investigate:
            self.queue(
                db,
                item["id"],
                repository["commit_sha"],
                tenant_id=tenant_id,
                actor_id=actor_id,
            )
            item = decode(
                db.execute(
                    "SELECT item FROM incidents WHERE id=? AND tenant_id=?",
                    (item["id"], tenant_id),
                ).fetchone()
            )
        return item

    def queue(
        self,
        db: Any,
        incident_id: str,
        revision: str,
        *,
        tenant_id: str = DEFAULT_TENANT,
        actor_id: str = "system",
    ) -> dict[str, str]:
        item = decode(
            db.execute(
                "SELECT item FROM incidents WHERE id=? AND tenant_id=?",
                (incident_id, tenant_id),
            ).fetchone()
        )
        if item["repository"]["commit_sha"] != revision:
            raise HTTPException(409, "Revision changed")
        if item["status"] in ("investigating", "reproducing", "verifying", "resolved"):
            raise HTTPException(409, "Incident is busy or already closed")
        run = new_run(item)
        ts = now()
        db.execute(
            """INSERT INTO runs(
                   id, incident, tenant_id, repository_revision, workflow_version,
                   status, state, started_at, updated_at, attempt, max_attempts, retryable
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run["id"],
                incident_id,
                tenant_id,
                revision,
                run["workflow_version"],
                run["status"],
                json.dumps(run),
                ts,
                ts,
                1,
                2,
                0,
            ),
        )
        item.update(latest_run_id=run["id"], status=run["status"], updated_at=ts)
        db.execute(
            "UPDATE incidents SET item=?, status=? WHERE id=? AND tenant_id=?",
            (json.dumps(item), run["status"], incident_id, tenant_id),
        )
        self._enqueue_outbox(
            db,
            tenant_id=tenant_id,
            topic="investigation.requested",
            payload={
                "run_id": run["id"],
                "incident_id": incident_id,
                "tenant_id": tenant_id,
                "repository_revision": revision,
                "workflow_version": run["workflow_version"],
            },
        )
        self._audit(
            db,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action="investigation.queued",
            resource_type="investigation",
            resource_id=run["id"],
            metadata={"incident_id": incident_id, "revision": revision},
        )
        return {"id": run["id"]}

    def pending(self) -> list[str]:
        with self.db() as db:
            return [r[0] for r in db.execute("SELECT id FROM runs WHERE report IS NULL").fetchall()]

    def inputs(self, run_id: str) -> tuple[dict[str, Any], str, dict[str, Any], dict[str, Any]] | None:
        with self.db() as db:
            row = db.execute(
                """SELECT i.item, i.scenario, i.observed, r.state, i.tenant_id
                   FROM incidents i JOIN runs r ON i.id=r.incident
                   WHERE r.id=? AND r.report IS NULL""",
                (run_id,),
            ).fetchone()
            if row:
                item, run = json.loads(row[0]), json.loads(row[3])
                item["_tenant_id"] = row[4]
                run["steps"] = new_run(item)["steps"]
                return item, row[1] or "external", json.loads(row[2] or "{}"), run
            return None

    def save(self, run: dict[str, Any], report: dict[str, Any] | None) -> None:
        with self.db(True) as db:
            run["updated_at"] = now()
            row = db.execute(
                "SELECT item, tenant_id FROM incidents WHERE id=?",
                (run["incident_id"],),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Incident not found")
            item, tenant_id = json.loads(row[0]), row[1]
            if item["latest_run_id"] != run["id"]:
                raise RuntimeError("Run superseded")
            item.update(status=run["status"], updated_at=run["updated_at"])
            patch_id = report["patch"]["id"] if report and report["patch"] else None
            completed_at = run["updated_at"] if report is not None else None
            error_class = run.get("error_class")
            retryable = int(bool(run.get("retryable", False)))

            db.execute(
                """UPDATE runs
                   SET state=?, report=?, patch=?, status=?, updated_at=?, completed_at=?,
                       error_class=?, retryable=?
                   WHERE id=?""",
                (
                    json.dumps(run),
                    json.dumps(report) if report else None,
                    patch_id,
                    run["status"],
                    run["updated_at"],
                    completed_at,
                    error_class,
                    retryable,
                    run["id"],
                ),
            )
            db.execute(
                "UPDATE incidents SET item=?, status=? WHERE id=?",
                (json.dumps(item), run["status"], item["id"]),
            )
            if report is not None:
                self._persist_report_artifacts(db, run, report, tenant_id)

    def _persist_report_artifacts(
        self,
        db: Any,
        run: dict[str, Any],
        report: dict[str, Any],
        tenant_id: str,
    ) -> None:
        run_id = run["id"]
        db.execute("DELETE FROM evidence WHERE run_id=?", (run_id,))
        for ev in report.get("evidence", []):
            db.execute(
                """INSERT INTO evidence(
                       id, run_id, tenant_id, kind, service, trace_id, observed_at,
                       locator, digest, excerpt, why_relevant
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    f"{run_id}:{ev['id']}",
                    run_id,
                    tenant_id,
                    ev["kind"],
                    ev["service"],
                    ev.get("trace_id"),
                    ev["observed_at"],
                    ev["locator"],
                    ev["digest"],
                    redact_secrets(ev["excerpt"]),
                    ev.get("why_relevant", ""),
                ),
            )

        db.execute("DELETE FROM hypotheses WHERE run_id=?", (run_id,))
        for h in report.get("hypotheses", []):
            db.execute(
                """INSERT INTO hypotheses(
                       id, run_id, tenant_id, claim, rank, confidence, status,
                       supporting_ids, counter_ids, created_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    f"{run_id}:{h['id']}",
                    run_id,
                    tenant_id,
                    h["claim"],
                    int(h.get("rank", 1)),
                    float(h.get("confidence", 0.5)),
                    h.get("status", "proposed"),
                    json.dumps(h.get("supporting_ids", [])),
                    json.dumps(h.get("counter_ids", [])),
                    now(),
                ),
            )

        verification = report.get("verification")
        if verification:
            db.execute("DELETE FROM execution_results WHERE run_id=?", (run_id,))
            for phase in ("baseline", "patched", "regressions"):
                gate = verification.get(phase)
                if not gate:
                    continue
                db.execute(
                    """INSERT INTO execution_results(
                           id, run_id, tenant_id, phase, command_id, fixture_id, revision,
                           image_digest, exit_code, passed, matched_expected_failure,
                           duration_ms, output, output_digest, created_at
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        f"{run_id}:{phase}",
                        run_id,
                        tenant_id,
                        phase,
                        gate["command_id"],
                        verification.get("fixture_id"),
                        run.get("repository_revision"),
                        verification.get("image_digest"),
                        gate.get("exit_code"),
                        int(bool(gate.get("passed"))),
                        int(bool(gate.get("matched_expected_failure"))),
                        gate.get("duration_ms"),
                        redact_secrets(gate.get("output", "")),
                        gate.get("output_digest"),
                        now(),
                    ),
                )

        patch = report.get("patch")
        if patch:
            existing = db.execute("SELECT id FROM patches WHERE id=?", (patch["id"],)).fetchone()
            if not existing:
                db.execute(
                    "UPDATE patches SET status='superseded' WHERE run_id IN "
                    "(SELECT id FROM runs WHERE incident=?) AND status='proposed'",
                    (run["incident_id"],),
                )
                db.execute(
                    """INSERT INTO patches(
                           id, run_id, tenant_id, base_sha, unified_diff, diff_digest,
                           changed_paths, rationale, source, status, created_at
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        patch["id"],
                        run_id,
                        tenant_id,
                        patch["base_sha"],
                        patch["unified_diff"],
                        patch["diff_digest"],
                        json.dumps(patch["changed_paths"]),
                        report.get("root_cause", {}).get("claim", ""),
                        patch.get("source", "local-rule"),
                        "proposed",
                        now(),
                    ),
                )

    def review(
        self,
        db: Any,
        patch_id: str,
        data: Any,
        *,
        tenant_id: str = DEFAULT_TENANT,
        actor_id: str = "local",
        actor_email: str = "local@faultlens.invalid",
    ) -> dict[str, str]:
        row = db.execute(
            """SELECT r.state, r.report, i.item, i.tenant_id
               FROM runs r JOIN incidents i ON r.incident=i.id
               WHERE r.patch=? AND i.tenant_id=?""",
            (patch_id, tenant_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Patch not found")
        run, report, item = map(json.loads, row[:3])
        patch = report["patch"]
        if (
            run["id"] != item["latest_run_id"]
            or report["review"]["decision"] != "pending"
            or patch["diff_digest"] != data.diff_digest
            or patch["base_sha"] != item["repository"]["commit_sha"]
            or patch["base_sha"] != run["repository_revision"]
        ):
            raise HTTPException(409, "Stale or reviewed patch")
        if data.decision == "approve" and (
            report["verdict"] != "verified_for_fixture" or not passed(report)
        ):
            raise HTTPException(409, "Verification incomplete")

        ts = now()
        comment_clean = redact_secrets(data.comment)
        result = {"decision": data.decision, "created_at": ts}
        db.execute(
            "INSERT INTO reviews(patch, created, decision, digest, comment) VALUES (?,?,?,?,?)",
            (patch_id, ts, data.decision, data.diff_digest, comment_clean),
        )
        db.execute(
            """INSERT INTO review_events(
                   id, patch_id, run_id, incident_id, tenant_id, actor_id, actor_email,
                   decision, diff_digest, comment, created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                str(uuid.uuid4()),
                patch_id,
                run["id"],
                item["id"],
                tenant_id,
                actor_id,
                actor_email,
                data.decision,
                data.diff_digest,
                comment_clean,
                ts,
            ),
        )
        db.execute(
            "UPDATE patches SET status=? WHERE id=?",
            ("approved" if data.decision == "approve" else "rejected", patch_id),
        )
        report["review"] = {**result, "comment": comment_clean}
        # This closes the lab investigation only. No source or deployment is changed.
        status = "resolved" if data.decision == "approve" else "needs_review"
        run.update(status=status, updated_at=ts, current_step="reviewed")
        item.update(status=status, updated_at=ts)
        db.execute(
            "UPDATE runs SET state=?, report=?, status=?, updated_at=? WHERE id=?",
            (json.dumps(run), json.dumps(report), status, ts, run["id"]),
        )
        db.execute(
            "UPDATE incidents SET item=?, status=? WHERE id=?",
            (json.dumps(item), status, item["id"]),
        )
        self._audit(
            db,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action=f"patch.{data.decision}d",
            resource_type="patch",
            resource_id=patch_id,
            metadata={"incident_id": item["id"], "run_id": run["id"], "diff_digest": data.diff_digest},
        )
        return result

    # ── Normalized Artifact Readers ───────────────────────────────────────────

    def list_evidence(self, run_id: str, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        with self.db() as db:
            if not db.execute(
                "SELECT 1 FROM runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)
            ).fetchone():
                raise HTTPException(404, "Investigation not found")
            rows = db.execute(
                """SELECT id, kind, service, trace_id, observed_at, locator, digest, excerpt, why_relevant
                   FROM evidence WHERE run_id=? AND tenant_id=? ORDER BY id""",
                (run_id, tenant_id),
            ).fetchall()
            return [
                {
                    "id": r[0].split(":", 1)[-1],
                    "kind": r[1],
                    "service": r[2],
                    "trace_id": r[3],
                    "observed_at": r[4],
                    "locator": r[5],
                    "digest": r[6],
                    "excerpt": r[7],
                    "why_relevant": r[8] or "",
                }
                for r in rows
            ]

    def list_hypotheses(self, run_id: str, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        with self.db() as db:
            if not db.execute(
                "SELECT 1 FROM runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)
            ).fetchone():
                raise HTTPException(404, "Investigation not found")
            rows = db.execute(
                """SELECT id, claim, rank, confidence, status, supporting_ids, counter_ids, created_at
                   FROM hypotheses WHERE run_id=? AND tenant_id=? ORDER BY rank ASC""",
                (run_id, tenant_id),
            ).fetchall()
            return [
                {
                    "id": r[0].split(":", 1)[-1],
                    "claim": r[1],
                    "rank": r[2],
                    "confidence": r[3],
                    "status": r[4],
                    "supporting_ids": json.loads(r[5]),
                    "counter_ids": json.loads(r[6]),
                    "created_at": r[7],
                }
                for r in rows
            ]

    def list_executions(self, run_id: str, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        with self.db() as db:
            if not db.execute(
                "SELECT 1 FROM runs WHERE id=? AND tenant_id=?", (run_id, tenant_id)
            ).fetchone():
                raise HTTPException(404, "Investigation not found")
            rows = db.execute(
                """SELECT phase, command_id, fixture_id, revision, image_digest, exit_code,
                          passed, matched_expected_failure, duration_ms, output, output_digest, created_at
                   FROM execution_results WHERE run_id=? AND tenant_id=? ORDER BY created_at ASC""",
                (run_id, tenant_id),
            ).fetchall()
            return [
                {
                    "phase": r[0],
                    "command_id": r[1],
                    "fixture_id": r[2],
                    "revision": r[3],
                    "image_digest": r[4],
                    "exit_code": r[5],
                    "passed": bool(r[6]),
                    "matched_expected_failure": bool(r[7]),
                    "duration_ms": r[8],
                    "output": r[9],
                    "output_digest": r[10],
                    "created_at": r[11],
                }
                for r in rows
            ]

    def get_patch(self, patch_id: str, tenant_id: str = DEFAULT_TENANT) -> dict[str, Any]:
        with self.db() as db:
            row = db.execute(
                """SELECT id, run_id, base_sha, unified_diff, diff_digest, changed_paths,
                          rationale, source, status, created_at
                   FROM patches WHERE id=? AND tenant_id=?""",
                (patch_id, tenant_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Patch not found")
            return {
                "id": row[0],
                "run_id": row[1],
                "base_sha": row[2],
                "unified_diff": row[3],
                "diff_digest": row[4],
                "changed_paths": json.loads(row[5]),
                "rationale": row[6],
                "source": row[7],
                "status": row[8],
                "created_at": row[9],
            }

    def list_review_events(self, patch_id: str, tenant_id: str = DEFAULT_TENANT) -> list[dict[str, Any]]:
        with self.db() as db:
            rows = db.execute(
                """SELECT id, patch_id, run_id, incident_id, actor_id, actor_email,
                          decision, diff_digest, comment, created_at
                   FROM review_events WHERE patch_id=? AND tenant_id=? ORDER BY created_at ASC""",
                (patch_id, tenant_id),
            ).fetchall()
            return [
                {
                    "id": r[0],
                    "patch_id": r[1],
                    "run_id": r[2],
                    "incident_id": r[3],
                    "actor_id": r[4],
                    "actor_email": r[5],
                    "decision": r[6],
                    "diff_digest": r[7],
                    "comment": r[8],
                    "created_at": r[9],
                }
                for r in rows
            ]

    def list_audit_events(self, tenant_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self.db() as db:
            rows = db.execute(
                """SELECT id, actor_id, action, resource_type, resource_id, metadata, created_at
                   FROM audit_events WHERE tenant_id=? ORDER BY seq DESC LIMIT ?""",
                (tenant_id, limit),
            ).fetchall()
            return [
                {
                    "id": r[0],
                    "actor_id": r[1],
                    "action": r[2],
                    "resource_type": r[3],
                    "resource_id": r[4],
                    "metadata": json.loads(r[5]),
                    "created_at": r[6],
                }
                for r in rows
            ]

    # ── Transactional Outbox Operations ───────────────────────────────────────

    def pending_outbox(self, limit: int = 25) -> list[dict[str, Any]]:
        with self.db() as db:
            rows = db.execute(
                """SELECT id, tenant_id, topic, payload, attempts, created_at
                   FROM outbox_events WHERE status='pending' ORDER BY created_at ASC LIMIT ?""",
                (limit,),
            ).fetchall()
            return [
                {
                    "id": r[0],
                    "tenant_id": r[1],
                    "topic": r[2],
                    "payload": json.loads(r[3]),
                    "attempts": int(r[4]),
                    "created_at": r[5],
                }
                for r in rows
            ]

    def mark_outbox_dispatched(self, event_id: str) -> None:
        with self.db(True) as db:
            db.execute(
                "UPDATE outbox_events SET status='dispatched', dispatched_at=?, last_error=NULL WHERE id=?",
                (now(), event_id),
            )

    def mark_outbox_failed(self, event_id: str, error: str, max_attempts: int = 5) -> None:
        with self.db(True) as db:
            row = db.execute("SELECT attempts FROM outbox_events WHERE id=?", (event_id,)).fetchone()
            if not row:
                return
            attempts = int(row[0]) + 1
            status = "failed" if attempts >= max_attempts else "pending"
            db.execute(
                "UPDATE outbox_events SET attempts=?, status=?, last_error=? WHERE id=?",
                (attempts, status, redact_secrets(error)[:500], event_id),
            )

    def list_outbox(self, tenant_id: str, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.db() as db:
            if status:
                rows = db.execute(
                    """SELECT id, topic, payload, status, attempts, last_error, created_at, dispatched_at
                       FROM outbox_events WHERE tenant_id=? AND status=? ORDER BY created_at DESC LIMIT ?""",
                    (tenant_id, status, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    """SELECT id, topic, payload, status, attempts, last_error, created_at, dispatched_at
                       FROM outbox_events WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?""",
                    (tenant_id, limit),
                ).fetchall()
            return [
                {
                    "id": r[0],
                    "topic": r[1],
                    "payload": json.loads(r[2]),
                    "status": r[3],
                    "attempts": r[4],
                    "last_error": r[5],
                    "created_at": r[6],
                    "dispatched_at": r[7],
                }
                for r in rows
            ]

    def retry_outbox(self, tenant_id: str, event_id: str) -> dict[str, Any]:
        with self.db(True) as db:
            row = db.execute(
                "SELECT id, status FROM outbox_events WHERE id=? AND tenant_id=?",
                (event_id, tenant_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Outbox event not found")
            db.execute(
                "UPDATE outbox_events SET status='pending', attempts=0, last_error=NULL WHERE id=?",
                (event_id,),
            )
            return {"id": event_id, "status": "pending"}

    def outbox_pending_count(self) -> int:
        with self.db() as db:
            row = db.execute("SELECT COUNT(*) FROM outbox_events WHERE status='pending'").fetchone()
            return int(row[0]) if row else 0

    # ── Telemetry Storage ─────────────────────────────────────────────────────

    def store_logs(self, tenant_id: str, entries: list[dict[str, Any]]) -> int:
        if not entries:
            return 0
        with self.db(True) as db:
            for entry in entries:
                clean = redact_obj(entry)
                db.execute(
                    """INSERT INTO telemetry_logs(
                           id, tenant_id, trace_id, span_id, service, level, event, payload, observed_at
                       ) VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        str(uuid.uuid4()),
                        tenant_id,
                        clean["trace_id"],
                        clean.get("span_id", ""),
                        clean["service"],
                        clean.get("level", "INFO"),
                        clean.get("event", "log"),
                        json.dumps(clean.get("attributes", {})),
                        clean.get("observed_at") or now(),
                    ),
                )
        return len(entries)

    def store_spans(self, tenant_id: str, entries: list[dict[str, Any]]) -> int:
        if not entries:
            return 0
        with self.db(True) as db:
            for entry in entries:
                clean = redact_obj(entry)
                db.execute(
                    """INSERT INTO telemetry_spans(
                           id, tenant_id, trace_id, parent_id, service, name, depth,
                           offset_ms, duration_ms, status, http_status, attributes, observed_at
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        clean.get("id") or uuid.uuid4().hex[:16],
                        tenant_id,
                        clean["trace_id"],
                        clean.get("parent_id", ""),
                        clean["service"],
                        clean["name"],
                        int(clean.get("depth", 0)),
                        float(clean.get("offset_ms", 0.0)),
                        float(clean.get("duration_ms", 0.0)),
                        clean.get("status", "ok"),
                        clean.get("http_status"),
                        json.dumps(clean.get("attributes", {})),
                        clean.get("observed_at") or now(),
                    ),
                )
        return len(entries)

    def query_logs(
        self,
        tenant_id: str,
        trace_id: str,
        service: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.db() as db:
            if service:
                rows = db.execute(
                    """SELECT trace_id, span_id, service, level, event, payload, observed_at
                       FROM telemetry_logs WHERE tenant_id=? AND trace_id=? AND service=?
                       ORDER BY observed_at ASC LIMIT ?""",
                    (tenant_id, trace_id, service, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    """SELECT trace_id, span_id, service, level, event, payload, observed_at
                       FROM telemetry_logs WHERE tenant_id=? AND trace_id=?
                       ORDER BY observed_at ASC LIMIT ?""",
                    (tenant_id, trace_id, limit),
                ).fetchall()
            return [
                {
                    "at": r[6],
                    "trace_id": r[0],
                    "span_id": r[1],
                    "service": r[2],
                    "level": r[3],
                    "event": r[4],
                    **json.loads(r[5]),
                }
                for r in rows
            ]

    def query_spans(
        self,
        tenant_id: str,
        trace_id: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.db() as db:
            rows = db.execute(
                """SELECT id, trace_id, parent_id, service, name, depth,
                          offset_ms, duration_ms, status, http_status
                   FROM telemetry_spans WHERE tenant_id=? AND trace_id=?
                   ORDER BY offset_ms ASC LIMIT ?""",
                (tenant_id, trace_id, limit),
            ).fetchall()
            return [
                {
                    "id": r[0],
                    "trace_id": r[1],
                    "parent_id": r[2],
                    "service": r[3],
                    "name": r[4],
                    "depth": r[5],
                    "offset_ms": r[6],
                    "duration_ms": r[7],
                    "status": r[8],
                    "http_status": r[9],
                }
                for r in rows
            ]

    # ── Registered Repositories ───────────────────────────────────────────────

    def register_repository(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        owner: str,
        name: str,
        local_path: str,
        default_branch: str,
        allowed_paths: list[str],
    ) -> dict[str, Any]:
        ts = now()
        repo_id = str(uuid.uuid4())
        with self.db(True) as db:
            existing = db.execute(
                "SELECT id FROM repositories WHERE tenant_id=? AND owner=? AND name=?",
                (tenant_id, owner, name),
            ).fetchone()
            if existing:
                raise HTTPException(409, "Repository already registered")
            db.execute(
                """INSERT INTO repositories(
                       id, tenant_id, owner, name, local_path, default_branch, allowed_paths, created_at
                   ) VALUES (?,?,?,?,?,?,?,?)""",
                (repo_id, tenant_id, owner, name, local_path, default_branch, json.dumps(allowed_paths), ts),
            )
            self._audit(
                db,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="repository.registered",
                resource_type="repository",
                resource_id=repo_id,
                metadata={"owner": owner, "name": name},
            )
        return {
            "id": repo_id,
            "owner": owner,
            "name": name,
            "local_path": local_path,
            "default_branch": default_branch,
            "allowed_paths": allowed_paths,
            "created_at": ts,
        }

    def list_repositories(self, tenant_id: str) -> list[dict[str, Any]]:
        with self.db() as db:
            rows = db.execute(
                """SELECT id, owner, name, local_path, default_branch, allowed_paths, created_at
                   FROM repositories WHERE tenant_id=? ORDER BY created_at DESC""",
                (tenant_id,),
            ).fetchall()
            return [
                {
                    "id": r[0],
                    "owner": r[1],
                    "name": r[2],
                    "local_path": r[3],
                    "default_branch": r[4],
                    "allowed_paths": json.loads(r[5]),
                    "created_at": r[6],
                }
                for r in rows
            ]

    def get_repository(self, tenant_id: str, owner: str, name: str) -> dict[str, Any] | None:
        with self.db() as db:
            row = db.execute(
                """SELECT id, owner, name, local_path, default_branch, allowed_paths, created_at
                   FROM repositories WHERE tenant_id=? AND owner=? AND name=?""",
                (tenant_id, owner, name),
            ).fetchone()
            if not row:
                return None
            return {
                "id": row[0],
                "owner": row[1],
                "name": row[2],
                "local_path": row[3],
                "default_branch": row[4],
                "allowed_paths": json.loads(row[5]),
                "created_at": row[6],
            }

    def delete_repository(self, tenant_id: str, actor_id: str, repo_id: str) -> dict[str, str]:
        with self.db(True) as db:
            row = db.execute(
                "SELECT id FROM repositories WHERE id=? AND tenant_id=?",
                (repo_id, tenant_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Repository not found")
            db.execute("DELETE FROM repositories WHERE id=?", (repo_id,))
            self._audit(
                db,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="repository.deleted",
                resource_type="repository",
                resource_id=repo_id,
            )
        return {"id": repo_id, "deleted": "true"}

    def find_tenant_for_repository(self, owner: str, name: str) -> str:
        """Resolve which tenant owns a registered repository for webhook routing."""
        with self.db() as db:
            row = db.execute(
                "SELECT tenant_id FROM repositories WHERE owner=? AND name=? ORDER BY created_at ASC LIMIT 1",
                (owner, name),
            ).fetchone()
            return str(row[0]) if row else DEFAULT_TENANT

    # ── Token Revocation & Retention ──────────────────────────────────────────

    def revoke_token(self, jti: str, expires_at: int) -> None:
        with self.db(True) as db:
            db.execute(
                """INSERT INTO revoked_tokens(jti, expires_at, revoked_at) VALUES (?,?,?)
                   ON CONFLICT(jti) DO NOTHING""",
                (jti, int(expires_at), now()),
            )

    def is_token_revoked(self, jti: str) -> bool:
        with self.db() as db:
            row = db.execute("SELECT 1 FROM revoked_tokens WHERE jti=?", (jti,)).fetchone()
            return bool(row)

    def run_retention(self, *, days: int = 30, now_epoch: int | None = None) -> dict[str, int]:
        """Prune expired revoked tokens, old telemetry, dispatched outbox events, and old idempotency keys."""
        import time as _time
        from datetime import datetime, timedelta, timezone

        epoch = now_epoch if now_epoch is not None else int(_time.time())
        cutoff_iso = (
            (datetime.fromtimestamp(epoch, tz=timezone.utc) - timedelta(days=days))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        with self.db(True) as db:
            c_tok = db.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (epoch,)).rowcount
            c_reset = db.execute(
                "DELETE FROM password_reset_tokens WHERE expires_at < ? OR used_at IS NOT NULL",
                (epoch,),
            ).rowcount
            c_logs = db.execute("DELETE FROM telemetry_logs WHERE observed_at < ?", (cutoff_iso,)).rowcount
            c_spans = db.execute("DELETE FROM telemetry_spans WHERE observed_at < ?", (cutoff_iso,)).rowcount
            c_out = db.execute(
                "DELETE FROM outbox_events WHERE status='dispatched' AND dispatched_at < ?",
                (cutoff_iso,),
            ).rowcount
            c_req = db.execute(
                "DELETE FROM requests WHERE created_at IS NOT NULL AND created_at < ?",
                (cutoff_iso,),
            ).rowcount
        return {
            "revoked_tokens_deleted": max(0, c_tok or 0),
            "password_reset_tokens_deleted": max(0, c_reset or 0),
            "telemetry_logs_deleted": max(0, c_logs or 0),
            "telemetry_spans_deleted": max(0, c_spans or 0),
            "outbox_events_deleted": max(0, c_out or 0),
            "requests_deleted": max(0, c_req or 0),
        }
