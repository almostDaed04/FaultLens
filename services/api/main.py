"""FaultLens FastAPI control plane.

Supports both:
- Zero-infra local checkout lab (SQLite + in-process outbox/worker + loopback dev mode)
- Production deployments (PostgreSQL + Redis queue + JWT/API-key RBAC + Loki/Jaeger + webhooks)
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .auth import Principal, require_role, resolve_principal
from .config import Settings
from .email import send_password_reset_email
from .lab import Runner, trigger
from .metrics import MetricsRegistry, configure_logging
from .queue import build_queue, dispatch_outbox_once
from .repo import parse_github_webhook
from .schemas import (
    AlertIncidentCreate,
    ChangePasswordRequest,
    Checkout,
    CreateApiKey,
    ForgotPasswordRequest,
    LogIngestBatch,
    LoginRequest,
    RegisterRepository,
    RegisterUser,
    ResetPasswordRequest,
    Review,
    Start,
    TraceIngestBatch,
)
from .security import RateLimiter, create_access_token, validate_repo_path, verify_github_signature
from .store import Store
from .telemetry import TelemetryConnector, parse_otlp_logs, parse_otlp_spans
from .worker import process_run

Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


def create_app(
    path: str | None = None,
    mode: str | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    cfg = settings or Settings.from_env(db_path=path, runner_mode=mode)
    configure_logging(cfg.log_json)
    metrics = MetricsRegistry()
    rate_limiter = RateLimiter(max_per_window=cfg.rate_limit_per_min, window_s=60.0)
    stop, wake = threading.Event(), threading.Event()
    deployments = threading.BoundedSemaphore(cfg.max_concurrent_checkouts)

    store: Store | None = None
    runner: Runner | None = None
    telemetry: TelemetryConnector | None = None
    job_queue: Any = None

    def embedded_worker() -> None:
        while not stop.is_set():
            wake.wait(2.0)
            wake.clear()
            if stop.is_set():
                return
            try:
                assert store is not None and runner is not None and telemetry is not None
                if job_queue is not None:
                    dispatch_outbox_once(store, job_queue, max_attempts=cfg.outbox_max_attempts)
                    while not stop.is_set():
                        job = job_queue.dequeue(timeout_s=0.05)
                        if not job:
                            break
                        run_id = job.get("payload", {}).get("run_id")
                        if run_id and process_run(run_id, store, runner, telemetry, cfg):
                            metrics.inc("faultlens_investigations_total", outcome="completed")
                # Fallback rescan ensures unfinished runs recover after restarts.
                for run_id in store.pending():
                    if stop.is_set():
                        return
                    if process_run(run_id, store, runner, telemetry, cfg):
                        metrics.inc("faultlens_investigations_total", outcome="completed")
            except Exception:
                logging.exception("Could not process pending investigations")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal store, runner, telemetry, job_queue
        store = Store(path=cfg.db_path, database_url=cfg.database_url)
        runner = Runner(cfg.runner_mode)
        telemetry = TelemetryConnector(
            store,
            loki_url=cfg.loki_url,
            jaeger_url=cfg.jaeger_url,
            timeout_s=cfg.telemetry_timeout_s,
        )
        job_queue = build_queue(cfg)
        stop.clear()
        wake.set()
        thread: threading.Thread | None = None
        if cfg.run_embedded_worker and cfg.queue_backend == "memory":
            thread = threading.Thread(
                target=embedded_worker,
                daemon=True,
                name="faultlens-investigator",
            )
            thread.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            if thread is not None:
                thread.join(timeout=45)

    app = FastAPI(title="FaultLens API", version=__version__, lifespan=lifespan)
    api = APIRouter(prefix="/api/v1")

    def _ctx() -> tuple[Store, Runner, TelemetryConnector]:
        assert store is not None and runner is not None and telemetry is not None
        return store, runner, telemetry

    def _principal(request: Request, minimum_role: str = "viewer") -> Principal:
        s, _, _ = _ctx()
        principal = resolve_principal(request, s, cfg)
        require_role(principal, minimum_role)
        return principal

    @app.middleware("http")
    async def security_and_metrics(request: Request, call_next):
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        began = time.perf_counter()

        if cfg.loopback_only:
            if request.client is None or request.client.host not in {
                "127.0.0.1",
                "::1",
                "testclient",
            }:
                return JSONResponse({"detail": "Loopback access only"}, 403)
        origin = request.headers.get("origin")
        if origin is not None and origin not in cfg.allowed_origins:
            return JSONResponse({"detail": "Unknown origin"}, 403)

        response = await call_next(request)
        duration = time.perf_counter() - began
        route_path = request.scope.get("route").path if request.scope.get("route") else request.url.path
        metrics.inc(
            "faultlens_http_requests_total",
            method=request.method,
            path=route_path,
            status=str(response.status_code),
        )
        metrics.observe_duration(
            "faultlens_http_request_duration_seconds",
            duration,
            method=request.method,
            path=route_path,
        )
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Idempotency-Key", "Authorization", "X-API-Key"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=cfg.allowed_hosts)

    # ── Health, Readiness & Metrics ───────────────────────────────────────────

    @app.get("/metrics")
    def prometheus_metrics():
        if not cfg.metrics_enabled:
            raise HTTPException(404, "Metrics disabled")
        if store is not None:
            metrics.set_gauge("faultlens_outbox_pending", float(store.outbox_pending_count()))
        if job_queue is not None:
            metrics.set_gauge("faultlens_queue_depth", float(job_queue.depth()))
        return PlainTextResponse(
            metrics.render_prometheus(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @api.get("/health")
    def health():
        s, r, _ = _ctx()
        return {
            "status": "ok",
            "version": __version__,
            "runner": r.mode,
            "identity": r.identity,
            "model_configured": cfg.model_configured,
            "checkout_lab": True,
            "db_backend": s.backend,
            "queue_backend": cfg.queue_backend,
            "auth_mode": cfg.auth_mode,
            "telemetry": cfg.telemetry_backends,
        }

    @api.get("/ready")
    def ready():
        s, _, _ = _ctx()
        db_ok = s.ping()
        queue_ok = job_queue.ping() if job_queue is not None else True
        status_code = 200 if (db_ok and queue_ok) else 503
        return JSONResponse(
            {"ready": db_ok and queue_ok, "db": db_ok, "queue": queue_ok},
            status_code=status_code,
        )

    # ── Auth & API Keys ───────────────────────────────────────────────────────

    def _check_rate_limit(request: Request, bucket: str) -> None:
        client = request.client.host if request.client else "unknown"
        if not rate_limiter.allow(f"{bucket}:{client}"):
            raise HTTPException(429, "Rate limit exceeded. Retry shortly.")

    @api.post("/auth/register", status_code=201)
    def register(request: Request, data: RegisterUser):
        _check_rate_limit(request, "auth_register")
        s, _, _ = _ctx()
        if not cfg.allow_registration:
            raise HTTPException(403, "Registration is disabled")
        # Once any user exists in required mode, require an admin session unless open_registration is enabled.
        # Under open_registration, anonymous signups get a fresh isolated tenant with reviewer scope
        # (never global admin powers like host repository registration or cross-tenant retention).
        tenant_id = None
        role = data.role
        if cfg.auth_mode == "required" and s.has_any_users():
            has_auth = bool(
                request.headers.get("authorization", "").strip()
                or request.headers.get("x-api-key", "").strip()
            )
            if has_auth or not cfg.open_registration:
                principal = _principal(request, "admin")
                tenant_id = principal.tenant_id
            else:
                role = "reviewer"
        user = s.create_user(
            email=data.email,
            password=data.password,
            tenant_name=data.tenant_name,
            role=role,
            tenant_id=tenant_id,
        )
        token = create_access_token(
            secret=cfg.jwt_secret,
            subject=user["id"],
            tenant_id=user["tenant_id"],
            role=user["role"],
            email=user["email"],
            ttl_s=cfg.jwt_ttl_s,
        )
        return {"user": user, "access_token": token, "token_type": "bearer"}

    @api.post("/auth/login")
    def login(request: Request, data: LoginRequest):
        _check_rate_limit(request, "auth_login")
        s, _, _ = _ctx()
        user = s.authenticate_user(data.email, data.password)
        if not user:
            raise HTTPException(401, "Invalid email or password")
        token = create_access_token(
            secret=cfg.jwt_secret,
            subject=user["id"],
            tenant_id=user["tenant_id"],
            role=user["role"],
            email=user["email"],
            ttl_s=cfg.jwt_ttl_s,
        )
        return {"user": user, "access_token": token, "token_type": "bearer"}

    @api.get("/auth/me")
    def me(request: Request):
        principal = _principal(request, "viewer")
        return {
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "role": principal.role,
            "email": principal.email,
            "auth_type": principal.auth_type,
        }

    @api.post("/auth/logout")
    def logout(request: Request):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        if principal.auth_type == "jwt" and principal.jti and principal.exp:
            s.revoke_token(principal.jti, principal.exp)
        return {"revoked": True}

    @api.post("/auth/forgot-password")
    def forgot_password(request: Request, data: ForgotPasswordRequest):
        _check_rate_limit(request, "auth_forgot")
        s, _, _ = _ctx()
        issued = s.create_password_reset_token(data.email, ttl_s=cfg.reset_token_ttl_s)
        delivered = False
        dev_token = None
        if issued is not None:
            target_email, token = issued
            delivered = send_password_reset_email(cfg, target_email, token)
            if cfg.expose_reset_token:
                dev_token = token
        # Always return the same generic message to prevent email/account enumeration.
        body: dict[str, Any] = {
            "accepted": True,
            "message": "If an account exists for that email, a password reset link has been sent.",
            "email_sent": delivered if cfg.expose_reset_token else None,
        }
        if dev_token is not None:
            body["reset_token"] = dev_token
        return body

    @api.post("/auth/reset-password")
    def reset_password(request: Request, data: ResetPasswordRequest):
        _check_rate_limit(request, "auth_reset")
        s, _, _ = _ctx()
        return s.reset_password_with_token(data.token, data.new_password)

    @api.post("/auth/change-password")
    def change_password(request: Request, data: ChangePasswordRequest):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        if principal.auth_type != "jwt":
            raise HTTPException(400, "Password change requires a signed-in user session")
        return s.change_user_password(
            principal.user_id,
            principal.tenant_id,
            data.current_password,
            data.new_password,
        )

    @api.post("/auth/api-keys", status_code=201)
    def create_api_key(request: Request, data: CreateApiKey):
        s, _, _ = _ctx()
        principal = _principal(request, "admin")
        return s.create_api_key(
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            name=data.name,
            role=data.role,
        )

    @api.get("/auth/api-keys")
    def list_api_keys(request: Request):
        s, _, _ = _ctx()
        principal = _principal(request, "admin")
        return {"items": s.list_api_keys(principal.tenant_id)}

    @api.delete("/auth/api-keys/{key_id}")
    def delete_api_key(request: Request, key_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "admin")
        return s.revoke_api_key(principal.tenant_id, principal.user_id, key_id)

    # ── Core Incidents, Investigations & Reviews ──────────────────────────────

    @api.get("/incidents")
    def incidents(
        request: Request,
        limit: int = Query(100, ge=1, le=100),
        cursor: int = Query(2**63 - 1, gt=0, le=2**63 - 1),
        service: str | None = Query(None, max_length=100),
        severity: str | None = Query(None, max_length=32),
        status: str | None = Query(None, max_length=32),
        environment: str | None = Query(None, max_length=64),
    ):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return s.list(
            limit,
            cursor,
            tenant_id=principal.tenant_id,
            service=service,
            severity=severity,
            status=status,
            environment=environment,
        )

    @api.get("/incidents/{incident_id}")
    def incident(request: Request, incident_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return s.incident(incident_id, tenant_id=principal.tenant_id)

    @api.get("/incidents/{incident_id}/stream")
    async def stream_incident(request: Request, incident_id: str, max_events: int = Query(60, ge=1, le=600)):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        # Confirm existence & tenant access before opening stream.
        s.incident(incident_id, tenant_id=principal.tenant_id)

        async def event_gen():
            last_updated = ""
            sent = 0
            while sent < max_events and not await request.is_disconnected():
                item = s.incident(incident_id, tenant_id=principal.tenant_id)
                if item["updated_at"] != last_updated:
                    last_updated = item["updated_at"]
                    run = (
                        s.read_run(item["latest_run_id"], tenant_id=principal.tenant_id)
                        if item.get("latest_run_id")
                        else None
                    )
                    payload = json.dumps({"incident": item, "run": run})
                    yield f"event: update\ndata: {payload}\n\n"
                    sent += 1
                    if item["status"] in {"awaiting_review", "resolved", "needs_review"}:
                        break
                await asyncio.sleep(0.5)

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    @api.post("/incidents", status_code=201)
    async def create_incident(request: Request, key: Key):
        _check_rate_limit(request, "incidents_create")
        s, r, _ = _ctx()
        principal = _principal(request, "reviewer")
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(422, "Invalid JSON body") from exc
        if not isinstance(body, dict):
            raise HTTPException(422, "JSON object required")

        # Support both checkout lab scenarios and generic alert incidents.
        if body.get("source") == "alert":
            try:
                alert = AlertIncidentCreate.model_validate(body)
            except ValidationError as exc:
                raise HTTPException(422, json.loads(exc.json())) from exc
            item, created = s.once(
                key,
                ["alert", alert.model_dump()],
                lambda db: s.create_alert_incident(
                    db,
                    tenant_id=principal.tenant_id,
                    actor_id=principal.user_id,
                    service=alert.service,
                    severity=alert.severity,
                    environment=alert.environment,
                    summary=alert.summary,
                    description=alert.description,
                    trace_id=alert.trace_id,
                    repository=alert.repository.model_dump(),
                    fingerprint=alert.fingerprint,
                    auto_investigate=alert.auto_investigate,
                ),
                tenant_id=principal.tenant_id,
            )
            if created:
                metrics.inc("faultlens_incidents_total", source="alert")
                if alert.auto_investigate:
                    if cfg.queue_backend == "redis" and job_queue is not None:
                        dispatch_outbox_once(s, job_queue, max_attempts=cfg.outbox_max_attempts)
                    wake.set()
            return item

        try:
            data = Checkout.model_validate(body)
        except ValidationError as exc:
            raise HTTPException(422, json.loads(exc.json())) from exc

        # Only server-owned fixtures are executable. Never accept URLs, patches or commands.
        if not deployments.acquire(blocking=False):
            raise HTTPException(429, "Checkout lab busy")
        try:
            revision, observed = trigger(data.scenario, r)
            item, created = s.once(
                key,
                ["checkout", data.model_dump()],
                lambda db: s.create(
                    db,
                    data.scenario,
                    revision,
                    observed,
                    data.auto_investigate,
                    tenant_id=principal.tenant_id,
                    actor_id=principal.user_id,
                ),
                tenant_id=principal.tenant_id,
            )
            if created:
                metrics.inc("faultlens_incidents_total", source="checkout_lab")
                if data.auto_investigate:
                    if cfg.queue_backend == "redis" and job_queue is not None:
                        dispatch_outbox_once(s, job_queue, max_attempts=cfg.outbox_max_attempts)
                    wake.set()
            return item
        except HTTPException:
            raise
        except Exception as exc:
            logging.exception("Checkout lab could not produce an incident")
            raise HTTPException(503, "Checkout lab unavailable. Check Git and the runner.") from exc
        finally:
            deployments.release()

    @api.post("/incidents/{incident_id}/investigations", status_code=202)
    def start(request: Request, incident_id: str, data: Start, key: Key):
        s, _, _ = _ctx()
        principal = _principal(request, "reviewer")
        result, created = s.once(
            key,
            ["start", incident_id, data.repository_revision],
            lambda db: s.queue(
                db,
                incident_id,
                data.repository_revision,
                tenant_id=principal.tenant_id,
                actor_id=principal.user_id,
            ),
            tenant_id=principal.tenant_id,
        )
        if created:
            metrics.inc("faultlens_investigations_total", outcome="queued")
            if cfg.queue_backend == "redis" and job_queue is not None:
                dispatch_outbox_once(s, job_queue, max_attempts=cfg.outbox_max_attempts)
            wake.set()
        return result

    @api.get("/investigations/{run_id}")
    def get_run(request: Request, run_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return s.read_run(run_id, tenant_id=principal.tenant_id)

    @api.get("/investigations/{run_id}/report")
    def get_report(request: Request, run_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return s.read_run(run_id, report=True, tenant_id=principal.tenant_id)

    @api.get("/investigations/{run_id}/evidence")
    def get_evidence(request: Request, run_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return {"items": s.list_evidence(run_id, tenant_id=principal.tenant_id)}

    @api.get("/investigations/{run_id}/hypotheses")
    def get_hypotheses(request: Request, run_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return {"items": s.list_hypotheses(run_id, tenant_id=principal.tenant_id)}

    @api.get("/investigations/{run_id}/executions")
    def get_executions(request: Request, run_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return {"items": s.list_executions(run_id, tenant_id=principal.tenant_id)}

    @api.get("/patches/{patch_id}")
    def get_patch(request: Request, patch_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return s.get_patch(patch_id, tenant_id=principal.tenant_id)

    @api.get("/patches/{patch_id}/diff")
    def get_patch_diff(request: Request, patch_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        patch = s.get_patch(patch_id, tenant_id=principal.tenant_id)
        return PlainTextResponse(patch["unified_diff"], media_type="text/x-diff; charset=utf-8")

    @api.post("/patches/{patch_id}/reviews", status_code=201)
    def review(request: Request, patch_id: str, data: Review, key: Key):
        s, _, _ = _ctx()
        principal = _principal(request, "reviewer")
        result, created = s.once(
            key,
            ["review", patch_id, data.model_dump()],
            lambda db: s.review(
                db,
                patch_id,
                data,
                tenant_id=principal.tenant_id,
                actor_id=principal.user_id,
                actor_email=principal.email,
            ),
            tenant_id=principal.tenant_id,
        )
        if created:
            metrics.inc("faultlens_reviews_total", decision=data.decision)
        return result

    @api.get("/patches/{patch_id}/reviews")
    def list_reviews(request: Request, patch_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return {"items": s.list_review_events(patch_id, tenant_id=principal.tenant_id)}

    # ── Telemetry Ingestion & Query ───────────────────────────────────────────

    @api.post("/telemetry/logs", status_code=202)
    def ingest_logs(request: Request, batch: LogIngestBatch):
        s, _, _ = _ctx()
        principal = _principal(request, "reviewer")
        entries: list[dict[str, Any]] = []
        if batch.logs:
            entries.extend(item.model_dump() for item in batch.logs)
        if batch.resourceLogs:
            entries.extend(parse_otlp_logs(batch.resourceLogs))
        count = s.store_logs(principal.tenant_id, entries)
        metrics.inc("faultlens_telemetry_ingested_total", value=float(count), kind="log")
        return {"ingested": count}

    @api.post("/telemetry/traces", status_code=202)
    def ingest_traces(request: Request, batch: TraceIngestBatch):
        s, _, _ = _ctx()
        principal = _principal(request, "reviewer")
        entries: list[dict[str, Any]] = []
        if batch.spans:
            entries.extend(item.model_dump() for item in batch.spans)
        if batch.resourceSpans:
            entries.extend(parse_otlp_spans(batch.resourceSpans))
        count = s.store_spans(principal.tenant_id, entries)
        metrics.inc("faultlens_telemetry_ingested_total", value=float(count), kind="span")
        return {"ingested": count}

    @api.get("/telemetry/traces/{trace_id}")
    def get_trace(request: Request, trace_id: str):
        _, _, tel = _ctx()
        principal = _principal(request, "viewer")
        return {
            "trace_id": trace_id,
            "logs": tel.query_logs(principal.tenant_id, trace_id),
            "spans": tel.query_spans(principal.tenant_id, trace_id),
        }

    # ── Webhooks & Repositories ───────────────────────────────────────────────

    @api.post("/webhooks/github", status_code=202)
    async def github_webhook(
        request: Request,
        x_github_event: str = Header(alias="X-GitHub-Event", default=""),
        x_hub_signature_256: str | None = Header(alias="X-Hub-Signature-256", default=None),
    ):
        _check_rate_limit(request, "github_webhook")
        s, _, _ = _ctx()
        if not cfg.github_webhook_secret:
            raise HTTPException(503, "GitHub webhook secret is not configured")
        raw_body = await request.body()
        if not verify_github_signature(raw_body, x_hub_signature_256, cfg.github_webhook_secret):
            raise HTTPException(401, "Invalid webhook signature")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(400, "Invalid JSON payload") from exc
        normalized = parse_github_webhook(x_github_event, payload)
        if not normalized:
            return {"accepted": False, "reason": "event_ignored"}
        repo = normalized["repository"]
        if cfg.allowed_repos and f"{repo['owner']}/{repo['name']}" not in cfg.allowed_repos:
            raise HTTPException(403, "Repository not allowlisted")
        owner_tenant = s.find_tenant_for_repository(repo["owner"], repo["name"])
        with s.db(True) as db:
            item = s.create_alert_incident(
                db,
                tenant_id=owner_tenant,
                actor_id="webhook:github",
                auto_investigate=True,
                **normalized,
            )
        metrics.inc("faultlens_incidents_total", source="github_webhook")
        if cfg.queue_backend == "redis" and job_queue is not None:
            dispatch_outbox_once(s, job_queue, max_attempts=cfg.outbox_max_attempts)
        wake.set()
        return {"accepted": True, "incident_id": item["id"], "display_id": item["display_id"]}

    @api.post("/repositories", status_code=201)
    def register_repo(request: Request, data: RegisterRepository):
        s, _, _ = _ctx()
        principal = _principal(request, "admin")
        try:
            allowed_norm = [validate_repo_path(p) for p in data.allowed_paths]
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return s.register_repository(
            tenant_id=principal.tenant_id,
            actor_id=principal.user_id,
            owner=data.owner,
            name=data.name,
            local_path=data.local_path,
            default_branch=data.default_branch,
            allowed_paths=allowed_norm,
        )

    @api.get("/repositories")
    def list_repos(request: Request):
        s, _, _ = _ctx()
        principal = _principal(request, "viewer")
        return {"items": s.list_repositories(principal.tenant_id)}

    @api.delete("/repositories/{repo_id}")
    def delete_repo(request: Request, repo_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "admin")
        return s.delete_repository(principal.tenant_id, principal.user_id, repo_id)

    # ── Audit Trail & Outbox Operations ───────────────────────────────────────

    @api.get("/audit")
    def list_audit(request: Request, limit: int = Query(100, ge=1, le=500)):
        s, _, _ = _ctx()
        principal = _principal(request, "reviewer")
        return {"items": s.list_audit_events(principal.tenant_id, limit=limit)}

    @api.get("/outbox")
    def list_outbox(
        request: Request,
        status: str | None = Query(None, max_length=32),
        limit: int = Query(100, ge=1, le=500),
    ):
        s, _, _ = _ctx()
        principal = _principal(request, "admin")
        return {"items": s.list_outbox(principal.tenant_id, status=status, limit=limit)}

    @api.post("/outbox/{event_id}/retry")
    def retry_outbox(request: Request, event_id: str):
        s, _, _ = _ctx()
        principal = _principal(request, "admin")
        res = s.retry_outbox(principal.tenant_id, event_id)
        wake.set()
        return res

    @api.post("/admin/retention")
    def run_retention(request: Request, days: int | None = Query(None, ge=1, le=3650)):
        s, _, _ = _ctx()
        _principal(request, "admin")
        return s.run_retention(days=days or cfg.retention_days)

    app.include_router(api)
    return app


app = create_app()
