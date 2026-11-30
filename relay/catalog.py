"""Read reproducible sandbox configurations and start a separate case board."""

from copy import deepcopy
import json
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "examples" / "scenarios.json"
CHALLENGES = CATALOG.with_name("challenges.json")
INPUT_LIMIT = 32_768


def cases(path=CATALOG):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def judge_cases():
    return {**cases(), **cases(CHALLENGES)}


def read_input(path, as_text=False, *, limit=INPUT_LIMIT):
    with Path(path).open("rb") as stream:
        raw = stream.read(limit + 1)
    return parse_input(raw, as_text, limit=limit)


def parse_input(raw, as_text=False, *, limit=INPUT_LIMIT):
    if len(raw) > limit:
        raise ValueError(f"Input exceeds the {limit}-byte limit")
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


def initialize(board, case, *, applied=None):
    board.init(case["plan"], case["reviews"])
    if applied:
        board.trace("scenario_inputs", None, applied)
    for observation in case["observations"]:
        board.submit(observation["source"], observation["event"])


def control_value(case, spec):
    value = case
    for key in spec["path"]:
        value = value[key]
    return value


def case_controls(case):
    """Expose only the controls a judge may set in this synthetic case."""
    result = {}
    for key, spec in case.get("controls", {}).items():
        default = control_value(case, spec)
        if "choices" in spec:
            choices = {name: item["label"] for name, item in spec["choices"].items()}
            default = next(name for name, item in spec["choices"].items()
                           if item["value"] == default)
            result[key] = {"label": spec["label"], "choices": choices, "default": default}
        else:
            result[key] = {k: spec[k] for k in ("label", "min", "max", "unit")}
            result[key]["default"] = default
    return result


def configure(case, overrides):
    """Make a new fixture using explicit paths defined by the trusted catalog."""
    if not isinstance(overrides, dict):
        raise ValueError("Scenario inputs must be an object")
    controls = case_controls(case)
    if overrides.keys() - controls.keys():
        raise ValueError("This case does not expose one or more of those inputs")

    fixture = deepcopy(case)
    applied = {}
    for key, control in controls.items():
        spec = case["controls"][key]
        selected = overrides.get(key, control["default"])
        if "choices" in spec:
            if not isinstance(selected, str) or selected not in spec["choices"]:
                raise ValueError(f"Choose a listed option for {spec['label']}")
            choice = spec["choices"][selected]
            value, display = deepcopy(choice["value"]), choice["label"]
        else:
            if type(selected) is not int or not spec["min"] <= selected <= spec["max"]:
                raise ValueError(f"{spec['label']} must be a whole number from {spec['min']} to {spec['max']}")
            value, display = selected, f"{selected} {spec['unit']}"
        parent = fixture
        for segment in spec["path"][:-1]:
            parent = parent[segment]
        parent[spec["path"][-1]] = value
        applied[key] = {"label": spec["label"], "selection": selected, "display": display,
                        "changed": selected != control["default"]}
    return fixture, applied


def with_queued_work(case):
    """Ensure the stalled-adapter drill has a second operation to cancel."""
    if len(case["observations"]) >= 2:
        return case
    first = case["observations"][0]
    event = first["event"]
    second = {**event, "event": event["event"] + "-followup",
              "version": event["version"] + 1, "reference": "record/queued-followup"}
    return {**case, "observations": [first, {"source": first["source"], "event": second}]}
