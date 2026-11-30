# Console scenario comparison

Open **Evidence → Explore scenarios and saved results**. Choose a scenario, enter any allowed values and select **Show saved result**. The two cards show every event's stored outcome and reason, how many moves were made and how many search configurations were checked. Each card has the audit receipt for that selection. Open **Offline replay and control receipts** to copy the command or download the saved Stop, re-arm and native connector receipts where applicable.

The [complete archive](catalog-comparison.zip) includes all **19,704** normal configurations from the shipped catalog. There are **19,696** across the twelve operational scenarios, six for Ten-move recovery, one for the recorded Flask release and one for Textile shift. The four-extra-destinations benchmark is included as an additional case. The archive's `summary.json` lists the actual ranges, choices, defaults and per-scenario outcome counts. The comparison tool fails for missing or duplicate combinations and whenever the shipped catalog no longer matches the measured inputs. Normal runs use both engines, and each run begins on a fresh SQLite board initialized with the same plan, open reviews, ordered events and permissions.

The independent check enumerates the permitted placements on this finite catalog and ranks feasible results by moved tasks, hours, team changes, distance and a deterministic assignment order. It checks protected commitments, deadlines, prerequisites, approvals, skills and team and resource capacities. For each event it compares the independently expected mutation with a fresh SQLite read, checks the audit, then resubmits the same event to confirm it cannot write twice. The approval-withdrawal case exercises two ordered events and the lifecycle of a review.

Flask uses an archived release event with its pinned source provenance and a sandbox plan. Textile uses a projection of the published MAQ118 schedule and a simulated outage. The same inputs ran through both engines. Only the candidate has the bundled native textile connector and the independent interval check. The native candidate proof verifies 17:45 → 18:45, twelve unchanged assignments and zero overlaps.

The Stop and re-arm receipts come from one real supervised process per scenario at its default inputs. The adapter stalls *before* the board transaction by design. Stop cancels both jobs and leaves revision zero, and re-arm keeps both jobs cancelled. The existing technical suite separately covers the before-commit fence, a committed write retained after Stop, a worker crash after commit, continued intake and the retry limits. These drills cover the control mechanisms. The 19,704 normal cards describe normal persisted runs.

## Measure and interpret the timings

Every normal setting has one paired screening sample. Each scenario's default setting and the four-extra-destinations case have six paired repeats with alternating order. The repeated results show the local median and minimum–maximum range. Each sample sums the elapsed time from entering the in-process worker for each already-queued event to its return after readback has been recorded. SQLite transactions are included. Board setup, process startup, independent checks and proof export are outside the window. The screen describes a run as faster or slower only if it differs by more than 10% and 0.50 ms relative to the baseline. Everything else is marked similar. Treat individual timings as measurements on this machine. The shipped screen classified **848** normal settings as faster, **18,127** as similar and **729** as slower. Six fresh paired runs of the largest apparent slowdown in each of the eleven affected scenarios found no slowdown that met the threshold in four pairs and at the median. This follow-up samples one setting per affected scenario.

The initial matrix exposed extra work in short recovery searches. The revised engine reuses the initial constraint assessment and checks its execution fence in batches while keeping the transactional write fence. A separate 24-pair run of each selected default compared the original candidate with the revised engine. Urgent maintenance fell from 2.96 to 2.62 ms median, and its outcome and final plan were identical in every pair. The [timing follow-up](catalog-timing-follow-up.json) contains the samples and dispersion.

The **39.7%** result in the featured comparison comes from the previous [base ten-move CLI benchmark](version-comparison/README.md), which includes both CLI launches. It is a different interval from this matrix. Both are software timings. A cleared or avoided review is counted from verified outcomes independently of timings.

## Verify or reproduce offline

Run these commands from the root of an extracted package or a checkout.

```sh
python3 tests/compare_catalog.py --validate evidence/catalog-comparison.zip
```

To rerun the measurements, use a clone with both referenced commits in its local history. The accompanying Git bundle contains that history. Set up fresh detached checkouts once.

```sh
replay="$(mktemp -d)"
git worktree add --detach "$replay/baseline" c2b2db14394a243a4b339718b692c6afa13a5fb4
git worktree add --detach "$replay/candidate" d65fb41976eebb0b9028dcdcc6efa69ffdcd5447
```

Reproduce one listed configuration six times. The console displays the zero-based configuration index and full command for the current selection.

```sh
python3 tests/compare_catalog.py \
  --baseline "$replay/baseline" \
  --candidate "$replay/candidate" \
  --scenario ten-moves --index 3 --output "$replay/one-case.json"
```

To rerun the largest apparent slowdown in each affected scenario, use the same checkouts and replace the scenario and index flags with `--recheck evidence/catalog-comparison.zip`. Give the output a new JSON filename for this check.

For the short-search optimization diagnostic, create a checkout of `7be8d83`, use it as the baseline, and keep the revised candidate. Reproduce the urgent-maintenance default with `--scenario urgent-maintenance --index 1307 --pairs 24`. The same command accepts the indices in `catalog-timing-follow-up.json` for the other three defaults.

Remove the scenario and index flags and give the output a new ZIP filename to rebuild the full archive. The program uses Python and local SQLite without external services. A rerun on another machine can change the durations and creates new receipt heads. The sources and input-plan fingerprints remain in the archive.

## Imported plans

The console matrix covers its finite catalog. A private-plan import may contain up to 2,000,000 bytes of JSON with configured teams, resources, approvals, tasks, commitments and intake templates. Slots range from 1 to 365. Hours and capacities are integer units up to 10,000. The full import domain is open-ended in structure. Relay accepts policies with up to ten moved tasks, defaults older plans to two and checks at most 5,000 candidate allocations. It leaves a review and no unproven moves when it cannot verify a minimum within those limits.
