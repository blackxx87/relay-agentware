"""Export a portable SHA-256 audit chain with a board checkpoint."""

from relay.board import digest

FORMAT = "relay.audit.sha256.v1"
START = "0" * 64


def export_proof(view):
    events = view["audit"]
    checkpoint = {
        "seq": len(events) + 1, "action": "board_checkpoint",
        "body": {name: view[name] for name in ("armed", "epoch", "revision", "plan_hash", "jobs")},
    }
    previous = START
    records = []
    for event in [*events, checkpoint]:
        record = {"previous": previous, "event": event}
        previous = digest(record)
        records.append({**record, "sha256": previous})
    return {"format": FORMAT, "head": previous, "records": records}


def verify_proof(proof, *, expected_head=None):
    if not isinstance(proof, dict) or proof.get("format") != FORMAT:
        raise ValueError("Unsupported audit proof format")
    records = proof.get("records")
    if not isinstance(records, list) or len(records) < 2:
        raise ValueError("Audit proof has no events or checkpoint")

    previous = START
    for sequence, record in enumerate(records, 1):
        if not isinstance(record, dict) or set(record) != {"previous", "event", "sha256"}:
            raise ValueError(f"Malformed audit record at entry {sequence}")
        event = record["event"]
        if not isinstance(event, dict) or event.get("seq") != sequence:
            raise ValueError(f"Audit sequence mismatch at entry {sequence}")
        actual = digest({"previous": previous, "event": event})
        if record["previous"] != previous or record["sha256"] != actual:
            raise ValueError(f"Audit digest mismatch at entry {sequence}")
        previous = actual

    if previous != proof.get("head") or expected_head is not None and previous != expected_head:
        raise ValueError("Audit head differs from the expected digest")
    first = records[0]["event"]
    last = records[-1]["event"]
    if first.get("action") != "board_initialized" or last.get("action") != "board_checkpoint":
        raise ValueError("Audit proof is missing its board boundaries")
    checkpoint = last.get("body")
    if not isinstance(checkpoint, dict):
        raise ValueError("Audit proof is missing its final board checkpoint")
    stop = next((entry["event"]["body"] for entry in reversed(records)
                 if entry["event"].get("action") == "operator_stop"), None)
    verified = {
        "valid": True, "head": previous, "events": len(records) - 1,
        "revision": checkpoint.get("revision"), "armed": checkpoint.get("armed"),
    }
    if stop and isinstance(checkpoint.get("jobs"), dict):
        verified["stop"] = {
            "cancelled_jobs": len(stop["cancelled"]),
            "stopped_at_revision": stop["last_committed_revision"],
            "plan_matches_initial": checkpoint.get("plan_hash") == first["body"]["plan_hash"],
            "cancelled_jobs_stayed_cancelled": all(checkpoint["jobs"].get(job) == "cancelled"
                                                  for job in stop["cancelled"]),
        }
    return verified
