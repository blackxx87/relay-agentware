"""Judge-adjustable input combinations and their expected persisted outcomes."""

VARIANTS = {
    "shared-migration": [
        ({"estimate":20, "next-capacity":17}, "review", []),
        ({"estimate":21, "next-capacity":20, "guide":7}, "recover", ["internal-guide"]),
    ],
    "qa-absence": [
        ({"remaining":31, "support-skill":"unqualified"}, "review", []),
        ({"remaining":31, "support-capacity":28}, "recover", ["audit"]),
    ],
    "supplier-delay": [
        ({"arrival":5, "late-capacity":10}, "review", []),
        ({"arrival":3, "integration":10, "late-capacity":10}, "recover", ["integration", "supplement"]),
    ],
    "urgent-maintenance": [
        ({"incident":8, "training":5, "next-capacity":4}, "review", []),
        ({"incident":8, "training":5, "next-capacity":5}, "recover", ["training"]),
    ],
    "scope-request": [
        ({"requested":5, "capacity":42}, "review", []),
        ({"requested":20, "capacity":46}, "review", []),
    ],
    "machine-capacity": [
        ({"press":6, "next-press":4}, "recover", ["test-run"]),
        ({"press":7, "next-press":3}, "review", []),
    ],
    "approval-cleared": [
        ({"approval":"granted", "capacity":16}, "resolved", []),
        ({"approval":"withheld", "capacity":24}, "review", []),
    ],
    "routine-update": [
        ({"estimate":37, "capacity":37}, "observe", []),
        ({"estimate":38, "capacity":37}, "review", []),
    ],
    "two-small-moves": [
        ({"intake":8, "next-capacity":21}, "recover", ["label-review", "stock-check"]),
        ({"intake":8, "next-capacity":19}, "review", []),
    ],
    "dependency-chain": [
        ({"arrival":3, "proof-capacity":10, "stage-capacity":10}, "review", []),
        ({"arrival":2, "proof-capacity":9, "stage-capacity":9}, "recover", ["proof", "stage"]),
    ],
    "approval-withdrawn": [
        ({"initial":"withheld", "followup":"granted", "capacity":20}, "resolved", []),
        ({"initial":"withheld", "followup":"granted", "capacity":17}, "review", []),
    ],
    "least-disruption": [
        ({"added":10, "next-capacity":10, "partner-capacity":4}, "recover", ["internal-large"]),
        ({"added":12, "next-capacity":7, "partner-capacity":4}, "review", []),
    ],
}
