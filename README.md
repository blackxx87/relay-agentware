# Relay

When a disruption makes a plan infeasible, Relay finds an authorized change, saves it, reads the result back, and flags cases that need a human decision.

Built by Vertrix Ecosystem for Agentware 2026 · Open Track.

## Start here — Try Relay

[Watch the 2:52 demo on YouTube](https://youtu.be/W5g95i0xLZk)

Python 3.11 or newer is the only prerequisite. The console works offline and uses no accounts, API keys or package installation.

```sh
python3 -m relay ui
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/). Use `--port 8766` if the default port is in use.

Run the commands from the root of a clone or extracted ZIP. Relay creates fresh local boards and writes to SQLite.

| Choose a path | Start it | What Relay does and how to check it |
| --- | --- | --- |
| **Watch one autonomous run** | Click **Run textile shift** in the console | The connector delivers the outage event, Relay repairs the schedule and reads it back. **Evidence** shows a new receipt and SHA-256 digest. |
| **Test all scenarios** | `python3 -m relay test-all --output .local/judge` | Runs all 15 defaults and checks the engineering tests, official Trap Pack and saved matrix. Allow two to three minutes. The new `report.json` lists outcomes and receipt paths. |
| **Run your own plan** | `python3 -m relay run-plan --output .local/judge` | Imports the sample, starts a supervisor, publishes one authorized event and exits after verified readback. It prints the receipt, digest and board path. |

![Relay Evidence showing the verified MAQ118 shift, planning work estimate and receipt](evidence/judge-console.png)

[Receipt from the example shown](evidence/judge-preview.audit.json) · [Follow the complete test and custom-plan instructions](evidence/JUDGE-CHECKS.md). In the console, **Run now** starts a new run. **Inspect saved evidence** opens previously verified configurations.


### 1. Follow one textile incident from trigger to receipt

Select **Run textile shift** once. The local connector publishes the simulated outage on machine **MAQ118**. Relay reads that event, finds an authorized slot, commits the change and checks the stored plan before showing the result in **Evidence**.

The published plan had a one-hour operation scheduled from **17:45 to 18:45**. The simulated outage occupies that window. Relay reschedules the operation to **18:45** and verifies a scheduled finish at **19:45**. The other **12 operations** keep their original times and the shift has **zero overlaps**. Open **Assignments at their original times** for the interval check. Download the receipt and save the displayed SHA-256 digest. [Published schedule](https://zenodo.org/records/4106746) · [Reference receipt](evidence/textile-production.audit.json)

### 2. Compare the planning work for that shift

Select **Compare planning work for this shift** from the verified result. The comparison still links to the live receipt from that run. The assisted planner in the reference procedure also finds 18:45. Both plans keep the simulated one-hour machine outage and have zero delay against the 23:00 shift deadline.

| Active work in the central profile | Ordinary procedure | With Relay |
| --- | ---: | ---: |
| Planner reads, checks, records and hands off the change | 13 min | 5 min |
| Receiving lead checks and acknowledges the handoff | 1 min | 1 min |
| **Total active work per incident** | **14 min** | **6 min** |

The modeled saving is **8 person-minutes (0.13 person-hours)** for this incident. Across the three editable profiles it ranges from **3 minutes added to 8 saved**. One ordinary registration uses a two-minute entry proxy from de Beurs's textile scheduling study. The other durations are assumptions. An additional eight minutes of external manual entry brings the central estimate to a tie. The console can change each duration and export the exact inputs. [Source, editable assumptions and paired proofs](evidence/BUSINESS-IMPACT.md)

Count the active minutes of the people who actually perform each activity. Ten independent incidents identical to this central case would save **80 person-minutes**. A single incident still counts only the activities its participants perform. The monthly software mix in the impact guide is a separate illustration.

### 3. Repeat the textile case to test Stop

Return to **Run**, keep **Textile shift** selected and select **Start stop drill**. This second run holds the adapter before its write and leaves another job queued. At **Write pending · adapter stalled**, press **Stop agent**. The supervisor terminates the stalled worker. Both jobs are cancelled and the stored board stays at **revision zero**. Open **Evidence** to download this separate receipt. **Re-arm agent** leaves the cancelled jobs cancelled.

Verify a downloaded receipt against the digest shown for that same run.

```sh
python3 -m relay verify-proof /path/to/relay-audit.json --head SAVED_SHA256
```

### 4. Apply the same checks to software deliveries

| Synthetic digital case | Change | Verified plan |
| --- | --- | --- |
| **Ten-move recovery** | Migration **6 → 16 hours**, week one **28 / 18 hours**, week two **8 / 18** | **10 hours reassigned** to week two, both weeks at **18 / 18**, both customer dates protected. [Verified software receipt](evidence/ten-moves.audit.json) |

### See a review avoided

Open **Reports → Version comparison** and find **Ten moves, one review avoided**. In the same synthetic case with four extra allowed destinations, Relay `c2b2db1` reaches its search limit after 5,000 configurations and opens a review. Relay `679035d` checks 16, completes ten authorized moves and verifies the saved schedule. Each result repeated in six of six runs with the same starting plan, event and permissions. Download the matched [baseline receipt](evidence/version-comparison/results/four-extra-destinations/baseline-1/proof.json) and [candidate receipt](evidence/version-comparison/results/four-extra-destinations/candidate-1/proof.json).

In the **base ten-move case**, both versions saved the same final plan. The median local time from work initiation through readback fell from **126.46 to 76.20 ms (39.7%)** for that case. The [offline comparison guide](evidence/version-comparison/README.md) includes the other cases, replay commands, pinned revisions and verification for all 48 receipts.

### Explore all 19,704 verified settings

Open **Reports → All scenario configurations**. Choose any scenario and any allowed values to compare the two saved outcomes, processing times and downloadable receipts. All 15 scenarios and every selection exposed by this console ran against both engines on fresh SQLite boards. This includes the six Ten-move recovery capacities, the recorded Flask release and the published Textile shift with its simulated outage.

The [full results archive](evidence/catalog-comparison.zip) includes each exact configuration, per-event outcomes, inputs and timing samples, plus real-process Stop and re-arm receipts for the default setting of every scenario. The [method and replay guide](evidence/CATALOG-COMPARISON.md) explains the separate timing window, independent ranking check and open-ended import limits.

### Change one input and watch the decision

Choose **Shared migration** in **Scenarios**. Set the estimate to 21 hours and next week's capacity to 17 hours. Run with those inputs and read the review in **Evidence**. Increase capacity to 18 hours and rerun. The five-hour move now fits without moving either delivery date.

**Ten-move recovery** is in the Engineering proofs group. Its default capacity is 18 hours, enough for all ten moves. Set it to 17 and Relay explains why the full repair is blocked. Open **Decision and constraints** to review the proposed or applied moves.

## Scenario families

The console offers twelve adjustable cases for estimates and capacity, supplier and file dependencies, staffing and equipment, incident work, scope and approvals. The same event and verification cycle also supports the three engineering demonstrations for the ten-move plan, the archived Flask release, and the published textile shift. Use **Scenarios** to change an input and **Evidence** to see the resulting decision and receipt.

| Scenario | Source change | Default result |
| --- | --- | --- |
| Shared migration | A common task runs longer | Move internal work and verify both delivery dates |
| QA coverage | Available QA hours fall | Move the audit to a team with the right skills |
| Late supplier access | A prerequisite moves later | Reschedule two tasks when the deadline still fits |
| Urgent maintenance | Authorized incident work arrives | Move internal training to free capacity |
| Unapproved scope request | A customer requests extra work | Open a review for a specific owner decision |
| Unavailable press | Equipment capacity falls | Record a review when the press cannot meet the load |
| Campaign sign-off | A required approval arrives | Resolve an open review |
| Routine re-estimate | Updated hours fit the plan | Keep the assignments and verify the new estimate |
| Two small deferrals | A shift needs more capacity | Move the two allowed tasks together |
| Cascading dependencies | A file milestone slips | Move proofing and staging in order |
| Supplier approval changes | An approval is withdrawn | Reopen the existing review |
| Choose the lighter move | Several repairs are feasible | Choose the least disruptive authorized placement |

## Public release event and private plans

Choose **Public Flask release** in the console to replay a recorded public release from GitHub, even offline. [Flask 3.1.0](https://github.com/pallets/flask/releases/tag/3.1.0) was published on November 13, 2024 at 18:29:05 UTC. In the supplied UTC calendar, November 10 is slot 1, so that publication maps to slot 4. The adapter keeps GitHub's release ID, URL, publication time and a digest of the fields it uses. The plan and permissions in this example are synthetic. The writes and readback occur in a local SQLite board. The [public-source receipt](evidence/public-release.audit.json) includes the provenance and confirms the local repair.

You can explicitly re-read the public GitHub release over HTTPS with `python3 -m relay release-event --live`. The response is converted to the local, versioned event without using the provider's identifier as the local version. A repeated delivery preserves the same job identity and does not commit again. The normal console uses the recorded public response.

For an offline replay through the watched inbox, use a fresh path. In the first terminal, start the worker.

```sh
mkdir -p .local/github-proof/inbox
python3 -m relay init .local/github-proof/board.sqlite flask-release --catalog examples/challenges.json --no-event
python3 -m relay supervise .local/github-proof/board.sqlite --inbox .local/github-proof/inbox
```

In the second terminal, publish the normalized event and verify the receipt after the worker prints a result with `"readback": "current"`. The proof commands work from either terminal.

```sh
python3 -m relay release-event --output .local/github-proof/inbox/supplier/001-release.json
python3 -m relay verify .local/github-proof/board.sqlite supplier/github/pallets/flask/185264271
python3 -m relay proof .local/github-proof/board.sqlite > .local/github-proof/audit.json
python3 -m relay stop .local/github-proof/board.sqlite
```

For other operational data, initialize a local board with `python3 -m relay init-plan .local/work.sqlite /path/to/private-plan.json`. An authorized adapter can publish the [same event shape](examples/migration-update.json) to its assigned directory. Keep both paths private. The supervised worker applies verified updates to the local SQLite board. Writing back to a production planning system requires its own authorized and tested connector.

## Production schedule replay

On the first **Run** screen, click **Run textile shift**. Relay starts a fresh local SQLite board with the bundled source data and opens **Evidence**. The result shows the verified start on machine MAQ118, any overlaps, and the original times of the twelve unchanged assignments. Expand **Assignments at their original times** to inspect the list. Download the receipt and save its displayed SHA-256 digest to verify that specific run. This path works offline.

The [Zenodo textile case](https://doi.org/10.5281/zenodo.4106746) by Bruno Mota, Luis Gomes, Pedro Faria, Carlos Ramos and Zita Vale publishes a machine schedule derived from real manufacturing data. The replay uses the Tuesday 07:00–23:00 shift of machine MAQ118. A source period is five minutes. The selected ironing run spans twelve periods, exactly one hour. Its recorded start is period 322 at 17:45 in the source shift calendar.

The importer checks the source files against pinned SHA-256 digests. It resolves published mode labels by matching the recorded machine power profiles against eligible input modes. Five exact one-hour runs enter the Relay board. The complete 13-assignment shift remains the reference for occupied time. The input lists the selected product, SMOOTH STRAP(A), with one ironing operation. The source ordering and collision rules do not involve that operation.

The simulation blocks its original one-hour window. The two later free windows are explicit replay permissions, and completing by the end of the shift is a replay constraint. Relay moves the operation to period 334 at 18:45 on the same machine. A separate read of the committed board checks all 13 intervals, with 12 assignments unchanged and zero overlaps. The write takes place in an isolated SQLite copy. The replay covers this shift and its authorized operation, with production energy optimization outside its scope.

For an offline replay from a terminal, run the same case from the repository root with a fresh output directory.

```sh
python3 -m examples.textile_replay --output .local/textile-replay
python3 -m relay verify-proof .local/textile-replay/proof.json --head "$(cat .local/textile-replay/proof.head)"
```

The replay can also use the original input and output files downloaded from [Zenodo](https://zenodo.org/records/4106746).

```sh
python3 -m examples.textile_replay \
  --input Input_JSON_Schedule_Optimization.json \
  --schedule Output_JSON_Schedule_Optimization.json \
  --output .local/textile-source-replay
```

The [reference result](evidence/textile-production-result.json) contains the source digests, projected operation and independent interval check. The [bundled source notice](examples/TEXTILE-DATA.md) credits the authors and records the MIT license.

## Planning limits and recovery

The planner enumerates permitted placements by minimum number of tasks moved, followed by hours, team changes and slot distance. Both the planner and the commit gate enforce a plan's explicit `recovery.max_moves` policy. It can be set up to ten. Existing plans without that field keep their two-move limit. A specific owner authorization stays bound to its review, board revision and proposed change.

Relay can keep a valid plan, commit a verified repair or record a review. A review distinguishes an exhausted search budget, an exhausted move policy and a fully searched infeasible plan. Before enumerating placements, Relay computes how many tasks must leave each overloaded team or machine slot even if every chosen move gives its maximum relief. It skips smaller move counts while preserving the order of all viable placements. The planner checks up to 5,000 alternatives and applies a repair only after completing the first feasible move count. In the [expanded ten-move case](evidence/ten-move-alternatives.audit.json), four tasks also have a third-week option. Relay checks sixteen allocations and still selects ten moves to week two. With seventeen hours in week two and no third-week options, the [capacity counterexample](evidence/ten-move-infeasible.audit.json) opens a review with zero moves.

A worker claims a job for five seconds. After expiry, a replacement can take over once with a new generation and the old attempt cannot commit. A second expiry leaves the work for review. If a watched worker crashes after commit, the continuous supervisor starts a replacement in the same epoch. Startup verifies the existing receipt, then resumes the queue. A [single injected crash](evidence/supervised-recovery.audit.json) leaves the service listening for a third event after verifying the first two. The proof also records Stop and re-arm. The supervisor permits two quick restarts and resets that allowance after 30 seconds of stable operation. Persistent failure returns a nonzero exit and records the reason. Stop cancels work at the board transaction boundary. A commit already completed before Stop is retained and audit-visible. See [Safety](SAFETY.md) for the local guarantees.

## Technical evidence

The [saved engineering report](tests/results.json) records 62 core checks, 12 default cases, 24 input variants, 36 live connector runs, 36 real-process Stop drills and 19,696 planner combinations. The 20 official trap inputs were rejected at the source authority boundary with zero board changes. Use **Test all scenarios** above for a fresh report, including the impact checks and all 15 native runs. [Search proof](evidence/ten-move-search-summary.json) · [Early solver benchmark](evidence/ten-move-comparison.json)

[Agent architecture](AGENT.md) · [Safety](SAFETY.md) · [MIT license](LICENSE)
