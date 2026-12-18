"""Loopback-only hackathon API. Start one Uvicorn process per workspace."""

import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .lab import Runner, trigger
from .store import Store
from .workflow import investigate

Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]
ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Checkout(Input):
    scenario: Literal["retry", "timeout", "schema"]
    auto_investigate: bool = True


class Start(Input):
    repository_revision: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class Review(Input):
    decision: Literal["approve", "reject"]
    diff_digest: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    comment: Annotated[str, StringConstraints(min_length=8, max_length=2000)]


def create_app(path=None, mode=None):
    location = path or os.environ.get("FAULTLENS_DB", ".faultlens/workspace.sqlite3")
    stop, wake = threading.Event(), threading.Event()
    deployments = threading.BoundedSemaphore(2)

    def worker():
        while not stop.is_set():
            wake.wait(2)
            wake.clear()
            try:
                for run_id in store.pending():
                    if stop.is_set():
                        return
                    inputs = store.inputs(run_id)
                    if inputs:
                        investigate(*inputs, runner, store.save)
            except Exception:
                logging.exception("Could not process pending investigations")

    @asynccontextmanager
    async def lifespan(app):
        nonlocal store, runner
        store = Store(Path(location))
        runner = Runner(mode or os.getenv("FAULTLENS_RUNNER", "local"))
        stop.clear()
        wake.set()
        thread = threading.Thread(target=worker, daemon=True, name="checkout-investigator")
        thread.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            thread.join(timeout=45)

    store = runner = None
    app = FastAPI(title="FaultLens Checkout Lab", version="1.0.0", lifespan=lifespan)
    api = APIRouter(prefix="/api/v1")

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.client is None or request.client.host not in {"127.0.0.1", "::1", "testclient"}:
            return JSONResponse({"detail": "Loopback access only"}, 403)
        if request.headers.get("origin") not in (None, *ORIGINS, "http://127.0.0.1:8000",
                                                  "http://localhost:8000"):
            return JSONResponse({"detail": "Unknown origin"}, 403)
        return await call_next(request)

    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True,
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type", "Idempotency-Key"])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @api.get("/health")
    def health():
        return dict(status="ok", runner=runner.mode, identity=runner.identity,
                    model_configured=bool(os.getenv("FAULTLENS_MODEL_KEY") and os.getenv("FAULTLENS_MODEL")),
                    checkout_lab=True)

    @api.get("/incidents")
    def incidents(limit: int = Query(100, ge=1, le=100),
                  cursor: int = Query(2**63 - 1, gt=0, le=2**63 - 1)):
        return store.list(limit, cursor)

    @api.get("/incidents/{incident_id}")
    def incident(incident_id: str):
        return store.incident(incident_id)

    @api.post("/incidents", status_code=201)
    def checkout(data: Checkout, key: Key):
        # Only server-owned fixtures are executable. Never accept URLs, patches or commands.
        if not deployments.acquire(blocking=False):
            raise HTTPException(429, "Checkout lab busy")
        try:
            revision, observed = trigger(data.scenario, runner)
            item, created = store.once(key, ["checkout", data.model_dump()],
                lambda db: store.create(db, data.scenario, revision, observed, data.auto_investigate))
            if created and data.auto_investigate:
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
    def start(incident_id: str, data: Start, key: Key):
        result, created = store.once(key, ["start", incident_id, data.repository_revision],
                                     lambda db: store.queue(db, incident_id, data.repository_revision))
        if created:
            wake.set()
        return result

    @api.get("/investigations/{run_id}")
    def get_run(run_id: str):
        return store.read_run(run_id)

    @api.get("/investigations/{run_id}/report")
    def get_report(run_id: str):
        return store.read_run(run_id, report=True)

    @api.post("/patches/{patch_id}/reviews", status_code=201)
    def review(patch_id: str, data: Review, key: Key):
        result, _ = store.once(key, ["review", patch_id, data.model_dump()],
                               lambda db: store.review(db, patch_id, data))
        return result

    app.include_router(api)
    return app


app = create_app()
