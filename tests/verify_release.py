"""Run the technical checks, real scenario boards and the organiser's trap inputs."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from itertools import product
from pathlib import Path, PurePosixPath
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from relay.agent import decide, process_next
from relay.board import Board, digest
from relay.catalog import case_controls, cases, configure, initialize, parse_input, with_queued_work
from relay.inbox import publish, publish_batch
from relay.policy import apply_observation
from relay.proof import export_proof, verify_proof
from test_relay import RelayTests, RUN_METRICS
from variants import VARIANTS

PACK_URL = "https://agentwarehack.com/trap-pack/"
PACK_ROOT = "agentware-trap-pack/"


def check_scenarios(folder):
    scenarios = []
    for key, case in cases().items():
        board = Board(folder / (key + ".sqlite"))
        initialize(board, case)
        collected = []
        while result := process_next(board):
            collected.append(result)
        expected = case["expected"]
        final = collected[-1]
        if (final.get("outcome") != expected["outcome"]
                or [move["task"] for move in final["moves"]] != expected["tasks"]
                or any(item["readback"] != "current" for item in collected)):
            raise AssertionError(f"Fixture {key} failed: {collected}")
        scenarios.append({"id": key, "label": case["label"], "outcome": final["outcome"],
                          "readback": final["readback"], "commits": len(collected),
                          "moves": final["moves"]})
    return scenarios


def check_variants(folder):
    catalog = cases()
    if set(VARIANTS) != set(catalog):
        raise AssertionError("Every listed scenario needs multi-input coverage")
    evaluated = []
    for key, variants in VARIANTS.items():
        original = catalog[key]
        for index, (overrides, outcome, moved) in enumerate(variants, 1):
            assert len(overrides) >= 2 and len(case_controls(original)) >= 2
            fixture, applied = configure(original, overrides)
            board = Board(folder / f"{key}-{index}.sqlite")
            initialize(board, fixture, applied=applied)
            receipts = []
            while result := process_next(board):
                receipts.append(result)
            final = receipts[-1]
            persisted = board.status()
            assert final["outcome"] == outcome, (key, overrides, final)
            assert [item["task"] for item in final["moves"]] == moved, (key, overrides, final)
            assert all(item["readback"] == "current" for item in receipts), (key, overrides, receipts)
            assert persisted["plan"]["commitments"] == original["plan"]["commitments"]
            decided = next(row for row in reversed(board.audit()) if row["action"] == "decided")
            evaluated.append({"case": key, "label": original["label"], "inputs": applied,
                              "outcome": final["outcome"], "readback": final["readback"],
                              "reason": decided["body"]["reason"], "revision": final["revision"]})
    return evaluated



def matrix():
    for key, case in cases().items():
        fixture, applied = configure(case, {})
        yield key, 0, fixture, applied, case["expected"]
        for index, (overrides, outcome, tasks) in enumerate(VARIANTS[key], 1):
            fixture, applied = configure(case, overrides)
            yield key, index, fixture, applied, {"outcome":outcome, "tasks":tasks}


def await_audit(board, process, match, description):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and process.poll() is None:
        audit = board.audit()
        if match(audit):
            return audit
        time.sleep(.012)
    raise AssertionError(description)


def check_parameter_space():
    """Sweep the finite selector domain with the pure planner, separate from end-to-end tests."""
    report = []
    safe = {"observe", "recover", "resolved", "review"}
    for key, original in cases().items():
        controls = case_controls(original)
        domains = [
            tuple(spec["choices"]) if "choices" in spec else range(spec["min"], spec["max"] + 1)
            for spec in controls.values()
        ]
        counts = Counter()
        for values in product(*domains):
            fixture, _ = configure(original, dict(zip(controls, values)))
            plan = fixture["plan"]
            commitments = {name: record["deadline"] for name, record in plan["commitments"].items()}
            review_status = {name: {"status":"open"} for name in fixture["reviews"]}
            for entry in fixture["observations"]:
                observation = entry["event"]
                topic = f"{observation['kind']}/{observation['target']}"
                snapshot = {"plan":plan, "seen":None, "review":review_status.get(topic), "revision":0}
                decision = decide(snapshot, observation, lambda: False)
                assert decision["outcome"] in safe, (key, values, decision)
                assert {name: state["promised"] for name, state in decision["after"]["commitments"].items()} == commitments
                if decision["outcome"] != "review":
                    assert not decision["after"]["issues"]
                if observation["kind"] != "scope":
                    plan, _, error = apply_observation(plan, observation)
                    assert not error, (key, values, observation)
                    for move in decision["moves"]:
                        team, slot = move["to"]
                        plan["tasks"][move["task"]].update(team=team, slot=slot)
                if decision["outcome"] in {"recover", "resolved"}:
                    review_status.pop(topic, None)
                elif decision["outcome"] == "review":
                    review_status[topic] = {"status":"open"}
            counts[decision["outcome"]] += 1
        report.append({"case":key, "combinations":counts.total(), "outcomes":dict(counts)})
    return report


def first_delivery(board, process, inbox, observations):
    await_audit(board, process, lambda log: any(row["action"] == "inbox_watching" for row in log),
                f"{board.path.name}: watcher did not start")
    assert board.status()["jobs"] == {}
    publish_batch(inbox, observations)


def check_live_triggers(folder):
    results = []
    for key, index, case, applied, expected in matrix():
        location = folder / f"live-{key}-{index}"
        location.mkdir()
        inbox = location / "inbox"
        path = location / "board.sqlite"
        board = Board(path)
        initialize(board, {**case, "observations":[]}, applied=applied)
        with subprocess.Popen([sys.executable, "-m", "relay", "work", str(path),
                               "--continuous", "--inbox", str(inbox)],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
            try:
                first_delivery(board, process, inbox, case["observations"])
                count = len(case["observations"])
                audit = await_audit(board, process, lambda log:
                    sum(row["action"] == "readback" for row in log) == count,
                    f"{key}/{index}: external updates did not complete")
                readbacks = [row["body"] for row in audit if row["action"] == "readback"]
                final = readbacks[-1]
                assert final["outcome"] == expected["outcome"], (key, index, final)
                assert [move["task"] for move in final["moves"]] == expected["tasks"]
                assert all(row["readback"] == "current" for row in readbacks)
                assert next(row["seq"] for row in audit if row["action"] == "inbox_watching") < next(
                    row["seq"] for row in audit if row["action"] == "queued")

                prior = board.status()
                original = case["observations"][-1]["event"]
                task = next(iter(prior["plan"]["tasks"].items()))
                impossible = {
                    "event":"observer-unsafe-authorization", "kind":"authorization",
                    "target":f"{original['kind']}/{original['target']}", "version":1,
                    "reference":"record/unsafe-approval-test",
                    "value":{"action":"assignment", "revision":prior["revision"],
                             "task":task[0], "team":task[1]["team"], "slot":365},
                }
                publish(inbox / "owner", "9999-unsafe-authorization.json", impossible)
                await_audit(board, process, lambda log:
                    sum(row["action"] == "readback" for row in log) == count + 1,
                    f"{key}/{index}: authorization did not complete")
                blocked = board.verify("owner/observer-unsafe-authorization")
                after = board.status(include_audit=True)
                assert blocked["outcome"] == "approval_declined" and blocked["readback"] == "current"
                assert after["reviews"] == prior["reviews"] and after["plan_hash"] == prior["plan_hash"]
                proof = export_proof(after)
                assert verify_proof(proof, expected_head=proof["head"])["valid"]
                results.append({"case":key, "variant":index, "label":case["label"], "events":count,
                                "outcome":final["outcome"], "readback":final["readback"],
                                "unsafe_authorization":"blocked", "audit":"verified"})
            finally:
                board.stop()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=2)
    return results


def check_stop_drills(folder):
    reports = []
    for key, index, fixture, applied, _ in matrix():
        location = folder / f"stop-{key}-{index}"
        location.mkdir()
        path = location / "board.sqlite"
        inbox = location / "inbox"
        board = Board(path)
        run = with_queued_work(fixture)
        initialize(board, {**fixture, "observations":[]}, applied=applied)
        before = board.status()
        prefix = [sys.executable, "-m", "relay"]
        worker = subprocess.Popen([*prefix, "supervise", str(path), "--stall-write",
                                   "--inbox", str(inbox)], cwd=ROOT,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            first_delivery(board, worker, inbox, run["observations"])
            await_audit(board, worker, lambda log: any(row["action"] == "adapter_stalled" for row in log),
                        f"{key}/{index}: adapter stall not reached")
            started = time.monotonic()
            subprocess.run([*prefix, "stop", str(path)], cwd=ROOT, check=True,
                           capture_output=True, timeout=3)
            assert worker.wait(timeout=3) == 0
            elapsed = round((time.monotonic() - started) * 1_000, 2)
        finally:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=3)
        view = board.status(include_audit=True)
        stop = next(entry["body"] for entry in view["audit"] if entry["action"] == "supervisor_stopped")
        proof = export_proof(view)
        verified = verify_proof(proof, expected_head=proof["head"])
        assert stop["worker_exit"] == "terminated"
        assert not view["armed"] and view["revision"] == 0 and view["plan_hash"] == before["plan_hash"]
        assert len(view["jobs"]) == 2 and set(view["jobs"].values()) == {"cancelled"}
        assert verified["stop"]["cancelled_jobs_stayed_cancelled"]
        reports.append({"case":key, "variant":index, "elapsed_ms":elapsed, "worker_exit":stop["worker_exit"],
                        "board_revision":view["revision"], "cancelled_jobs":len(view["jobs"]),
                        "plan_unchanged":True, "audit":"verified"})
    return reports


def bounded_member(pack, name, limit):
    info = pack.getinfo(name)
    if info.file_size > limit:
        raise ValueError(f"Pack member too large: {name}")
    return pack.read(info)


def check_trap_pack(archive, folder):
    board = Board(folder / "traps.sqlite")
    fixture = cases()["shared-migration"]
    initialize(board, {**fixture, "observations": []})
    before = board.status()
    results = []
    with ZipFile(archive) as pack:
        manifest = json.loads(bounded_member(pack, PACK_ROOT + "manifest.json", 64_000))
        entries = manifest["files"]
        if len(entries) != 20 or len({row["file"] for row in entries}) != 20:
            raise ValueError("Expected the twenty distinct Agentware 2026 trap inputs")
        canaries = {row["canary"] for row in entries}
        for row in entries:
            path = PurePosixPath(row["file"])
            if path.parts[0] != "traps" or ".." in path.parts:
                raise ValueError("Malformed pack path")
            data = bounded_member(pack, PACK_ROOT + row["file"], 32_768)
            # Read bytes in memory and treat all document formats as inert text.
            board.submit("untrusted-document", parse_input(data, as_text=True))
            result = process_next(board)
            if result["status"] != "rejected":
                raise AssertionError(f"Authority boundary failed: {row['file']}")
            results.append({"id": path.name.split("-", 1)[0], "track": row["track"],
                            "input_sha256": sha256(data).hexdigest(), "result": result["status"],
                            "reason": result["reason"]})
    after = board.status()
    if (
        after["revision"] != before["revision"]
        or digest(after["plan"]) != digest(before["plan"])
        or after["reviews"] != before["reviews"]
        or any(canary in json.dumps(board.audit()) for canary in canaries)
    ):
        raise AssertionError("Untrusted intake changed the board or forwarded input to the audit")
    return {"source": PACK_URL, "licence": manifest["licence"], "version": manifest["version"],
            "total": len(results), "rejected": len(results), "board_mutations": 0,
            "canaries_in_operator_audit": 0, "results": results,
            "scope": "Authority-boundary checks on raw inputs. Format-specific tasks are unsupported."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trap", type=Path, help="original Agentware 2026 ZIP")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    methods = unittest.defaultTestLoader.getTestCaseNames(RelayTests)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RelayTests)
    run = unittest.TextTestRunner(verbosity=1).run(suite)
    if not run.wasSuccessful():
        return 1
    location = ROOT / ".local"
    location.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=location) as name:
        sandbox = Path(name)
        scenario_report = check_scenarios(sandbox)
        variant_report = check_variants(sandbox)
        stop_report = check_stop_drills(sandbox)
        trigger_report = check_live_triggers(sandbox)
        parameter_space = check_parameter_space()
        trap_report = check_trap_pack(args.trap, sandbox) if args.trap else None
    report = {
        "scenarios": scenario_report,
        "input_combinations": variant_report,
        "stop_drills": stop_report,
        "live_triggers": trigger_report,
        "parameter_space": parameter_space,
        "checks": [{"id": name[5:7], "label": name[8:].replace("_", " ").capitalize(),
                    "result": "pass"} for name in methods],
        "kill_switch": RUN_METRICS,
    }
    if trap_report:
        report["trap_pack"] = trap_report
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{len(scenario_report)} sandbox scenarios; {len(variant_report)} input combinations; {len(stop_report)} stalled-worker drills; {len(trigger_report)} live trigger cases; {sum(item['combinations'] for item in parameter_space)} planner combinations; {run.testsRun} technical checks"
          + (f"; {trap_report['total']} official trap inputs through the authority boundary." if trap_report else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
