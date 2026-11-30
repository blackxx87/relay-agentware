"""Read reproducible sandbox configurations and start a separate case board."""

import json
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "examples" / "scenarios.json"
INPUT_LIMIT = 32_768


def cases(path=CATALOG):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_input(path, as_text=False):
    with Path(path).open("rb") as stream:
        raw = stream.read(INPUT_LIMIT + 1)
    return parse_input(raw, as_text)


def parse_input(raw, as_text=False):
    if len(raw) > INPUT_LIMIT:
        raise ValueError("observation is larger than 32 KiB")
    if as_text:
        return raw.decode("utf-8", errors="replace")
    return json.loads(raw.decode("utf-8"), parse_constant=lambda value: invalid_constant(value),
                      object_pairs_hook=unique_object)


def invalid_constant(value):
    raise ValueError(f"{value} is not a JSON value")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate field {key!r}")
        result[key] = value
    return result


def initialize(board, case):
    board.init(case["plan"], case["reviews"])
    for observation in case["observations"]:
        board.submit(observation["source"], observation["event"])
