"""Run the technical checks, real scenario boards and the organiser's trap inputs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from relay.agent import process_next
from relay.board import Board, digest
from relay.catalog import case_controls, cases, configure, initialize, parse_input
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
        trap_report = check_trap_pack(args.trap, sandbox) if args.trap else None
    report = {
        "scenarios": scenario_report,
        "input_combinations": variant_report,
        "checks": [{"id": name[5:7], "label": name[8:].replace("_", " ").capitalize(),
                    "result": "pass"} for name in methods],
        "kill_switch": RUN_METRICS,
    }
    if trap_report:
        report["trap_pack"] = trap_report
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{len(scenario_report)} sandbox scenarios; {len(variant_report)} input combinations; {run.testsRun} technical checks"
          + (f"; {trap_report['total']} official trap inputs through the authority boundary." if trap_report else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
