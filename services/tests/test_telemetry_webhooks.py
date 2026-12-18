import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from services.api.config import Settings
from services.api.lab import git
from services.api.main import create_app


class TelemetryWebhookAndRepoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.repo_dir = self.tmp / "sample-service"
        self.repo_dir.mkdir()
        (self.repo_dir / "app.py").write_text("def handle():\n    return 200\n", encoding="utf-8")
        git(self.repo_dir, "init", "-q")
        git(self.repo_dir, "add", "app.py")
        git(self.repo_dir, "commit", "-qm", "Initial commit")
        (self.repo_dir / "app.py").write_text("def handle():\n    return 500\n", encoding="utf-8")
        git(self.repo_dir, "commit", "-qam", "Introduce bug")
        self.bad_sha = git(self.repo_dir, "rev-parse", "HEAD").strip()

        self.settings = Settings(
            db_path=str(self.tmp / "tel.db"),
            auth_mode="local",
            github_webhook_secret="whsec-test-secret",
            allowed_repos=["acme/sample-service"],
            loopback_only=True,
        )
        self.client = self.enterContext(TestClient(create_app(settings=self.settings)))

    def _wait_report(self, run_id: str) -> dict:
        for _ in range(150):
            res = self.client.get(f"/api/v1/investigations/{run_id}/report")
            if res.status_code == 200:
                return res.json()
            time.sleep(0.05)
        self.fail("External investigation report was not produced")

    def test_otlp_telemetry_ingestion_and_secret_redaction(self):
        res = self.client.post(
            "/api/v1/telemetry/logs",
            json={
                "resourceLogs": [
                    {
                        "resource": {
                            "attributes": [{"key": "service.name", "value": {"stringValue": "billing"}}]
                        },
                        "scopeLogs": [
                            {
                                "logRecords": [
                                    {
                                        "traceId": "trace-otlp-1",
                                        "spanId": "span-1",
                                        "severityText": "ERROR",
                                        "timeUnixNano": "1734500000000000000",
                                        "body": {
                                            "stringValue": "upstream failed token=super-secret-value"
                                        },
                                    }
                                ]
                            }
                        ],
                    }
                ]
            },
        )
        self.assertEqual(res.status_code, 202, res.text)
        self.assertEqual(res.json()["ingested"], 1)

        sp_res = self.client.post(
            "/api/v1/telemetry/traces",
            json={
                "resourceSpans": [
                    {
                        "resource": {
                            "attributes": [{"key": "service.name", "value": {"stringValue": "billing"}}]
                        },
                        "scopeSpans": [
                            {
                                "spans": [
                                    {
                                        "traceId": "trace-otlp-1",
                                        "spanId": "span-1",
                                        "name": "POST /charge",
                                        "startTimeUnixNano": "1734500000000000000",
                                        "endTimeUnixNano": "1734500000120000000",
                                        "status": {"code": 2},
                                        "attributes": [
                                            {"key": "http.status_code", "value": {"intValue": 500}}
                                        ],
                                    }
                                ]
                            }
                        ],
                    }
                ]
            },
        )
        self.assertEqual(sp_res.status_code, 202, sp_res.text)
        trace = self.client.get("/api/v1/telemetry/traces/trace-otlp-1").json()
        self.assertEqual(len(trace["logs"]), 1)
        self.assertNotIn("super-secret-value", trace["logs"][0]["event"])
        self.assertEqual(len(trace["spans"]), 1)
        self.assertEqual(trace["spans"][0]["status"], "error")

    def test_github_webhook_repo_inspection_and_metrics(self):
        # Register repo for local pinned Git inspection.
        reg = self.client.post(
            "/api/v1/repositories",
            json={
                "owner": "acme",
                "name": "sample-service",
                "local_path": str(self.repo_dir),
                "allowed_paths": ["app.py"],
            },
        )
        self.assertEqual(reg.status_code, 201, reg.text)

        # Seed matching telemetry for the webhook trace.
        payload = {
            "action": "completed",
            "repository": {"name": "sample-service", "owner": {"login": "acme"}},
            "workflow_run": {
                "id": 999,
                "name": "pytest",
                "conclusion": "failure",
                "head_sha": self.bad_sha,
            },
        }
        raw = json.dumps(payload).encode("utf-8")

        # Bad signature rejected.
        bad = self.client.post(
            "/api/v1/webhooks/github",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": "sha256=invalid",
            },
        )
        self.assertEqual(bad.status_code, 401)

        sig = "sha256=" + hmac.new(b"whsec-test-secret", raw, hashlib.sha256).hexdigest()
        ok = self.client.post(
            "/api/v1/webhooks/github",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": sig,
            },
        )
        self.assertEqual(ok.status_code, 202, ok.text)
        inc_id = ok.json()["incident_id"]

        # Re-delivering same webhook deduplicates and increments occurrences.
        dup = self.client.post(
            "/api/v1/webhooks/github",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": sig,
            },
        )
        self.assertEqual(dup.status_code, 202)
        inc = self.client.get(f"/api/v1/incidents/{inc_id}").json()
        self.assertEqual(inc["occurrences"], 2)

        report = self._wait_report(inc["latest_run_id"])
        self.assertEqual(report["verdict"], "needs_review")
        self.assertTrue(any(ev["kind"] == "code" for ev in report["evidence"]))
        self.assertTrue(len(report["hypotheses"]) >= 1)

        # Readiness & Prometheus metrics endpoints work.
        ready = self.client.get("/api/v1/ready")
        self.assertEqual(ready.status_code, 200)
        self.assertTrue(ready.json()["ready"])
        metrics = self.client.get("/metrics")
        self.assertEqual(metrics.status_code, 200)
        self.assertIn("faultlens_http_requests_total", metrics.text)

        # Audit trail and outbox visibility work.
        audit = self.client.get("/api/v1/audit").json()["items"]
        self.assertTrue(any(a["action"] == "repository.registered" for a in audit))
        outbox = self.client.get("/api/v1/outbox").json()["items"]
        self.assertTrue(len(outbox) >= 1)

