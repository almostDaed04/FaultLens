"""Single-workspace SQLite persistence. Every mutation runs inside one short transaction."""

import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from .lab import FAULTS, digest
from .workflow import new_run, now, passed


def decode(row):
    if row is None:
        raise HTTPException(404, "Resource not found")
    return json.loads(row[0])


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with self.db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS incidents (
                    seq INTEGER PRIMARY KEY, id TEXT UNIQUE, item TEXT, scenario TEXT, observed TEXT);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, incident TEXT REFERENCES incidents(id),
                    state TEXT, report TEXT, patch TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS requests (
                    key TEXT PRIMARY KEY, fingerprint TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS reviews (
                    patch TEXT PRIMARY KEY, created TEXT, decision TEXT, digest TEXT, comment TEXT);
            """)

    @contextmanager
    def db(self, write=False):
        connection = sqlite3.connect(self.path, timeout=15)
        try:
            with connection:
                connection.execute("PRAGMA foreign_keys=ON")
                if write:
                    connection.execute("BEGIN IMMEDIATE")
                yield connection
        finally:
            connection.close()

    def once(self, key, payload, action):
        fingerprint = digest(json.dumps(payload, sort_keys=True))
        with self.db(True) as db:
            row = db.execute("SELECT fingerprint,result FROM requests WHERE key=?", (key,)).fetchone()
            if row:
                if row[0] != fingerprint:
                    raise HTTPException(409, "Idempotency key reused with a different request")
                return json.loads(row[1]), False
            result = action(db)
            db.execute("INSERT INTO requests VALUES (?,?,?)", (key, fingerprint, json.dumps(result)))
            return result, True

    def list(self, limit, cursor):
        with self.db() as db:
            rows = db.execute("SELECT seq,item FROM incidents WHERE seq<? ORDER BY seq DESC LIMIT ?",
                              (cursor, limit + 1)).fetchall()
            return dict(items=[json.loads(row[1]) for row in rows[:limit]],
                        next_cursor=str(rows[limit - 1][0]) if len(rows) > limit else None)

    def incident(self, incident_id):
        with self.db() as db:
            return decode(db.execute("SELECT item FROM incidents WHERE id=?", (incident_id,)).fetchone())

    def read_run(self, run_id, report=False):
        with self.db() as db:
            row = db.execute("SELECT state,report FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Investigation not found")
            if report and not row[1]:
                raise HTTPException(409, "Report not ready")
            return json.loads(row[int(report)])

    def create(self, db, scenario, revision, observed, auto):
        fault = FAULTS[scenario]
        seq = db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM incidents").fetchone()[0]
        item = dict(id=str(uuid.uuid4()), display_id=f"INC-{seq:04}", summary=fault.title,
                    service="order" if scenario == "timeout" else "payment",
                    severity="critical" if scenario == "retry" else "high",
                    status="detected", environment="lab", observed_at=observed["logs"][0]["at"],
                    updated_at=now(), trace_id=observed["trace_id"], occurrences=1,
                    repository=dict(owner="faultlens-lab", name="checkout", commit_sha=revision),
                    latest_run_id=None, description=f"POST /checkout returned HTTP {fault.status} "
                    f"({fault.signature}) on the isolated checkout fixture.")
        db.execute("INSERT INTO incidents VALUES (?,?,?,?,?)",
                   (seq, item["id"], json.dumps(item), scenario, json.dumps(observed)))
        if auto:
            self.queue(db, item["id"], revision)
            item = decode(db.execute("SELECT item FROM incidents WHERE id=?", (item["id"],)).fetchone())
        return item

    def queue(self, db, incident_id, revision):
        item = decode(db.execute("SELECT item FROM incidents WHERE id=?", (incident_id,)).fetchone())
        if item["repository"]["commit_sha"] != revision:
            raise HTTPException(409, "Revision changed")
        if item["status"] in ("investigating", "reproducing", "verifying", "resolved"):
            raise HTTPException(409, "Incident is busy or already closed")
        run = new_run(item)
        db.execute("INSERT INTO runs(id,incident,state) VALUES (?,?,?)",
                   (run["id"], incident_id, json.dumps(run)))
        item.update(latest_run_id=run["id"], status=run["status"], updated_at=now())
        db.execute("UPDATE incidents SET item=? WHERE id=?", (json.dumps(item), incident_id))
        return {"id": run["id"]}

    def pending(self):
        with self.db() as db:
            return [r[0] for r in db.execute("SELECT id FROM runs WHERE report IS NULL")]

    def inputs(self, run_id):
        with self.db() as db:
            row = db.execute("""
                SELECT i.item,i.scenario,i.observed,r.state FROM incidents i JOIN runs r
                ON i.id=r.incident WHERE r.id=? AND r.report IS NULL
            """, (run_id,)).fetchone()
            if row:
                item, run = json.loads(row[0]), json.loads(row[3])
                run["steps"] = new_run(item)["steps"]
                return item, row[1], json.loads(row[2]), run

    def save(self, run, report):
        with self.db(True) as db:
            run["updated_at"] = now()
            item = decode(db.execute("SELECT item FROM incidents WHERE id=?",
                                     (run["incident_id"],)).fetchone())
            if item["latest_run_id"] != run["id"]:
                raise RuntimeError("Run superseded")
            item.update(status=run["status"], updated_at=run["updated_at"])
            patch = report["patch"]["id"] if report and report["patch"] else None
            db.execute("UPDATE runs SET state=?, report=?, patch=? WHERE id=?",
                       (json.dumps(run), json.dumps(report) if report else None, patch, run["id"]))
            db.execute("UPDATE incidents SET item=? WHERE id=?", (json.dumps(item), item["id"]))

    def review(self, db, patch_id, data):
        row = db.execute("""
            SELECT r.state,r.report,i.item FROM runs r JOIN incidents i
            ON r.incident=i.id WHERE r.patch=?
        """, (patch_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Patch not found")
        run, report, item = map(json.loads, row)
        patch = report["patch"]
        if (run["id"] != item["latest_run_id"] or report["review"]["decision"] != "pending"
                or patch["diff_digest"] != data.diff_digest
                or patch["base_sha"] != item["repository"]["commit_sha"]
                or patch["base_sha"] != run["repository_revision"]):
            raise HTTPException(409, "Stale or reviewed patch")
        if data.decision == "approve" and (
                report["verdict"] != "verified_for_fixture" or not passed(report)):
            raise HTTPException(409, "Verification incomplete")
        result = dict(decision=data.decision, created_at=now())
        db.execute("INSERT INTO reviews VALUES (?,?,?,?,?)",
                   (patch_id, result["created_at"], data.decision, data.diff_digest, data.comment))
        report["review"] = {**result, "comment": data.comment}
        # This closes the lab investigation only. No source or deployment is changed.
        status = "resolved" if data.decision == "approve" else "needs_review"
        run.update(status=status, updated_at=now(), current_step="reviewed")
        item.update(status=status, updated_at=run["updated_at"])
        db.execute("UPDATE runs SET state=?,report=? WHERE id=?",
                   (json.dumps(run), json.dumps(report), run["id"]))
        db.execute("UPDATE incidents SET item=? WHERE id=?", (json.dumps(item), item["id"]))
        return result
