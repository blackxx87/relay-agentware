"""Offline judge runs using the same companion console and supervised inbox."""

import json
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from relay.board import Board
from relay.catalog import read_input
from relay.console import Console
from relay.inbox import publish
from relay.policy import envelope_error
from relay.proof import export_proof, verify_proof
from relay.textile import CASE_ID as TEXTILE_CASE

ROOT = Path(__file__).resolve().parents[1]
TRAP_PACK = ROOT / "examples" / "sources" / "agentware-2026-trap-pack.zip"
ARCHIVE = ROOT / "evidence" / "catalog-comparison.zip"
SAMPLE_PLAN = ROOT / "examples" / "company-plan.json"
SAMPLE_EVENT = ROOT / "examples" / "migration-update.json"


def emit(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


def write_report(path, value):
    temporary = path.with_suffix(".part")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def run_directory(output, prefix):
    output = output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=output, prefix=prefix))


def checks(condition, message):
    if not condition:
        raise ValueError(message)


def save_proof(folder, proof, name="receipt"):
    head = proof["head"]
    verified = verify_proof(proof, expected_head=head)
    write_report(folder / (name + ".json"), proof)
    (folder / (name + ".head")).write_text(head + "\n", encoding="utf-8")
    return verified


def actions(proof, action):
    return [record["event"] for record in proof["records"] if record["event"]["action"] == action]


def native_scenarios(folder):
    report = []
    console = Console(folder)
    try:
        for key, case in console.cases.items():
            console.run(key, "normal", {})
            checks(console.worker.wait(timeout=12) == 0, key + ": worker did not finish")
            proof = console.proof()
            checks(proof is not None, key + ": a new receipt was not produced")
            board = console.board.path.parent
            verified = save_proof(board, proof)
            observed = actions(proof, "readback")
            expected = case.get("expected", {}).get("outcome", "recover")
            checks(len(observed) == len(case["observations"]) == verified["revision"],
                   key + ": event count and committed revision differ")
            checks(all(event["body"]["readback"] == "current" for event in observed),
                   key + ": a saved result did not match the readback")
            outcome = observed[-1]["body"]["outcome"]
            checks(outcome == expected, key + ": unexpected outcome " + outcome)
            expected_moves = case.get("expected", {}).get("tasks")
            if expected_moves is not None:
                checks([move["task"] for move in observed[-1]["body"]["moves"]] == expected_moves,
                       key + ": unexpected saved repairs")
            if key == TEXTILE_CASE:
                shift = actions(proof, "textile_readback")[0]["body"]
                checks(shift["unchanged_machine_assignments"] == 12 and shift["overlaps"] == 0,
                       "Textile interval verification failed")
            if key == "flask-release":
                checks(bool(actions(proof, "source_provenance")), "Flask provenance is missing")
            result = {"scenario":key, "status":"passed", "outcome":outcome, "verified_events":len(observed),
                      "receipt":str((board / "receipt.json").relative_to(folder.parent)),
                      "sha256":proof["head"]}
            report.append(result)
            emit(result)
        return report
    finally:
        console.close()


def bounded_command(arguments, log, timeout):
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen([sys.executable, *arguments], cwd=ROOT, stdout=output,
                                   stderr=subprocess.STDOUT, start_new_session=(os.name == "posix"))
        try:
            return process.wait(timeout=timeout)
        finally:
            if process.poll() is None:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait(timeout=4)


def test_all(output, trap):
    folder = run_directory(output, "test-all-")
    start = time.monotonic()
    groups = {}
    emit({"run_directory":str(folder), "status":"running"})
    try:
        complete = native_scenarios(folder / "native")
        groups["new_native_scenarios"] = {"status":"passed", "count":len(complete), "results":complete,
                                           "receipt_directory":"native"}
    except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired) as exc:
        groups["new_native_scenarios"] = {"status":"failed", "reason":str(exc), "receipt_directory":"native"}

    verification_file = folder / "engineering-results.json"
    args = ["tests/verify_release.py", "--output", str(verification_file)]
    available_trap = trap if trap is not None else TRAP_PACK
    if available_trap.is_file():
        args.extend(("--trap", str(available_trap.resolve())))
    started = time.monotonic()
    try:
        checks(bounded_command(args, folder / "engineering.log", 240) == 0,
               "Release verification failed. See engineering.log.")
        checks(bounded_command(["-m","unittest","discover","-s","tests","-p","test_impact.py","-q"],
                               folder / "impact.log", 45) == 0, "Impact checks failed. See impact.log.")
        detail = json.loads(verification_file.read_bytes())
        impact_count = re.search(r"Ran (\d+) tests? in", (folder / "impact.log").read_text())
        checks(impact_count is not None, "The impact test count is missing")
        groups["engineering"] = {
            "status":"passed", "unit_checks":len(detail["checks"]) + int(impact_count[1]),
            "live_connector_runs":len(detail["live_triggers"]), "process_stop_drills":len(detail["stop_drills"]),
            "planner_parameter_cases":sum(x["combinations"] for x in detail["parameter_space"]),
            "topics":["review and owner authorization", "source rejection", "bounded search",
                      "crashes and duplicate intake", "Stop and re-arm", "impact model"],
            "duration_seconds":round(time.monotonic()-started, 2), "report":verification_file.name,
        }
        if "trap_pack" in detail:
            trap_result = detail["trap_pack"]
            groups["trap_pack"] = {"status":"passed", "count":trap_result["total"],
                                   "board_mutations":trap_result["board_mutations"], "report":verification_file.name}
        elif trap is not None:
            groups["trap_pack"] = {"status":"failed", "reason":"The explicitly supplied archive was not readable"}
        else:
            groups["trap_pack"] = {"status":"skipped", "reason":"The official source archive is unavailable"}
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        groups["engineering"] = {"status":"failed", "reason":str(exc), "log":"engineering.log"}
        groups["trap_pack"] = {"status":"skipped", "reason":"The engineering pass did not reach a verified Trap Pack result"}

    try:
        checks(bounded_command(["tests/compare_catalog.py","--validate",str(ARCHIVE)],
                               folder / "archive-verification.log", 120) == 0,
               "Saved comparison validation failed. See archive-verification.log.")
        payload = (folder / "archive-verification.log").read_text().strip()
        match = re.search(r"Verified (\d+) scenarios, (\d+) console configurations, (\d+) extra case and (\d+) receipts", payload)
        checks(match is not None, "The saved evidence counts are missing")
        groups["archived_evidence"] = {
            "status":"passed", "scenarios":int(match[1]), "configurations":int(match[2]),
            "extra_cases":int(match[3]), "verified_receipts":int(match[4]), "log":"archive-verification.log",
        }
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        groups["archived_evidence"] = {"status":"failed", "reason":str(exc), "log":"archive-verification.log"}
    groups["full_archive_regeneration"] = {"status":"skipped", "reason":
        "Regeneration needs both pinned revisions. See evidence/CATALOG-COMPARISON.md."}
    failed = any(group["status"] == "failed" for group in groups.values())
    limited = groups["trap_pack"]["status"] == "skipped"
    report = {"status":"failed" if failed else "passed_with_limits" if limited else "passed",
              "run_directory":str(folder), "elapsed_seconds":round(time.monotonic()-start, 2), "groups":groups}
    write_report(folder/"report.json", report)
    emit({"status":report["status"], "report":str(folder/"report.json"), "elapsed_seconds":report["elapsed_seconds"]})
    return 1 if failed else 0


def await_event(worker, board, predicate, label, *, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate(board.audit())
        if result:
            return result
        if worker.poll() is not None:
            break
        time.sleep(.03)
    raise ValueError("No " + label + " before supervisor exit or deadline. Check the run log.")


def run_plan(output, plan, event, source):
    started = time.monotonic()
    plan = read_input(plan, limit=2_000_000)
    event = read_input(event)
    if reason := envelope_error(source, event):
        raise ValueError(reason)
    folder = run_directory(output, "own-plan-")
    board = Board(folder / "board.sqlite")
    board.init(plan, {})
    inbox = folder / "inbox"
    with (folder / "supervisor.log").open("w", encoding="utf-8") as log:
        worker = subprocess.Popen(
            [sys.executable, "-m", "relay", "supervise", str(board.path), "--inbox", str(inbox)],
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=(os.name == "posix"),
        )
        try:
            await_event(worker, board, lambda entries:any(item["action"] == "inbox_watching" for item in entries),
                        "connector watch acknowledgement")
            emit({"status":"watching", "board":str(board.path), "stop_command":["python3","-m","relay","stop",str(board.path)]})
            publish(inbox / source, "0001-judge-event.json", event)
            job = f"{source}/{event['event']}"
            await_event(worker, board, lambda entries:any(e["action"] == "readback" and e["job"] == job
                                                          for e in entries), "stored readback")
            current = board.verify(job)
            checks(current and current["readback"] == "current", "The persisted result failed readback")
            proof = export_proof(board.status(include_audit=True))
            save_proof(folder, proof)
            checks(len(actions(proof, "board_committed")) == 1 and len(actions(proof, "readback")) == 1,
                   "Expected one board write and one readback")
        finally:
            board.stop()
            try:
                worker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    os.killpg(worker.pid, signal.SIGKILL)
                else:
                    worker.kill()
                worker.wait(timeout=4)
            save_proof(folder, export_proof(board.status(include_audit=True)), "shutdown")
    checks(worker.returncode == 0, "The supervisor did not shut down cleanly")
    result = {"status":"verified", "outcome":current["outcome"], "board_revision":current["revision"],
              "elapsed_seconds":round(time.monotonic()-started, 2), "receipt":str(folder/"receipt.json"),
              "head_file":str(folder/"receipt.head"), "sha256":proof["head"],
              "supervisor":"stopped", "shutdown_receipt":str(folder/"shutdown.json")}
    write_report(folder/"report.json", result)
    emit(result)
    return 0
