"""Standalone dispatcher and investigation worker for distributed deployments."""

from __future__ import annotations

import logging
import signal
import sys
import threading

from .config import Settings
from .lab import Runner
from .metrics import configure_logging
from .queue import JobQueue, build_queue, dispatch_outbox_once
from .store import Store
from .telemetry import TelemetryConnector
from .workflow import investigate

logger = logging.getLogger(__name__)


def process_run(
    run_id: str,
    store: Store,
    runner: Runner,
    telemetry: TelemetryConnector,
    settings: Settings,
) -> bool:
    inputs = store.inputs(run_id)
    if not inputs:
        return False
    item, case, observed, run = inputs
    repo_record = None
    if case == "external":
        tenant_id = item.get("_tenant_id", "default")
        repo = item.get("repository", {})
        repo_record = store.get_repository(tenant_id, repo.get("owner", ""), repo.get("name", ""))
    investigate(
        item,
        case,
        observed,
        run,
        runner,
        store.save,
        telemetry=telemetry,
        repo_record=repo_record,
        max_patch_bytes=settings.max_patch_bytes,
    )
    return True


def run_dispatcher_loop(
    store: Store,
    job_queue: JobQueue,
    settings: Settings,
    stop: threading.Event,
) -> None:
    while not stop.is_set():
        try:
            dispatch_outbox_once(store, job_queue, max_attempts=settings.outbox_max_attempts)
        except Exception:
            logger.exception("Outbox dispatcher cycle failed")
        stop.wait(settings.outbox_poll_interval_s)


def run_worker_loop(
    store: Store,
    runner: Runner,
    telemetry: TelemetryConnector,
    job_queue: JobQueue,
    settings: Settings,
    stop: threading.Event,
) -> None:
    while not stop.is_set():
        job = job_queue.dequeue(timeout_s=1.0)
        if not job:
            continue
        run_id = job.get("payload", {}).get("run_id") or job.get("run_id")
        if not run_id:
            continue
        try:
            process_run(run_id, store, runner, telemetry, settings)
        except Exception as exc:
            logger.exception("Worker failed processing run %s", run_id)
            job_queue.dead_letter(job, str(exc))


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    mode = args[0] if args else "worker"
    settings = Settings.from_env()
    configure_logging(settings.log_json)
    store = Store(path=settings.db_path, database_url=settings.database_url)
    job_queue = build_queue(settings)
    stop = threading.Event()

    def _handle_stop(signum: int, frame: object) -> None:
        logger.info("Received signal %s; shutting down cleanly", signum)
        stop.set()

    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    if mode == "dispatcher":
        logger.info("Starting FaultLens outbox dispatcher (queue=%s)", job_queue.backend)
        run_dispatcher_loop(store, job_queue, settings, stop)
        return 0

    runner = Runner(settings.runner_mode)
    telemetry = TelemetryConnector(
        store,
        loki_url=settings.loki_url,
        jaeger_url=settings.jaeger_url,
        timeout_s=settings.telemetry_timeout_s,
    )
    logger.info(
        "Starting FaultLens worker (db=%s queue=%s runner=%s)",
        store.backend,
        job_queue.backend,
        runner.mode,
    )
    # Catch up any unfinished runs from a previous worker crash.
    for run_id in store.pending():
        if stop.is_set():
            break
        try:
            process_run(run_id, store, runner, telemetry, settings)
        except Exception:
            logger.exception("Startup recovery failed for run %s", run_id)
    run_worker_loop(store, runner, telemetry, job_queue, settings, stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

