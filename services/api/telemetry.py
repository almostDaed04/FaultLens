"""Telemetry connectors (local DB, Loki, Jaeger) and OTLP/JSON ingestion parsers."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from .security import redact_obj
from .store import Store

logger = logging.getLogger(__name__)


def _ns_to_iso(ns_value: Any) -> str:
    try:
        ns = int(ns_value)
        dt = datetime.fromtimestamp(ns / 1_000_000_000, tz=timezone.utc)
        return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except Exception:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _extract_otlp_attrs(attrs: list[dict[str, Any]] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in attrs or []:
        key = item.get("key")
        val_obj = item.get("value", {})
        if not key or not isinstance(val_obj, dict):
            continue
        for vtype in ("stringValue", "intValue", "doubleValue", "boolValue"):
            if vtype in val_obj:
                out[key] = val_obj[vtype]
                break
    return out


def parse_otlp_logs(resource_logs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parse OTLP/HTTP JSON resourceLogs into FaultLens structured log entries."""
    entries: list[dict[str, Any]] = []
    for rlog in resource_logs:
        res_attrs = _extract_otlp_attrs(rlog.get("resource", {}).get("attributes"))
        default_service = str(res_attrs.get("service.name", "unknown"))
        for slog in rlog.get("scopeLogs", []):
            for record in slog.get("logRecords", []):
                attrs = _extract_otlp_attrs(record.get("attributes"))
                body = record.get("body", {})
                message = body.get("stringValue") if isinstance(body, dict) else str(body)
                trace_id = str(record.get("traceId") or attrs.get("trace_id") or "")
                if not trace_id:
                    continue
                severity = str(record.get("severityText") or "INFO").upper()
                if severity not in {"DEBUG", "INFO", "WARN", "ERROR", "FATAL"}:
                    severity = "INFO"
                entries.append(
                    redact_obj(
                        {
                            "trace_id": trace_id,
                            "span_id": str(record.get("spanId") or attrs.get("span_id") or ""),
                            "service": str(attrs.get("service") or default_service),
                            "level": severity,
                            "event": str(message or attrs.get("event") or "otlp_log")[:200],
                            "observed_at": _ns_to_iso(record.get("timeUnixNano")),
                            "attributes": attrs,
                        }
                    )
                )
    return entries


def parse_otlp_spans(resource_spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parse OTLP/HTTP JSON resourceSpans into FaultLens structured span entries."""
    entries: list[dict[str, Any]] = []
    for rspan in resource_spans:
        res_attrs = _extract_otlp_attrs(rspan.get("resource", {}).get("attributes"))
        default_service = str(res_attrs.get("service.name", "unknown"))
        for sspan in rspan.get("scopeSpans", []):
            raw_spans = sspan.get("spans", [])
            min_start = min(
                (int(s.get("startTimeUnixNano", 0)) for s in raw_spans if s.get("startTimeUnixNano")),
                default=0,
            )
            for sp in raw_spans:
                trace_id = str(sp.get("traceId") or "")
                span_id = str(sp.get("spanId") or "")
                if not trace_id or not span_id:
                    continue
                start_ns = int(sp.get("startTimeUnixNano") or min_start)
                end_ns = int(sp.get("endTimeUnixNano") or start_ns)
                attrs = _extract_otlp_attrs(sp.get("attributes"))
                status_obj = sp.get("status", {})
                status_code = status_obj.get("code") if isinstance(status_obj, dict) else 0
                http_status = attrs.get("http.status_code") or attrs.get("http.response.status_code")
                is_err = status_code == 2 or (isinstance(http_status, int) and http_status >= 400)
                parent_id = str(sp.get("parentSpanId") or "")
                entries.append(
                    redact_obj(
                        {
                            "id": span_id,
                            "trace_id": trace_id,
                            "parent_id": parent_id,
                            "service": default_service,
                            "name": str(sp.get("name") or "span")[:200],
                            "depth": 0 if not parent_id else 1,
                            "offset_ms": round(max(0, start_ns - min_start) / 1_000_000, 2),
                            "duration_ms": round(max(0, end_ns - start_ns) / 1_000_000, 2),
                            "status": "error" if is_err else "ok",
                            "http_status": int(http_status) if isinstance(http_status, (int, float)) else None,
                            "observed_at": _ns_to_iso(start_ns),
                            "attributes": attrs,
                        }
                    )
                )
    return entries


class TelemetryConnector:
    """Unified telemetry query client across local DB, Loki, and Jaeger."""

    def __init__(
        self,
        store: Store,
        *,
        loki_url: str = "",
        jaeger_url: str = "",
        timeout_s: float = 5.0,
    ) -> None:
        self.store = store
        self.loki_url = loki_url.rstrip("/")
        self.jaeger_url = jaeger_url.rstrip("/")
        self.timeout_s = timeout_s

    def query_logs(
        self,
        tenant_id: str,
        trace_id: str,
        *,
        service: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        logs = self.store.query_logs(tenant_id, trace_id, service=service, limit=limit)
        if self.loki_url:
            logs.extend(self._query_loki(trace_id, service=service, limit=limit))
        return redact_obj(logs[:limit])

    def query_spans(
        self,
        tenant_id: str,
        trace_id: str,
        *,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        spans = self.store.query_spans(tenant_id, trace_id, limit=limit)
        if self.jaeger_url:
            spans.extend(self._query_jaeger(trace_id))
        return redact_obj(spans[:limit])

    def _query_loki(
        self,
        trace_id: str,
        *,
        service: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        selector = f'{{service="{service}"}}' if service else '{service=~".+"}'
        query = f'{selector} |= "{trace_id}"'
        try:
            resp = httpx.get(
                f"{self.loki_url}/loki/api/v1/query_range",
                params={"query": query, "limit": str(limit)},
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
            data = resp.json().get("data", {}).get("result", [])
        except Exception as exc:
            logger.warning("Loki query failed for trace %s: %s", trace_id, exc)
            return []
        entries: list[dict[str, Any]] = []
        for stream in data:
            labels = stream.get("stream", {})
            for ts_ns, line in stream.get("values", []):
                entries.append(
                    {
                        "at": _ns_to_iso(ts_ns),
                        "trace_id": trace_id,
                        "service": labels.get("service", "unknown"),
                        "level": labels.get("level", "INFO"),
                        "event": line[:500],
                    }
                )
        return entries

    def _query_jaeger(self, trace_id: str) -> list[dict[str, Any]]:
        try:
            resp = httpx.get(
                f"{self.jaeger_url}/api/traces/{trace_id}",
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
            traces = resp.json().get("data", [])
        except Exception as exc:
            logger.warning("Jaeger query failed for trace %s: %s", trace_id, exc)
            return []
        if not traces:
            return []
        trace = traces[0]
        processes = trace.get("processes", {})
        raw_spans = trace.get("spans", [])
        if not raw_spans:
            return []
        min_start = min(sp.get("startTime", 0) for sp in raw_spans)
        normalized: list[dict[str, Any]] = []
        for sp in raw_spans:
            proc = processes.get(sp.get("processID", ""), {})
            tags = {t.get("key"): t.get("value") for t in sp.get("tags", []) if isinstance(t, dict)}
            refs = sp.get("references", [])
            parent_id = refs[0].get("spanID", "") if refs else ""
            has_error = bool(tags.get("error")) or int(tags.get("http.status_code", 200) or 200) >= 400
            normalized.append(
                {
                    "id": sp.get("spanID", ""),
                    "trace_id": trace_id,
                    "parent_id": parent_id,
                    "service": proc.get("serviceName", "unknown"),
                    "name": sp.get("operationName", "span"),
                    "depth": 0 if not parent_id else 1,
                    "offset_ms": round(max(0, sp.get("startTime", min_start) - min_start) / 1000.0, 2),
                    "duration_ms": round(max(0, sp.get("duration", 0)) / 1000.0, 2),
                    "status": "error" if has_error else "ok",
                    "http_status": tags.get("http.status_code"),
                }
            )
        return sorted(normalized, key=lambda s: s["offset_ms"])

