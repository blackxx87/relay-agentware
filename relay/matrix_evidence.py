"""Read the finite comparison published with the console."""

import json
from pathlib import Path
from zipfile import ZipFile

MATRIX = Path(__file__).resolve().parents[1] / "evidence" / "catalog-comparison.zip"


def read_member(archive, name):
    return json.loads(archive.read(name))


def public_summary():
    with ZipFile(MATRIX) as archive:
        return read_member(archive, "summary.json")


def selected_pair(scenario, index):
    with ZipFile(MATRIX) as archive:
        report = read_member(archive, "summary.json")
        case = report["scenarios"].get(scenario)
        if not case or not 0 <= index < case["configurations"]:
            raise ValueError("Choose a measured scenario and configuration")
        block, offset = divmod(index, report["chunk"])
        return read_member(archive, f"rows/{scenario}/{block}.json")[offset]


def control_proof(scenario, label):
    with ZipFile(MATRIX) as archive:
        native = read_member(archive, "summary.json")["native"]
        if label == "native" and scenario in native["native_sources"]:
            return read_member(archive, f"native/{scenario}.json")
        if label in {"stopped", "rearmed"} and scenario in native["stop_and_rearm"]:
            return read_member(archive, f"stop/{scenario}.json")[label]
    raise ValueError("Choose a recorded source or control receipt")
