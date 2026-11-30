"""Replay the textile fixture using bundled data or original files from Zenodo."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from relay.board import Board
from relay.inbox import publish
from relay.proof import export_proof, verify_proof
from relay.textile import textile_case, trace_source, verify_shift


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def replay(input_path, output_path, destination):
    fixture = textile_case(input_path, output_path)
    plan, provenance = fixture["plan"], fixture["provenance"]
    destination.mkdir(parents=True)
    database, inbox = destination / "board.sqlite", destination / "inbox"
    board = Board(database)
    board.init(plan, {})
    trace_source(board, fixture)
    observation = fixture["observations"][0]
    publish(inbox / observation["source"], "outage.json", observation["event"])
    subprocess.run(
        [sys.executable, "-m", "relay", "work", str(database), "--continuous", "--inbox", str(inbox),
         "--drain", "1"], capture_output=True, text=True, check=True, timeout=12)
    receipt, independent = verify_shift(Board(database), fixture)
    view = board.status(include_audit=True)
    proof = export_proof(view)
    verified = verify_proof(proof, expected_head=proof["head"])
    result = {"provenance": provenance, "verification": independent, "receipt": receipt,
              "verified_audit": verified}
    write_json(destination / "base-plan.json", plan)
    write_json(destination / "result.json", result)
    write_json(destination / "proof.json", proof)
    (destination / "proof.head").write_text(proof["head"] + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--schedule", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="new directory for the isolated replay")
    args = parser.parse_args()
    result = replay(args.input, args.schedule, args.output)
    print(json.dumps(result["verification"], indent=2))


if __name__ == "__main__":
    main()
