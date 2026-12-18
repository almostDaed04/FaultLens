"""Lightweight Prometheus exposition metrics and structured logging helpers."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict
from typing import Any

from .security import redact_obj


class MetricsRegistry:
    """Thread-safe in-process Prometheus metrics registry (no external dependency)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._duration_sum: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._duration_count: dict[tuple[str, tuple[tuple[str, str], ...]], int] = defaultdict(int)
        self._help: dict[str, tuple[str, str]] = {
            "faultlens_http_requests_total": ("counter", "Total HTTP requests handled by FastAPI."),
            "faultlens_http_request_duration_seconds": (
                "summary",
                "HTTP request duration in seconds.",
            ),
            "faultlens_incidents_total": ("counter", "Total incidents created."),
            "faultlens_investigations_total": ("counter", "Total investigations queued or finished."),
            "faultlens_reviews_total": ("counter", "Total patch review decisions recorded."),
            "faultlens_outbox_pending": ("gauge", "Number of pending transactional outbox events."),
            "faultlens_queue_depth": ("gauge", "Current queued investigation count."),
            "faultlens_telemetry_ingested_total": (
                "counter",
                "Total redacted telemetry records ingested.",
            ),
        }

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._counters[key] += value

    def set_gauge(self, name: str, value: float, **labels: str) -> None:
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._gauges[key] = value

    def observe_duration(self, name: str, seconds: float, **labels: str) -> None:
        key = (name, tuple(sorted(labels.items())))
        with self._lock:
            self._duration_sum[key] += seconds
            self._duration_count[key] += 1

    @staticmethod
    def _fmt_labels(labels: tuple[tuple[str, str], ...]) -> str:
        if not labels:
            return ""
        parts = []
        for k, v in labels:
            escaped = str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            parts.append(f'{k}="{escaped}"')
        return "{" + ",".join(parts) + "}"

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            emitted: set[str] = set()
            for (name, labels), val in sorted(self._counters.items()):
                if name not in emitted:
                    mtype, desc = self._help.get(name, ("counter", name))
                    lines.append(f"# HELP {name} {desc}")
                    lines.append(f"# TYPE {name} {mtype}")
                    emitted.add(name)
                lines.append(f"{name}{self._fmt_labels(labels)} {val:g}")
            for (name, labels), val in sorted(self._gauges.items()):
                if name not in emitted:
                    mtype, desc = self._help.get(name, ("gauge", name))
                    lines.append(f"# HELP {name} {desc}")
                    lines.append(f"# TYPE {name} {mtype}")
                    emitted.add(name)
                lines.append(f"{name}{self._fmt_labels(labels)} {val:g}")
            for (name, labels), total in sorted(self._duration_sum.items()):
                if name not in emitted:
                    mtype, desc = self._help.get(name, ("summary", name))
                    lines.append(f"# HELP {name} {desc}")
                    lines.append(f"# TYPE {name} {mtype}")
                    emitted.add(name)
                lbl = self._fmt_labels(labels)
                count = self._duration_count[(name, labels)]
                lines.append(f"{name}_sum{lbl} {total:.6f}")
                lines.append(f"{name}_count{lbl} {count}")
        return "\n".join(lines) + ("\n" if lines else "")


class JsonFormatter(logging.Formatter):
    """Structured JSON log formatter with automatic secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(redact_obj(payload), default=str)


def configure_logging(json_logs: bool = False) -> None:
    if not json_logs:
        return
    root = logging.getLogger()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]
    root.setLevel(logging.INFO)

