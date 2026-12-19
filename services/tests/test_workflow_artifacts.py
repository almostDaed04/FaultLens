import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from services.api.lab import FAULTS
from services.api.main import create_app
from services.api.store import Store


class WorkflowArtifactsAndMigrationTests(unittest.TestCase):
    def test_normalized_artifacts_and_review_audit_trail(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = tmp + "/workspace.sqlite3"
            with TestClient(create_app(path, "local")) as client:
                inc = client.post(
                    "/api/v1/incidents",
                    headers={"Idempotency-Key": "art-1"},
                    json={"scenario": "timeout", "auto_investigate": True},
                ).json()
                run_id = inc["latest_run_id"]
                report = None
                for _ in range(200):
                    r = client.get(f"/api/v1/investigations/{run_id}/report")
                    if r.status_code == 200:
                        report = r.json()
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(report)

                ev = client.get(f"/api/v1/investigations/{run_id}/evidence").json()["items"]
                hyps = client.get(f"/api/v1/investigations/{run_id}/hypotheses").json()["items"]
                execs = client.get(f"/api/v1/investigations/{run_id}/executions").json()["items"]
                self.assertEqual({e["kind"] for e in ev}, {"log", "trace", "code", "test"})
                self.assertEqual(len(hyps), 1)
                self.assertEqual(hyps[0]["status"], "verified_for_fixture")
                self.assertEqual({x["phase"] for x in execs}, {"baseline", "patched", "regressions"})

                patch_id = report["patch"]["id"]
                patch_obj = client.get(f"/api/v1/patches/{patch_id}").json()
                self.assertEqual(patch_obj["status"], "proposed")
                diff_text = client.get(f"/api/v1/patches/{patch_id}/diff").text
                self.assertIn("timeout=1.0", diff_text)

                rev = client.post(
                    f"/api/v1/patches/{patch_id}/reviews",
                    headers={"Idempotency-Key": "rev-1"},
                    json={
                        "decision": "approve",
                        "diff_digest": report["patch"]["diff_digest"],
                        "comment": "Verified normalized artifacts and test gates.",
                    },
                )
                self.assertEqual(rev.status_code, 201)
                reviews = client.get(f"/api/v1/patches/{patch_id}/reviews").json()["items"]
                self.assertEqual(len(reviews), 1)
                self.assertEqual(reviews[0]["decision"], "approve")
                self.assertEqual(
                    client.get(f"/api/v1/patches/{patch_id}").json()["status"],
                    "approved",
                )

    def test_legacy_sqlite_schema_auto_migrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = tmp + "/legacy.sqlite3"
            conn = sqlite3.connect(path)
            conn.executescript(
                """
                CREATE TABLE incidents (seq INTEGER PRIMARY KEY, id TEXT UNIQUE, item TEXT, scenario TEXT, observed TEXT);
                CREATE TABLE runs (id TEXT PRIMARY KEY, incident TEXT REFERENCES incidents(id), state TEXT, report TEXT, patch TEXT UNIQUE);
                CREATE TABLE requests (key TEXT PRIMARY KEY, fingerprint TEXT, result TEXT);
                CREATE TABLE reviews (patch TEXT PRIMARY KEY, created TEXT, decision TEXT, digest TEXT, comment TEXT);
                """
            )
            legacy_item = {
                "id": "legacy-1",
                "display_id": "INC-0001",
                "summary": "Legacy incident",
                "service": "payment",
                "severity": "high",
                "status": "detected",
                "environment": "lab",
                "observed_at": "2026-01-01T00:00:00.000Z",
                "updated_at": "2026-01-01T00:00:00.000Z",
                "trace_id": "trace-legacy",
                "occurrences": 1,
                "repository": {"owner": "faultlens-lab", "name": "checkout", "commit_sha": "a" * 40},
                "latest_run_id": None,
                "description": "Migrated from old MVP DB",
            }
            conn.execute(
                "INSERT INTO incidents VALUES (1, 'legacy-1', ?, 'retry', '{}')",
                (json.dumps(legacy_item),),
            )
            conn.commit()
            conn.close()

            store = Store(path)
            self.assertEqual(store.incident("legacy-1")["summary"], "Legacy incident")
            self.assertEqual(len(store.list(10, 2**63 - 1)["items"]), 1)

    def test_llm_suggestion_path_with_mocked_provider(self):
        fault = FAULTS["retry"]
        mock_reply = MagicMock()
        mock_reply.raise_for_status.return_value = None
        mock_reply.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "file": fault.file,
                                "before": fault.regression,
                                "after": fault.original,
                                "explanation": "Restores stable idempotency key lookup so retries reuse the original charge.",
                            }
                        )
                    }
                }
            ]
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "FAULTLENS_MODEL_KEY": "sk-test-fake-key",
                    "FAULTLENS_MODEL": "test-model",
                    "FAULTLENS_MODEL_URL": "https://api.openai.com/v1/chat/completions",
                },
            ),
            patch("services.api.llm.httpx.post", return_value=mock_reply),
            TestClient(create_app(tmp + "/llm.db", "local")) as client,
        ):
            inc = client.post(
                "/api/v1/incidents",
                headers={"Idempotency-Key": "llm-1"},
                json={"scenario": "retry", "auto_investigate": True},
            ).json()
            run_id = inc["latest_run_id"]
            report = None
            for _ in range(200):
                r = client.get(f"/api/v1/investigations/{run_id}/report")
                if r.status_code == 200:
                    report = r.json()
                    break
                time.sleep(0.05)
            self.assertIsNotNone(report)
            self.assertEqual(report["verdict"], "verified_for_fixture")
            self.assertEqual(report["patch"]["source"], "Model-assisted repair")

