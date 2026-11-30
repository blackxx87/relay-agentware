"""A tiny local multinomial Naive Bayes model for routing human reviews."""

from collections import Counter
from math import log
import re

# Original training phrases. The classifier supplies a routing suggestion only.
EXAMPLES = {
    "capacity": (
        "team staffing absence overtime capacity shortage",
        "engineers unavailable staff workload hours shortage",
        "shift absence resource available technicians team overloaded",
        "staffing coverage vacation missing teammate shift",
    ),
    "supplier": (
        "vendor api access outstanding connector integration credentials",
        "supplier delayed external dependency delivery access",
        "awaiting external partner endpoint prerequisite delivery",
        "third party contract interface connector dependency blocked",
    ),
    "approval": (
        "approval design sign off revoked by project owner",
        "consent withdrawn pending legal approval release",
        "scope change customer authorization stakeholder permission",
        "new requirements request outside approved scope",
    ),
    "equipment": (
        "equipment machine maintenance unavailable capacity",
        "printing press technician machine spool calibration reserved",
        "tooling hardware broken machine spindle repair machine",
        "equipment availability production shift machine occupied",
    ),
    "evidence": (
        "estimate invalid numbers disagree source evidence missing",
        "ambiguous measurement reference data conflicting version",
        "forecast hours estimate uncertain verification needed",
        "unstructured note incomplete malformed input evidence",
    ),
}


def words(value):
    return re.findall(r"[a-z]{2,}", value.lower())


COUNTS = {label: Counter(words(" ".join(texts))) for label, texts in EXAMPLES.items()}
VOCABULARY = set().union(*(counter.keys() for counter in COUNTS.values()))


def route(note):
    observed = [word for word in words(note) if word in VOCABULARY]
    if len(set(observed)) < 3:
        return {"label": "general", "margin": None}
    scores = []
    for label, counts in COUNTS.items():
        divisor = counts.total() + len(VOCABULARY)
        scores.append((sum(log((counts[word] + 1) / divisor) for word in observed), label))
    scores.sort(reverse=True)
    margin = scores[0][0] - scores[1][0]
    return {"label": scores[0][1] if margin >= 0.7 else "general", "margin": round(margin, 3)}
