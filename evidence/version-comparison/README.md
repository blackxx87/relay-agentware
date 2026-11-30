# Relay version comparison

Relay moved ten authorized tasks and verified the saved plan in all six runs of the case with four extra allowed destinations. In six runs on the same inputs, the earlier revision reached its 5,000-configuration search limit and opened a review. The candidate looked at 16 configurations in each run. [Baseline receipt](results/four-extra-destinations/baseline-1/proof.json) · [Candidate receipt](results/four-extra-destinations/candidate-1/proof.json)

| Synthetic case | Baseline · `c2b2db1` | Candidate · `679035d` |
| --- | --- | --- |
| Four extra allowed destinations | 5,000 configurations, review, 0 moves | 16 configurations, 10 moves, saved plan verified |
| Base ten-move case | 10 moves, 126.46 ms median | Same final plan and moves, 76.20 ms median |
| Shared migration | 1 move, 74.39 ms median | Same final plan and move, 74.79 ms median |
| Insufficient capacity | Review, 0 moves | Review, 0 moves |

The base ten-move case was 39.7% faster on the measured interval. The local clock started immediately before the `work` command and stopped when the `verify` command returned successful readback. It includes the two Python CLI launches and local SQLite work. It excludes setup, queuing and later export of the receipt. The timing is specific to these runs and can vary by machine.

Each version ran each case six times, with a fresh board every time and alternating execution order within each pair. Each pair used the same plan, observation and permissions. For the expanded case, four internal tasks may also move to Studio's third week. The separate textile shift in the console uses a published industrial schedule with a simulated outage.

## Verify the bundled receipts offline

From the root of the project, in either an extracted source package or a checkout, run this command with Python 3.11 or newer. The reported heads are saved separately in [runs.json](results/runs.json).

```sh
python3 - <<'PY'
import json
from pathlib import Path

from relay.proof import verify_proof

root = Path("evidence/version-comparison/results")
runs = json.loads((root / "runs.json").read_text())
assert len(runs) == 48
for run in runs:
    folder = f'{run["version"]}-{run["repeat"]}'
    proof = json.loads((root / run["case"] / folder / "proof.json").read_text())
    assert verify_proof(proof, expected_head=run["proof_head"])["revision"] == 1
print(f"Verified {len(runs)} saved receipts")
PY
```

The [summary](results/summary.json) lists both revisions' results for each case. The [per-run report](results/runs.json) lists every timing, plan hash and audit head. Each case directory includes the input plan and event along with its receipts.

## Rerun both revisions offline

Run this from a Relay checkout with the two commits in its local history. A clone created from the accompanying Git bundle also has that history. The script uses Python's standard library and local SQLite databases.

```sh
replay="$(mktemp -d)"
git worktree add --detach "$replay/baseline" c2b2db14394a243a4b339718b692c6afa13a5fb4
git worktree add --detach "$replay/candidate" 679035d3bb050ac89ff3f6a708ae213613d7c6eb
python3 evidence/version-comparison/compare.py \
  --baseline "$replay/baseline" \
  --candidate "$replay/candidate" \
  --output "$replay/results"
```

Expect the same outcomes, move counts, configuration counts and plan hashes. New timings and audit heads are specific to the rerun. The Evidence panel displays the measurements and receipts from the two pinned revisions above. Its addition to the console does not change the commands being measured.
