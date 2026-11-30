"""Replay both business workflows against the same isolated Relay fixture."""

import argparse
from copy import deepcopy
from itertools import combinations, product
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from relay.agent import process_next
from relay.board import Board, digest
from relay.catalog import initialize
from relay.console import console_cases, console_fixture
from relay.impact import PATHS, REPORT, TEXTILE_TIME_SOURCE, activity_counts, calculate, load_report
from relay.planner import available_moves, inspect, move_limit
from relay.policy import apply_observation, envelope_error
from relay.proof import export_proof, verify_proof
from relay.textile import CASE_ID as TEXTILE_CASE, confirm_repair, trace_source, verify_shift

METHOD = (
    "A planner with assisted board validation keeps valid work in place, finds the first authorized "
    "repair at the smallest batch size and saves it once. Sort permitted destinations by earliest slot "
    "and the batch by stable task order. When the available evidence or capacity cannot support a valid "
    "plan, record a review for the responsible person."
)


def first_valid_repair(plan):
    options = [sorted(group, key=lambda move: (move[2], move[1]))
               for group in available_moves(plan, lambda: None)]
    for count in range(1, min(move_limit(plan), len(options)) + 1):
        for groups in combinations(options, count):
            for moves in product(*groups):
                changed = deepcopy(plan)
                for name, team, slot in moves:
                    changed["tasks"][name].update(team=team, slot=slot)
                if not inspect(changed)["issues"]:
                    return changed, [
                        {"task":name, "hours":plan["tasks"][name]["hours"],
                         "from":[plan["tasks"][name]["team"], plan["tasks"][name]["slot"]],
                         "to":[team, slot]} for name, team, slot in moves
                    ]
    return plan, []


def ordinary_step(board):
    claim = board.claim()
    if not claim:
        return None
    event = json.loads(claim["body"])
    assert not envelope_error(claim["source"], event)
    topic = f"{event['kind']}/{event['target']}"
    snapshot = board.snapshot(topic)
    plan = snapshot["plan"]
    assert not snapshot["seen"] or event["version"] > snapshot["seen"]["version"]
    after, _, error = apply_observation(plan, event)
    assert not error
    moves = []
    action, reason = "observe", "The planner verified the update fits the current commitments"
    if event["kind"] == "scope":
        after = plan
        action, reason = "review", "Additional scope needs an authorized owner decision"
    elif inspect(after)["issues"]:
        after, moves = first_valid_repair(after)
        if moves:
            action, reason = "recover", "The planner selected the first valid authorized batch"
        else:
            action, reason = "review", "The planner found no permitted placement that meets the constraints"
    elif (snapshot["review"] or {}).get("status") == "open":
        action, reason = "resolved", "The planner verified the new evidence clears the open review"
    decision = {"outcome":action, "reason":reason, "moves":moves, "after":inspect(after),
                "source_version":event["version"], "source_reference":event["reference"]}
    job = claim["job"]
    board.trace("ordinary_decision", job, decision)
    board.finish(job, claim["epoch"], snapshot["revision"], topic, decision, generation=claim["generation"])
    result = board.verify(job)
    board.record_readback(job, result)
    return result


def clock_metrics(case_id, fixture, view, path, board):
    if case_id == TEXTILE_CASE:
        provenance = fixture["provenance"]
        shift = confirm_repair(fixture["plan"], view["plan"], provenance)
        if path == "relay":
            _, independent = verify_shift(board, fixture)
            assert independent == shift
        minutes = provenance["period_minutes"]
        moved_finish = shift["to_period"] + shift["duration_minutes"] // minutes
        lateness = max(0, moved_finish - provenance["shift_end_period_exclusive"]) * minutes
        original = next(run for run in provenance["published_runs"] if run["start"] == shift["from_period"])
        return {
            "delivery_delay_minutes":lateness, "machine_downtime_minutes":original["periods"] * minutes,
            "crew_idle_minutes":None, "operation":shift,
        }
    # An unresolved schedule has no verified finish. Slot order alone cannot measure a positive delay.
    confidence = view["plan"]["commitments"] and not view["observed"]["issues"]
    return {"delivery_delay_minutes":0 if confidence else None,
            "machine_downtime_minutes":None, "crew_idle_minutes":None}


def simulate(fixture, case_id, path, filename, *, import_plan=False):
    board = Board(filename)
    if import_plan:
        plan = filename.with_suffix(".plan.json")
        plan.write_text(json.dumps(fixture["plan"]), encoding="utf-8")
        subprocess.run([sys.executable, "-m", "relay", "init-plan", str(filename), str(plan)],
                       check=True, capture_output=True, timeout=8)
        assert not fixture["reviews"] and not board.status()["jobs"]
        board.trace("estimate_imported", None, {
            "plan_hash":board.status()["plan_hash"], "reference":fixture["provenance"]["reference"],
            "initial_estimate_seconds":fixture["provenance"]["original_estimate_seconds"],
        })
        for observation in fixture["observations"]:
            board.submit(observation["source"], observation["event"])
    else:
        initialize(board, fixture)
    if case_id == TEXTILE_CASE:
        trace_source(board, fixture)
    elif case_id == "flask-release":
        board.trace("source_provenance", None, fixture["provenance"])
    run = ordinary_step if path == "ordinary" else process_next
    trace = []
    for index, observation in enumerate(fixture["observations"], 1):
        event = observation["event"]
        receipt = run(board)
        assert receipt["job"] == f"{observation['source']}/{event['event']}"
        assert receipt["revision"] == index and receipt["readback"] == "current"
        assert board.status()["plan_hash"] == receipt["plan_hash"]
        name = "ordinary_decision" if path == "ordinary" else "decided"
        action, = (row["body"] for row in board.audit() if row["action"] == name and row["job"] == receipt["job"])
        trace.append({"event":event["event"], "kind":event["kind"], "outcome":receipt["outcome"],
                      "revision":receipt["revision"], "reason":action["reason"], "moves":receipt["moves"],
                      "active_units":activity_counts(case_id, event["kind"], receipt["outcome"], path)})
    assert run(board) is None
    view = board.status()
    metrics = clock_metrics(case_id, fixture, view, path, board)
    proof = export_proof(board.status(include_audit=True))
    assert verify_proof(proof, expected_head=proof["head"])["revision"] == len(trace)
    writes = [r["event"] for r in proof["records"] if r["event"]["action"] == "board_committed"]
    assert len(writes) == len(trace)
    return {"events":trace, "operational":metrics, "head":proof["head"], "final_plan_hash":view["plan_hash"],
            "proof":proof}


def reproduce():
    cases = console_cases()
    rows = {}
    with TemporaryDirectory(prefix="relay-impact-") as folder:
        for name, original in cases.items():
            fixture, _ = console_fixture(cases, name, {})
            runs = {path:simulate(fixture, name, path, Path(folder) / f"{name}-{path}.sqlite") for path in PATHS}
            start = digest(fixture["plan"])
            assert all(run["proof"]["records"][0]["event"]["body"]["plan_hash"] == start for run in runs.values())
            basis = "Synthetic company scenario"
            note = "Delivery delay refers to the commitments in the supplied plan."
            if name == TEXTILE_CASE:
                basis = "Published MAQ118 schedule with a simulated outage"
                note = "The due time is the modeled 23:00 shift boundary. Both methods face the same physical outage."
            elif name == "flask-release":
                basis = "Archived public release on a synthetic delivery plan"
            elif name == "scope-request":
                note = "Delivery delay covers the original commitment. The extra work has no approved delivery date."
            rows[name] = {"label":original["label"], "basis":basis, "note":note, "fixture_hash":digest(fixture),
                          **runs}
            if name == TEXTILE_CASE:
                rows[name]["time_assumption_source"] = {
                    "url":TEXTILE_TIME_SOURCE, "author":"J. A. de Beurs (2022), University of Twente",
                    "row":"Table 5, black rows: weekly plan to daily production order in Excel",
                    "unit":"2 minutes per entry step", "applies_to":"save_textile_batch, 1 modeled entry",
                    "method":"Estimate reconstructed with the planner, Excel assessment and observation; a time proxy from another site",
                    "limitation":"The local Relay board records this batch. An external ERP entry remains an editable manual activity."
                }
    return {"schema":1, "procedure":METHOD, "cases":rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", type=Path, help="Write newly verified paired workflow traces to a fresh file")
    parser.add_argument("--settings", type=Path, help="Optional JSON with case, preset, minutes and counts")
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    if args.replay:
        report = reproduce()
        with args.replay.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2, ensure_ascii=False)
            output.write("\n")
    else:
        report = load_report() if args.report == REPORT else json.loads(args.report.read_bytes())
    result = calculate(report, json.loads(args.settings.read_bytes()) if args.settings else {})
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
