import hashlib
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from services.api.config import Settings, load_dotenv_file
from services.api.lab import Runner, git, trigger
from services.api.llm import _chat_json, propose_external_patch, propose_hypotheses
from services.api.main import create_app
from services.api.queue import InMemoryQueue, dispatch_outbox_once
from services.api.security import RateLimiter, create_access_token
from services.api.store import Store
from services.api.telemetry import TelemetryConnector
from services.api.worker import process_run


class WorkerLlmAndHardeningTests(unittest.TestCase):
    def test_outbox_dispatcher_and_process_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(db_path=tmp + "/w.db", run_embedded_worker=False)
            store = Store(settings.db_path)
            runner = Runner("local")
            telemetry = TelemetryConnector(store)
            q = InMemoryQueue()
            rev, obs = trigger("schema", runner)
            with store.db(True) as db:
                item = store.create(db, "schema", rev, obs, auto=True)
            self.assertEqual(dispatch_outbox_once(store, q), 1)
            job = q.dequeue(timeout_s=0.1)
            self.assertIsNotNone(job)
            run_id = job["payload"]["run_id"]
            self.assertTrue(process_run(run_id, store, runner, telemetry, settings))
            report = store.read_run(run_id, report=True)
            self.assertEqual(report["verdict"], "verified_for_fixture")

    def test_propose_hypotheses_and_external_patch_guards(self):
        hyp_reply = MagicMock()
        hyp_reply.raise_for_status.return_value = None
        hyp_reply.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "hypotheses": [
                                    {
                                        "claim": "Timeout budget dropped below payment latency.",
                                        "confidence": 0.91,
                                        "supporting_ids": ["ev-1", "ev-fake"],
                                        "counter_ids": [],
                                    }
                                ]
                            }
                        )
                    }
                }
            ]
        }
        with (
            patch.dict(
                os.environ,
                {
                    "FAULTLENS_MODEL_KEY": "sk-test",
                    "FAULTLENS_MODEL": "m",
                    "FAULTLENS_MODEL_URL": "https://api.openai.com/v1/chat/completions",
                },
            ),
            patch("services.api.llm.httpx.post", return_value=hyp_reply) as mock_post,
        ):
            hyps, source = propose_hypotheses(
                summary="timeout",
                evidence_items=[
                    {"id": "ev-1", "kind": "log", "service": "order", "excerpt": "token=secret123"}
                ],
                fallback_claim="Fallback claim text",
            )
            self.assertEqual(source, "model")
            self.assertEqual(hyps[0]["supporting_ids"], ["ev-1"])
            sent_prompt = mock_post.call_args.kwargs["json"]["messages"][0]["content"]
            self.assertNotIn("secret123", sent_prompt)

        good_diff = "--- a/app.py\n+++ b/app.py\n@@ -1,1 +1,1 @@\n-return 500\n+return 200\n"
        bad_patch_reply = MagicMock()
        bad_patch_reply.raise_for_status.return_value = None
        bad_patch_reply.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"explanation": "Touches disallowed file outside scope.", "unified_diff": good_diff}
                        )
                    }
                }
            ]
        }
        with (
            patch.dict(
                os.environ,
                {
                    "FAULTLENS_MODEL_KEY": "sk-test",
                    "FAULTLENS_MODEL": "m",
                    "FAULTLENS_MODEL_URL": "https://api.openai.com/v1/chat/completions",
                },
            ),
            patch("services.api.llm.httpx.post", return_value=bad_patch_reply),
        ):
            patch_text, _, src = propose_external_patch(
                summary="500 error",
                diff_context=good_diff,
                logs=[],
                allowed_paths=["other.py"],
            )
            self.assertIsNone(patch_text)
            self.assertEqual(src, "model-rejected")

    def test_workflow_bounded_retry_edge(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(db_path=tmp + "/retry.db", run_embedded_worker=False)
            store = Store(settings.db_path)
            runner = Runner("local")
            telemetry = TelemetryConnector(store)
            rev, obs = trigger("retry", runner)
            with store.db(True) as db:
                item = store.create(db, "retry", rev, obs, auto=True)
            run_id = item["latest_run_id"]
            real_exec = Runner.execute
            calls = {"baseline": 0}

            def flaky_once(self_runner, root, case):
                gate, row = real_exec(self_runner, root, case)
                if case == "retry" and calls["baseline"] == 0:
                    calls["baseline"] += 1
                    gate["matched_expected_failure"] = False
                elif case == "retry":
                    calls["baseline"] += 1
                return gate, row

            with patch.object(Runner, "execute", flaky_once):
                process_run(run_id, store, runner, telemetry, settings)
            report = store.read_run(run_id, report=True)
            self.assertEqual(report["verdict"], "verified_for_fixture")
            # 2 baseline calls (1 mismatched + 1 retry succeeded) + 1 patched verification call on case="retry".
            self.assertEqual(calls["baseline"], 3)

    def test_jwt_logout_rate_limit_webhook_tenant_retention_and_sse(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "svc"
            repo_dir.mkdir()
            (repo_dir / "app.py").write_text("x = 1\n", encoding="utf-8")
            git(repo_dir, "init", "-q")
            git(repo_dir, "add", "app.py")
            git(repo_dir, "commit", "-qm", "init")
            sha = git(repo_dir, "rev-parse", "HEAD").strip()

            settings = Settings(
                db_path=tmp + "/hard.db",
                auth_mode="required",
                jwt_secret="hardening-secret-key-0123456789abcdef",
                github_webhook_secret="whsec-route",
                rate_limit_per_min=4,
                run_embedded_worker=False,
            )
            with TestClient(create_app(settings=settings)) as client:
                reg = client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "owner@tenant.test",
                        "password": "very-strong-password",
                        "tenant_name": "Acme Corp",
                        "role": "admin",
                    },
                )
                self.assertEqual(reg.status_code, 201)
                token = reg.json()["access_token"]
                tenant_id = reg.json()["user"]["tenant_id"]
                headers = {"Authorization": f"Bearer {token}"}

                # Register repo under Acme Corp tenant.
                r_res = client.post(
                    "/api/v1/repositories",
                    headers=headers,
                    json={
                        "owner": "acme",
                        "name": "svc",
                        "local_path": str(repo_dir),
                        "allowed_paths": ["app.py"],
                    },
                )
                self.assertEqual(r_res.status_code, 201)

                # GitHub webhook routes to Acme Corp tenant!
                body = json.dumps(
                    {
                        "action": "completed",
                        "repository": {"owner": {"login": "acme"}, "name": "svc"},
                        "workflow_run": {
                            "id": 77,
                            "name": "tests",
                            "conclusion": "failure",
                            "head_sha": sha,
                        },
                    }
                ).encode()
                sig = "sha256=" + hmac.new(b"whsec-route", body, hashlib.sha256).hexdigest()
                wh = client.post(
                    "/api/v1/webhooks/github",
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        "X-GitHub-Event": "workflow_run",
                        "X-Hub-Signature-256": sig,
                    },
                )
                self.assertEqual(wh.status_code, 202)
                inc_id = wh.json()["incident_id"]
                self.assertEqual(
                    client.get(f"/api/v1/incidents/{inc_id}", headers=headers).status_code,
                    200,
                )

                # SSE stream returns update event.
                with client.stream(
                    "GET",
                    f"/api/v1/incidents/{inc_id}/stream?max_events=1",
                    headers=headers,
                ) as resp:
                    self.assertEqual(resp.status_code, 200)
                    chunk = "".join(resp.iter_text())
                    self.assertIn("event: update", chunk)

                # Retention endpoint works for admin.
                ret = client.post("/api/v1/admin/retention?days=30", headers=headers)
                self.assertEqual(ret.status_code, 200)
                self.assertIn("revoked_tokens_deleted", ret.json())

                # Logout revokes JWT immediately.
                self.assertEqual(client.post("/api/v1/auth/logout", headers=headers).status_code, 200)
                self.assertEqual(client.get("/api/v1/auth/me", headers=headers).status_code, 401)

                # Rate limiter blocks burst login attempts.
                statuses = [
                    client.post(
                        "/api/v1/auth/login",
                        json={"email": "owner@tenant.test", "password": "wrong"},
                    ).status_code
                    for _ in range(5)
                ]
                self.assertIn(429, statuses)

                # Direct RateLimiter sanity check.
                rl = RateLimiter(max_per_window=2, window_s=60)
                self.assertTrue(rl.allow("k"))
                self.assertTrue(rl.allow("k"))
                self.assertFalse(rl.allow("k"))
                # Fresh token for same tenant still works.
                fresh = create_access_token(
                    secret=settings.jwt_secret,
                    subject="u2",
                    tenant_id=tenant_id,
                    role="viewer",
                    email="v@tenant.test",
                )
                self.assertEqual(
                    client.get("/api/v1/incidents", headers={"Authorization": f"Bearer {fresh}"}).status_code,
                    200,
                )

    def test_load_dotenv_and_gemini_interactions_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "# comment\n"
                "FL_TEST_NEW=\"hello-world\"\n"
                "FL_TEST_EXISTING='should-not-override'\n"
                "export FL_TEST_EXPORT=42\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"FL_TEST_EXISTING": "kept"}, clear=False):
                os.environ.pop("FL_TEST_NEW", None)
                os.environ.pop("FL_TEST_EXPORT", None)
                count = load_dotenv_file(env_file)
                self.assertEqual(count, 2)
                self.assertEqual(os.environ["FL_TEST_NEW"], "hello-world")
                self.assertEqual(os.environ["FL_TEST_EXISTING"], "kept")
                self.assertEqual(os.environ["FL_TEST_EXPORT"], "42")

        reply = MagicMock()
        reply.raise_for_status.return_value = None
        reply.json.return_value = {
            "id": "int_1",
            "status": "completed",
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": "```json\n{\"ok\": true}\n```",
                        }
                    ],
                }
            ],
        }
        with (
            patch.dict(
                os.environ,
                {
                    "FAULTLENS_MODEL_KEY": "AIza-fake-key",
                    "FAULTLENS_MODEL": "gemini-4-hydrogen",
                    "FAULTLENS_MODEL_URL": "https://generativelanguage.googleapis.com/v1beta/interactions",
                },
            ),
            patch("services.api.llm.httpx.post", return_value=reply) as mock_post,
        ):
            text = _chat_json("Return JSON")
            self.assertEqual(text, '{"ok": true}')
            args, kwargs = mock_post.call_args
            self.assertEqual(
                args[0],
                "https://generativelanguage.googleapis.com/v1beta/interactions",
            )
            self.assertEqual(kwargs["headers"]["x-goog-api-key"], "AIza-fake-key")
            self.assertNotIn("Authorization", kwargs["headers"])
            self.assertEqual(kwargs["json"]["model"], "gemini-4-hydrogen")
            self.assertIn("Return JSON", kwargs["json"]["input"])
