"""Transactional outbox dispatcher and job queue backends (in-memory & Redis)."""

from __future__ import annotations

import json
import logging
import queue as py_queue
import threading
from typing import Any, Protocol

from .config import Settings
from .store import Store

logger = logging.getLogger(__name__)


class JobQueue(Protocol):
    backend: str

    def enqueue(self, job: dict[str, Any]) -> None: ...
    def dequeue(self, timeout_s: float = 1.0) -> dict[str, Any] | None: ...
    def depth(self) -> int: ...
    def dead_letter(self, job: dict[str, Any], error: str) -> None: ...
    def ping(self) -> bool: ...


class InMemoryQueue:
    """Thread-safe in-process queue for local single-process development."""

    backend = "memory"

    def __init__(self) -> None:
        self._q: py_queue.Queue[dict[str, Any]] = py_queue.Queue()
        self._dlq: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def enqueue(self, job: dict[str, Any]) -> None:
        self._q.put(job)

    def dequeue(self, timeout_s: float = 1.0) -> dict[str, Any] | None:
        try:
            return self._q.get(timeout=timeout_s)
        except py_queue.Empty:
            return None

    def depth(self) -> int:
        return self._q.qsize()

    def dead_letter(self, job: dict[str, Any], error: str) -> None:
        with self._lock:
            self._dlq.append({"job": job, "error": error})

    def ping(self) -> bool:
        return True


class RedisQueue:
    """Redis list-backed job queue with dead-letter queue for distributed workers."""

    backend = "redis"

    def __init__(self, redis_url: str, queue_key: str, dlq_key: str) -> None:
        try:
            import redis  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Redis queue requires the 'redis' package. Install services/requirements-prod.txt."
            ) from exc
        self._client = redis.Redis.from_url(redis_url, decode_responses=True)
        self.queue_key = queue_key
        self.dlq_key = dlq_key

    def enqueue(self, job: dict[str, Any]) -> None:
        self._client.rpush(self.queue_key, json.dumps(job))

    def dequeue(self, timeout_s: float = 1.0) -> dict[str, Any] | None:
        item = self._client.blpop(self.queue_key, timeout=max(1, int(timeout_s)))
        if not item:
            return None
        _, raw = item
        return json.loads(raw)

    def depth(self) -> int:
        try:
            return int(self._client.llen(self.queue_key))
        except Exception:
            return 0

    def dead_letter(self, job: dict[str, Any], error: str) -> None:
        self._client.rpush(self.dlq_key, json.dumps({"job": job, "error": error}))

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except Exception:
            return False


def build_queue(settings: Settings) -> JobQueue:
    if settings.queue_backend == "redis":
        return RedisQueue(settings.redis_url, settings.redis_queue_key, settings.redis_dlq_key)
    return InMemoryQueue()


def dispatch_outbox_once(store: Store, job_queue: JobQueue, max_attempts: int = 5) -> int:
    """Publish pending transactional outbox rows to the configured job queue."""
    dispatched = 0
    for event in store.pending_outbox(limit=50):
        try:
            job_queue.enqueue(
                {
                    "event_id": event["id"],
                    "topic": event["topic"],
                    "tenant_id": event["tenant_id"],
                    "payload": event["payload"],
                }
            )
            store.mark_outbox_dispatched(event["id"])
            dispatched += 1
        except Exception as exc:
            logger.warning("Failed to dispatch outbox event %s: %s", event["id"], exc)
            store.mark_outbox_failed(event["id"], str(exc), max_attempts=max_attempts)
    return dispatched

