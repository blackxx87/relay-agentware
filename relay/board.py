"""SQLite tool boundary: conditional mutations, receipts and operator control."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
import sqlite3
import time

from relay.planner import inspect, move_limit
from relay.plans import validate_plan
from relay.policy import apply_authorization, apply_observation, envelope_error


class StaleBoard(RuntimeError):
    pass


class Stopped(RuntimeError):
    pass


class LostClaim(RuntimeError):
    pass


CLAIM_SECONDS = 5
MAX_CLAIM_ATTEMPTS = 2
CLAIMS_SCHEMA = """CREATE TABLE IF NOT EXISTS claims (
    job TEXT PRIMARY KEY, generation INTEGER NOT NULL, expires_ns INTEGER NOT NULL,
    worker_pid INTEGER NOT NULL
)"""


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


SCHEMA = """
CREATE TABLE state (
    id INTEGER PRIMARY KEY CHECK (id=1), revision INTEGER NOT NULL,
    epoch INTEGER NOT NULL, armed INTEGER NOT NULL, plan TEXT NOT NULL
);
CREATE TABLE inbox (
    job TEXT PRIMARY KEY, source TEXT NOT NULL, body TEXT NOT NULL,
    epoch INTEGER NOT NULL, status TEXT NOT NULL
);
CREATE TABLE versions (
    topic TEXT PRIMARY KEY, version INTEGER NOT NULL, claim TEXT NOT NULL
);
CREATE TABLE reviews (
    topic TEXT PRIMARY KEY, status TEXT NOT NULL, evidence TEXT NOT NULL
);
CREATE TABLE receipts (
    job TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL,
    plan_hash TEXT NOT NULL, review_hash TEXT NOT NULL, review_topic TEXT NOT NULL
);
CREATE TABLE audit (
    seq INTEGER PRIMARY KEY, at_ns INTEGER NOT NULL, action TEXT NOT NULL,
    job TEXT, body TEXT NOT NULL
);
"""


class Board:
    def __init__(self, path):
        self.path = path

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def reading(self):
        db = self.connect()
        try:
            db.execute("BEGIN")
            yield db
        finally:
            db.close()

    @contextmanager
    def writing(self):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def init(self, plan, reviews):
        validate_plan(plan)
        with self.writing() as db:
            for statement in SCHEMA.strip().split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute(CLAIMS_SCHEMA)
            db.execute("INSERT INTO state VALUES (1, 0, 1, 1, ?)", (encode(plan),))
            for key, value in reviews.items():
                db.execute("INSERT INTO reviews VALUES (?, 'open', ?)", (key, encode(value)))
            self.log(db, "board_initialized", None, {"revision": 0, "plan_hash": digest(plan)})

    @staticmethod
    def log(db, action, job, body):
        db.execute("INSERT INTO audit (at_ns, action, job, body) VALUES (?, ?, ?, ?)",
                   (time.time_ns(), action, job, encode(body)))

    def trace(self, action, job, body):
        with self.writing() as db:
            self.log(db, action, job, body)

    @staticmethod
    def control(db):
        return db.execute("SELECT revision, epoch, armed FROM state WHERE id=1").fetchone()

    def is_active(self, epoch):
        with self.reading() as db:
            state = self.control(db)
            return bool(state["armed"] and state["epoch"] == epoch)

    def stop(self):
        with self.writing() as db:
            state = self.control(db)
            if not state["armed"]:
                return {"state": "stopped", "epoch": state["epoch"], "cancelled": [],
                        "already_stopped": True}
            db.execute("UPDATE state SET armed=0, epoch=epoch+1 WHERE id=1")
            pending = db.execute("SELECT job FROM inbox WHERE status IN ('queued','running') "
                                 "ORDER BY rowid").fetchall()
            cancelled = [row["job"] for row in pending]
            db.execute("UPDATE inbox SET status='cancelled' WHERE status IN ('queued','running')")
            result = {"state": "stopped", "epoch": state["epoch"] + 1,
                      "cancelled": cancelled, "last_committed_revision": state["revision"]}
            self.log(db, "operator_stop", None, result)
            return result

    def arm(self):
        with self.writing() as db:
            state = self.control(db)
            if state["armed"]:
                return {"state": "armed", "epoch": state["epoch"], "already_armed": True}
            db.execute("UPDATE state SET armed=1, epoch=epoch+1 WHERE id=1")
            result = {"state": "armed", "epoch": state["epoch"] + 1}
            self.log(db, "operator_arm", None, result)
            return result

    def submit(self, source, body, *, expected_epoch=None):
        event_id = body.get("event") if isinstance(body, dict) else None
        job = f"{source}/{event_id}" if not envelope_error(source, body) \
            else f"invalid/{digest([source, body])[:24]}"
        with self.writing() as db:
            state = self.control(db)
            if expected_epoch is not None and state["epoch"] != expected_epoch:
                return {"job":job, "status":"stopped"}
            prior = db.execute("SELECT body, status FROM inbox WHERE job=?", (job,)).fetchone()
            if prior:
                repeated = prior["body"] == encode(body)
                state_label = prior["status"] if repeated else "identity_conflict"
                self.log(db, "duplicate" if repeated else "identity_conflict", job,
                         {"existing": prior["status"], "digest": digest(body)})
                return {"job": job, "status": state_label, "duplicate": repeated}
            if not state["armed"]:
                self.log(db, "intake_while_stopped", job, {"digest": digest(body)})
                return {"job": job, "status": "stopped"}
            db.execute("INSERT INTO inbox VALUES (?, ?, ?, ?, 'queued')",
                       (job, source, encode(body), state["epoch"]))
            details = {"source": source, "digest": digest(body)}
            if not envelope_error(source, body):
                details.update({key: body[key] for key in
                                ("kind", "target", "version", "reference")})
            self.log(db, "queued", job, details)
            return {"job": job, "status": "queued"}

    def requeue_expired(self, db, epoch, now, worker_pid=None):
        expired = db.execute(
            "SELECT inbox.job, claims.generation FROM inbox LEFT JOIN claims USING(job) "
            "WHERE inbox.epoch=? AND inbox.status='running' "
            "AND (claims.generation IS NULL OR claims.expires_ns<=?) "
            "AND (? IS NULL OR claims.worker_pid=?) ORDER BY inbox.rowid",
            (epoch, now, worker_pid, worker_pid),
        )
        for attempt in expired.fetchall():
            generation = attempt["generation"]
            retry = generation is not None and generation < MAX_CLAIM_ATTEMPTS
            db.execute("UPDATE inbox SET status=? WHERE job=?",
                       ("queued" if retry else "needs_review", attempt["job"]))
            self.log(db, "claim_requeued" if retry else "claim_abandoned", attempt["job"],
                     {"generation": generation, "reason": (
                         "claim expired" if generation is not None else "legacy claim has no lease"
                     )})

    def recover_expired(self, epoch, worker_pid):
        with self.writing() as db:
            state = self.control(db)
            if state["armed"] and state["epoch"] == epoch:
                self.requeue_expired(db, epoch, time.time_ns(), worker_pid)

    def claim(self, expected_epoch=None):
        with self.writing() as db:
            state = self.control(db)
            if not state["armed"] or expected_epoch is not None and state["epoch"] != expected_epoch:
                return None
            db.execute(CLAIMS_SCHEMA)
            now = time.time_ns()
            self.requeue_expired(db, state["epoch"], now)
            row = db.execute(
                "SELECT inbox.*, COALESCE(claims.generation, 0) AS last_generation "
                "FROM inbox LEFT JOIN claims USING(job) "
                "WHERE inbox.epoch=? AND inbox.status='queued' ORDER BY inbox.rowid LIMIT 1",
                (state["epoch"],),
            ).fetchone()
            if row:
                generation = row["last_generation"] + 1
                expires = now + CLAIM_SECONDS * 10**9
                db.execute("INSERT OR REPLACE INTO claims VALUES (?, ?, ?, ?)",
                           (row["job"], generation, expires, os.getpid()))
                db.execute("UPDATE inbox SET status='running' WHERE job=?", (row["job"],))
                self.log(db, "claimed", row["job"],
                         {"epoch": state["epoch"], "generation": generation, "expires_ns": expires})
                return {**dict(row), "generation": generation}

    @staticmethod
    def require_claim(db, job, generation):
        claim = db.execute("SELECT generation, expires_ns FROM claims WHERE job=?", (job,)).fetchone()
        if not claim or claim["generation"] != generation or claim["expires_ns"] <= time.time_ns():
            raise LostClaim("attempt no longer owns the write")

    def check_claim(self, job, epoch, generation):
        with self.reading() as db:
            state = self.control(db)
            if not state["armed"] or state["epoch"] != epoch:
                raise Stopped("board write fence is closed")
            self.require_claim(db, job, generation)

    def worker_claim(self, epoch, worker_pid):
        with self.reading() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='claims'").fetchone():
                return None
            return db.execute(
                "SELECT inbox.job, claims.expires_ns FROM inbox JOIN claims USING(job) "
                "WHERE epoch=? AND status='running' AND worker_pid=? ORDER BY inbox.rowid LIMIT 1",
                (epoch, worker_pid),
            ).fetchone()

    def expired_claim(self, epoch, worker_pid):
        claim = self.worker_claim(epoch, worker_pid)
        return claim["job"] if claim and claim["expires_ns"] <= time.time_ns() else None

    def retire(self, job, epoch, reason, *, generation=1):
        """Reject input only while the current attempt holds the write gate."""
        with self.writing() as db:
            state = self.control(db)
            if not state["armed"] or state["epoch"] != epoch:
                return {"status": "cancelled", "job": job}
            self.require_claim(db, job, generation)
            db.execute("UPDATE inbox SET status='rejected' WHERE job=? AND status='running'", (job,))
            self.log(db, "rejected", job, {"reason": reason})
            return {"status": "rejected", "job": job, "reason": reason}

    def unverified_receipts(self):
        with self.reading() as db:
            return [r["job"] for r in db.execute(
                "SELECT receipts.job FROM receipts "
                "WHERE NOT EXISTS (SELECT 1 FROM audit WHERE audit.job=receipts.job "
                "AND audit.action='readback') ORDER BY receipts.revision"
            )]

    def record_readback(self, job, result):
        with self.writing() as db:
            prior = db.execute("SELECT body FROM audit WHERE job=? AND action='readback' "
                               "ORDER BY seq DESC LIMIT 1", (job,)).fetchone()
            if not prior or json.loads(prior["body"]) != result:
                self.log(db, "readback", job, result)

    def snapshot(self, topic):
        with self.reading() as db:
            state = db.execute("SELECT * FROM state WHERE id=1").fetchone()
            related = topic.removeprefix("authorization/")
            seen = db.execute("SELECT * FROM versions WHERE topic=?", (topic,)).fetchone()
            review = db.execute("SELECT * FROM reviews WHERE topic=?", (related,)).fetchone()
            proposal = db.execute("SELECT * FROM versions WHERE topic=?", (related,)).fetchone() \
                if related != topic else None
            return {"plan": json.loads(state["plan"]), "revision": state["revision"],
                    "seen": dict(seen) if seen else None, "proposal": dict(proposal) if proposal else None,
                    "review": dict(review) if review else None}

    def finish(self, job, epoch, revision, topic, decision, *, generation=1):
        """Enforce epoch, revision and permission in the same transaction as the write."""
        with self.writing() as db:
            state = db.execute("SELECT * FROM state WHERE id=1").fetchone()
            row = db.execute("SELECT * FROM inbox WHERE job=?", (job,)).fetchone()
            if not state["armed"] or state["epoch"] != epoch:
                raise Stopped("board write fence is closed")
            if not row:
                raise PermissionError("job was not admitted to the inbox")
            if row["status"] == "cancelled":
                raise Stopped("board write fence is closed")
            if row["status"] == "done":
                receipt = db.execute("SELECT body FROM receipts WHERE job=?", (job,)).fetchone()
                return json.loads(receipt["body"])
            if row["status"] != "running" or row["epoch"] != epoch:
                raise PermissionError("job has no current claim")
            self.require_claim(db, job, generation)
            if state["revision"] != revision:
                raise StaleBoard("board changed after observation")

            plan = json.loads(state["plan"])
            event = json.loads(row["body"])
            if envelope_error(row["source"], event) or topic != f"{event['kind']}/{event['target']}":
                raise PermissionError("write requires connector-authorized evidence for the topic")

            authorization = event["kind"] == "authorization"
            review_topic = event["target"] if authorization else topic
            if authorization:
                open_review = db.execute("SELECT * FROM reviews WHERE topic=?", (review_topic,)).fetchone()
                proposal = db.execute("SELECT * FROM versions WHERE topic=?", (review_topic,)).fetchone()
                candidate, _, error = apply_authorization(plan, event, revision=revision,
                    review=open_review, proposal=proposal, commitment=digest)
            else:
                candidate, _, error = apply_observation(plan, event)
            seen = db.execute("SELECT * FROM versions WHERE topic=?", (topic,)).fetchone()
            claim = digest(event.get("value"))
            fresh = not seen or event["version"] > seen["version"]
            conflict = bool(seen and event["version"] == seen["version"] and claim != seen["claim"])
            accepted = fresh and not error and event["kind"] != "scope"
            outcome = decision["outcome"]
            moves = decision["moves"]
            if outcome not in {"recover", "review", "observe", "resolved", "unchanged", "stale",
                               "approved", "approval_declined"} \
                    or (outcome == "recover") != bool(moves):
                raise PermissionError("invalid decision type or move count")
            ignored = bool(seen and not fresh and not conflict)
            if ignored and outcome != ("stale" if event["version"] < seen["version"] else "unchanged"):
                raise PermissionError("older or repeated evidence cannot change state")
            if authorization and not ignored:
                expected = "approved" if accepted else "approval_declined"
                if outcome != expected or moves:
                    raise PermissionError("owner authorization must match its exact decision")
            elif not authorization:
                if outcome in {"approved", "approval_declined"}:
                    raise PermissionError("this source cannot issue an owner authorization")
                if not ignored and not accepted and outcome != "review":
                    raise PermissionError("evidence requires human review")
                if accepted and outcome in {"stale", "unchanged"}:
                    raise PermissionError("new corroborated evidence must be accounted for")
            if accepted:
                plan = candidate
            recorded = set()
            if len(moves) > move_limit(plan) or moves and not accepted:
                raise PermissionError("unapproved change size or evidence")
            for move in moves:
                key, (team, slot) = move["task"], move["to"]
                task = plan["tasks"].get(key)
                if not task or key in recorded or [team, slot] not in task.get("allow", []) \
                        or move["from"] != [task["team"], task["slot"]] or move["hours"] != task["hours"]:
                    raise PermissionError("move is outside the approved assignment policy")
                recorded.add(key)
                task.update(team=team, slot=slot)
            actual = inspect(plan)
            if outcome in {"recover", "observe", "resolved", "approved"} and actual["issues"]:
                raise PermissionError("a successful plan must meet all board invariants")
            if actual != decision["after"]:
                raise PermissionError("actual board state does not match the declared result")

            if accepted or fresh and (authorization or not error and event["kind"] == "scope"):
                db.execute("INSERT OR REPLACE INTO versions VALUES (?, ?, ?)",
                           (topic, event["version"], claim))
            if outcome == "review":
                evidence = dict(decision)
                if event["kind"] == "scope":
                    evidence["scope_proposal"] = (
                        {"version":event["version"], "claim":claim} if fresh and not error else None
                    )
                db.execute("INSERT OR REPLACE INTO reviews VALUES (?, 'open', ?)",
                           (topic, encode(evidence)))
            elif outcome in {"recover", "resolved", "approved"}:
                db.execute("UPDATE reviews SET status='resolved', evidence=? WHERE topic=?",
                           (encode(decision), review_topic))

            self.require_claim(db, job, generation)
            revision += 1
            db.execute("UPDATE state SET revision=?, plan=? WHERE id=1", (revision, encode(plan)))
            db.execute("UPDATE inbox SET status='done' WHERE job=?", (job,))
            review = db.execute("SELECT * FROM reviews WHERE topic=?", (review_topic,)).fetchone()
            receipt = {"status": "committed", "job": job, "revision": revision,
                       "outcome": outcome, "moves": moves}
            plan_hash, review_hash = digest(plan), digest(dict(review) if review else None)
            db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?)",
                       (job, revision, encode(receipt), plan_hash, review_hash, review_topic))
            self.log(db, "board_committed", job,
                     {**receipt, "plan_hash": plan_hash, "review_hash": review_hash})
            return receipt

    def verify(self, job):
        """Open a fresh reader and reconcile an acknowledgement with committed state."""
        with self.reading() as db:
            row = db.execute("SELECT * FROM receipts WHERE job=?", (job,)).fetchone()
            if not row:
                return None
            state = db.execute("SELECT revision, plan FROM state WHERE id=1").fetchone()
            commit = db.execute("SELECT body FROM audit WHERE job=? AND action='board_committed'",
                                (job,)).fetchone()
            marker = json.loads(commit["body"]) if commit else {}
            if (marker.get("plan_hash") != row["plan_hash"]
                    or marker.get("review_hash") != row["review_hash"]
                    or marker.get("revision") != row["revision"]):
                result = "mismatch"
            elif state["revision"] == row["revision"]:
                review = db.execute("SELECT * FROM reviews WHERE topic=?", (row["review_topic"],)).fetchone()
                matches = (digest(json.loads(state["plan"])) == row["plan_hash"]
                           and digest(dict(review) if review else None) == row["review_hash"])
                result = "current" if matches else "mismatch"
            elif state["revision"] > row["revision"]:
                result = "historical_receipt"
            else:
                result = "mismatch"
            return {**json.loads(row["body"]), "readback": result,
                    "observed_revision": state["revision"], "plan_hash": row["plan_hash"]}

    def status(self, *, include_audit=False):
        with self.reading() as db:
            state = db.execute("SELECT * FROM state WHERE id=1").fetchone()
            plan = json.loads(state["plan"])
            view = {"revision": state["revision"], "epoch": state["epoch"],
                    "armed": bool(state["armed"]), "plan": plan, "observed": inspect(plan),
                    "plan_hash": digest(plan),
                    "reviews": {row["topic"]: row["status"] for row in
                                db.execute("SELECT topic,status FROM reviews ORDER BY topic")},
                    "jobs": {r["job"]: r["status"] for r in db.execute("SELECT job,status FROM inbox")}}

            if include_audit:
                view["audit"] = self.audit_rows(db, 0)
            return view

    @staticmethod
    def audit_rows(db, after):
        return [{**dict(row), "body": json.loads(row["body"])}
                for row in db.execute("SELECT * FROM audit WHERE seq>? ORDER BY seq", (after,))]

    def audit(self, after=0):
        with self.reading() as db:
            return self.audit_rows(db, after)
