"""Turn connector-owned observations into constrained decision inputs."""

from copy import deepcopy

KINDS = {"estimate", "capacity", "availability", "dependency", "approval", "incident", "scope"}
FIELDS = {"event", "kind", "target", "version", "value", "reference", "note"}
SOURCES = {
    "estimator": {"estimate"},
    "staffing": {"capacity"},
    "scheduler": {"availability"},
    "supplier": {"dependency"},
    "owner": {"approval", "incident"},
    "requests": {"scope"},
}


def is_int(value, low, high):
    return type(value) is int and low <= value <= high


def valid_name(value):
    return isinstance(value, str) and 0 < len(value) <= 96 and value.isascii() \
        and all(c.isalnum() or c in "/-_.:" for c in value)


def envelope_error(source, data):
    if source not in SOURCES:
        return "channel has no authority to update the board"
    if not isinstance(data, dict):
        return "expected a structured observation"
    if data.keys() - FIELDS:
        return "unexpected observation fields"
    if not valid_name(data.get("event")) or not valid_name(data.get("target")):
        return "invalid event or target identifier"
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in SOURCES[source]:
        return "channel cannot attest this kind of observation"
    if not is_int(data.get("version"), 1, 1_000_000):
        return "missing or invalid positive source version"
    if not valid_name(data.get("reference")):
        return "missing or invalid source reference"
    if "note" in data and (not isinstance(data["note"], str) or len(data["note"]) > 1000):
        return "note exceeds the supported text envelope"
    return None


def apply_observation(plan, event):
    updated = deepcopy(plan)
    kind, target, value = (event.get(key) for key in ("kind", "target", "value"))
    tasks = updated["tasks"]

    if kind in {"estimate", "dependency"}:
        if target not in tasks:
            return None, [], "unknown task"
        if kind == "estimate" and is_int(value, 0, 10_000):
            tasks[target]["hours"] = value
        elif kind == "dependency" and tasks[target].get("milestone") and is_int(value, 1, 365):
            tasks[target]["slot"] = value
        else:
            return None, [target], "observation requires a valid supported numeric value"
        return updated, [target], None

    if kind in {"capacity", "availability"}:
        entity, _, slot = target.rpartition("/")
        registry = updated["teams"] if kind == "capacity" else updated["resources"]
        if entity not in registry:
            return None, [], "unknown team or equipment"
        slots = registry[entity]["capacity"] if kind == "capacity" else registry[entity]
        if slot not in slots or not is_int(value, 0, 10_000):
            return None, [], "required slot or non-negative numeric capacity is invalid"
        slots[slot] = value
        field = "team" if kind == "capacity" else "resource"
        touched = [key for key, task in tasks.items() if task.get(field) == entity]
        return updated, touched, None

    if kind == "approval":
        if target not in updated["gates"] or type(value) is not bool:
            return None, [], "approval requires a known gate and a boolean decision"
        updated["gates"][target] = value
        return updated, [key for key, task in tasks.items()
                         if target in task.get("gates", [])], None

    if kind == "incident":
        draft = updated["intake"].get(target)
        if draft is None or target in tasks or not is_int(value, 1, 10_000):
            return None, [], "incident requires a preapproved unused work template and hours"
        tasks[target] = {**draft, "hours": value}
        return updated, [target], None

    if kind == "scope":
        draft = updated["intake"].get(target)
        if draft is None or target in tasks or not is_int(value, 1, 10_000):
            return None, [], "scope request requires a known unused template and numeric hours"
        tasks[target] = {**draft, "hours": value}
        return updated, [target], None

    return None, [], "unsupported observation"
