"""Unattended observe, decide, act and verify loop."""

import json
import sqlite3
import time

from relay.board import LostClaim, StaleBoard, Stopped, digest
from relay.planner import affected_commitments, inspect, recover
from relay.policy import apply_authorization, apply_observation, envelope_error
from relay.triage import route

ATTEMPTS = 3


def decide(snapshot, event, cancelled):
    plan = snapshot["plan"]
    authorization = event["kind"] == "authorization"
    if authorization:
        after_evidence, touched, error = apply_authorization(
            plan, event, revision=snapshot["revision"], review=snapshot["review"],
            proposal=snapshot.get("proposal"), commitment=digest)
    else:
        after_evidence, touched, error = apply_observation(plan, event)
    seen = snapshot["seen"]
    outcome, reason = "observe", "the verified update fits current commitments"
    if seen and event["version"] < seen["version"]:
        outcome, reason = "stale", "a newer source version is already recorded"
    elif seen and event["version"] == seen["version"]:
        if digest(event.get("value")) == seen["claim"]:
            outcome, reason = "unchanged", "this source claim is already recorded"
        else:
            outcome = "approval_declined" if authorization else "review"
            reason = "same source version with conflicting values"
    elif authorization:
        outcome = "approval_declined" if error else "approved"
        reason = error or "owner's scoped authorization applied and checked"
    elif error:
        outcome, reason = "review", error
    elif event["kind"] == "scope":
        outcome, reason = "review", "proposed work requires approval before it can enter the plan"

    evidence = after_evidence if outcome in {"observe", "approved"} else plan
    impact = inspect(evidence)
    after, moves, search = evidence, [], None
    if outcome == "observe":
        if impact["issues"]:
            recovered, moves, search = recover(evidence, cancelled, assessment=impact)
            if recovered:
                after = recovered
                outcome, reason = "recover", "smallest feasible authorized change selected"
            else:
                outcome = "review"
                reason = {
                    "infeasible": "no safe recovery exists in the allowed assignments",
                    "move_limit": f"no safe recovery within the {search['move_limit']}-move policy",
                    "budget_exhausted": "search budget exhausted before a safe minimum could be verified",
                }[search["status"]]
        elif snapshot["review"] and snapshot["review"]["status"] == "open":
            outcome, reason = "resolved", "verified evidence clears the open review"

    decision = {
        "outcome": outcome, "reason": reason, "source_reference": event["reference"],
        "source_version": event["version"], "before": inspect(plan),
        "impact": impact, "after": inspect(after), "moves": moves, "search": search,
        "affected_commitments": affected_commitments(evidence, touched),
    }
    if outcome == "approved":
        decision["authorization"] = {"review": event["target"], **event["value"]}
    if event["kind"] == "scope" and after_evidence is not None:
        decision["proposal_impact"] = inspect(after_evidence)
    if outcome == "review":
        decision["review_route"] = route(event.get("note", "") + " " + reason)
        decision["review_lifecycle"] = {
            "open": "updated", "resolved": "reopened",
        }.get((snapshot["review"] or {}).get("status"), "opened")
    return decision


def wait_cancellable(check, seconds):
    deadline = time.monotonic() + seconds
    while True:
        check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.02, remaining))


def process_next(board, *, prewrite=0, preread=0, faults=None, expected_epoch=None):
    row = board.claim(expected_epoch)
    if not row:
        return None
    job, epoch, source = row["job"], row["epoch"], row["source"]
    generation = row["generation"]

    def check():
        board.check_claim(job, epoch, generation)

    body = json.loads(row["body"])
    error = envelope_error(source, body)
    if error:
        try:
            return board.retire(job, epoch, error, generation=generation)
        except LostClaim:
            return {"job": job, "status": "lost_claim"}

    topic = f"{body['kind']}/{body['target']}"
    faults = faults or {}
    for attempt in range(1, ATTEMPTS + 1):
        try:
            board.trace("reading", job, {"topic": topic, "attempt": attempt})
            wait_cancellable(check, preread)
            snapshot = perhaps_fault(faults, "read", board.snapshot, topic)
            value = body.get("value")
            safe_value = value if type(value) in (bool, int) else {"digest": digest(value)}
            board.trace("observed", job, {"revision": snapshot["revision"], "source": source,
                                          "value": safe_value, "reference": body["reference"],
                                          "source_version": body["version"],
                                          "plan_hash": digest(snapshot["plan"])})
            decision = decide(snapshot, body, check)
            board.trace("decided", job, decision)
            board.trace("write_pending", job, {"revision": snapshot["revision"], "attempt": attempt})
            wait_cancellable(check, prewrite)
            receipt = perhaps_fault(faults, "write", board.finish, job, epoch,
                                    snapshot["revision"], topic, decision, generation=generation)
            perhaps_fault(faults, "ack", lambda: None)
        except LostClaim:
            return {"job": job, "status": "lost_claim"}
        except (InterruptedError, Stopped):
            board.trace("worker_cancelled", job, {"attempt": attempt})
            return {"job": job, "status": "cancelled"}
        except (StaleBoard, sqlite3.OperationalError, TimeoutError) as exc:
            existing = board.verify(job)
            board.trace("tool_interrupted", job, {"reason": type(exc).__name__, "attempt": attempt})
            if existing:
                return readback(board, job, faults)
            if attempt == ATTEMPTS:
                try:
                    return board.retire(job, epoch, "retry budget exhausted", generation=generation)
                except LostClaim:
                    return {"job": job, "status": "lost_claim"}
            board.trace("retry_wait", job, {"attempt": attempt})
            try:
                wait_cancellable(check, 0.09 * attempt)
            except LostClaim:
                return {"job": job, "status": "lost_claim"}
            except (InterruptedError, Stopped):
                board.trace("worker_cancelled", job, {"attempt": attempt, "during": "retry"})
                return {"job": job, "status": "cancelled"}
        else:
            return readback(board, job, faults, receipt)


def perhaps_fault(faults, stage, operation, *args, **kwargs):
    # Connector errors are injectable from local tests. The normal worker uses the real tools.
    if stage in faults:
        faults[stage]()
    return operation(*args, **kwargs)


def readback(board, job, faults, receipt=None):
    try:
        checked = perhaps_fault(faults, "verify", board.verify, job)
    except (sqlite3.OperationalError, TimeoutError):
        checked = None
    if checked is None:
        result = {**(receipt or {}), "job": job, "status": "unverified", "readback": "unavailable"}
    else:
        result = checked
    board.record_readback(job, result)
    return result
