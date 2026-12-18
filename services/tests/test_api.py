import os
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.api.lab import FAULTS, Runner, digest
from services.api.main import create_app
from services.api.store import Store


class CheckoutAPI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = temp.name + "/workspace.db"
        env = patch.dict(os.environ, {"FAULTLENS_MODEL_KEY": "", "FAULTLENS_MODEL": ""})
        env.start()
        self.addCleanup(env.stop)
        self.client = self.enterContext(TestClient(create_app(self.path, "local")))

    def post(self, path, key, body, status=201):
        res = self.client.post("/api/v1/" + path, json=body, headers={"Idempotency-Key": key})
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def report(self, run):
        for _ in range(200):
            response = self.client.get(f"/api/v1/investigations/{run}/report")
            if response.status_code == 200:
                return response.json()
            self.assertEqual(response.status_code, 409)
            time.sleep(.1)
        self.fail("Worker failed to persist a report")

    def test_three_checkout_regressions(self):
        for case, fault in FAULTS.items():
            with self.subTest(case=case):
                item = self.post("incidents", case, {"scenario": case})
                report = self.report(item["latest_run_id"])
                self.assertEqual(report["verdict"], "verified_for_fixture")
                self.assertEqual({e["kind"] for e in report["evidence"]}, {"log","trace","code","test"})
                self.assertEqual({e["trace_id"] for e in report["evidence"]}, {item["trace_id"]})
                self.assertEqual({s["service"] for s in report["spans"]}, {"user","payment","order"})
                v = report["verification"]
                self.assertEqual(v["baseline"]["exit_code"], 1)
                self.assertIn(fault.signature, v["baseline"]["output"])
                self.assertTrue(v["patched"]["passed"] and v["regressions"]["passed"])
                proposal = report["patch"]
                self.assertEqual(proposal["diff_digest"], digest(proposal["unified_diff"]))
                self.assertIn(fault.original, proposal["unified_diff"])
        first = self.client.get("/api/v1/incidents?limit=2").json()
        last = self.client.get("/api/v1/incidents", params={"cursor": first["next_cursor"]}).json()
        self.assertEqual(len({row["id"] for row in first["items"] + last["items"]}), 3)

    def test_idempotency_stale_review_and_persistence(self):
        item = self.post("incidents", "incident", {"scenario": "retry", "auto_investigate": False})
        self.assertEqual(item["status"], "detected")
        path = "incidents/" + item["id"] + "/investigations"
        body = {"repository_revision": item["repository"]["commit_sha"]}
        self.post(path, "badrev", {"repository_revision": "1" * 40}, 409)
        run = self.post(path, "start", body, 202)["id"]
        self.assertEqual(self.post(path, "start", body, 202)["id"], run)
        self.post(path, "start", {"repository_revision":"f" * 40}, 409)
        first = self.report(run)["patch"]
        new = self.post(path, "rerun", body, 202)["id"]
        review = dict(decision="approve", diff_digest=first["diff_digest"], comment="Checked the test results.")
        self.post(f"patches/{first['id']}/reviews", "superseded", review, 409)
        second = self.report(new)["patch"]
        path = f"patches/{second['id']}/reviews"
        self.post(path, "wrongdigest", {**review, "diff_digest":"wrong"}, 409)
        self.post(path, "short", {**review, "comment":"  short  "}, 422)
        result = self.post(path, "approve", review)
        self.assertEqual(self.post(path, "approve", review), result)
        self.post(path, "again", review, 409)
        self.assertEqual(Store(self.path).read_run(new, True)["review"]["decision"], "approve")
        self.assertEqual(Store(self.path).incident(item["id"])["status"], "resolved")

    def test_failed_regressions_block_approval(self):
        original = Runner.execute

        def fail_suite(runner, root, case):
            gate, row = original(runner, root, case)
            if case == "suite":
                gate.update(exit_code=1, passed=False)
            return gate, row

        with patch.object(Runner, "execute", fail_suite), self.assertLogs(level="ERROR"):
            item = self.post("incidents", "trigger", {"scenario":"schema"})
            report = self.report(item["latest_run_id"])
        self.assertEqual(report["verdict"], "needs_review")
        proposal = report["patch"]
        review = dict(decision="approve", diff_digest=proposal["diff_digest"], comment="Reviewed failed gates.")
        path = f"patches/{proposal['id']}/reviews"
        self.post(path, "blocked", review, 409)
        self.post(path, "reject", {**review, "decision":"reject"})

    def test_only_trusted_inputs(self):
        self.post("incidents", "case", {"scenario": "arbitrary"}, 422)
        self.post("incidents", "cmd", {"scenario": "retry", "command":"anything"}, 422)
        self.assertEqual(self.client.post("/api/v1/incidents", json={"scenario": "retry"}).status_code, 422)
        self.assertEqual(self.client.get("/api/v1/incidents", headers={"Origin":"https://invalid.example"}).status_code, 403)
