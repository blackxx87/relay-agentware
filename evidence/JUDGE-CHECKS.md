# Judge checks and supervised plan replay

Start at [Try Relay](../README.md#start-here--try-relay). All commands on this page run from the repository root on Python 3.11 or newer.

## Test all scenarios

```sh
python3 -m relay test-all --output .local/judge
```

This creates a fresh uniquely named run directory and keeps earlier runs. It starts the actual connector and worker for each of the 15 defaults, including the recorded public Flask release and the published textile shift. Each normal run records its own receipt and verifies the readback. Some valid outcomes are reviews or unchanged plans. The report separately records 67 unit checks, 36 live connector runs, 36 stalled-process drills, the planner sweep, the 20 official trap inputs, and offline validation of the saved catalog evidence. A failed required group makes the command exit nonzero. If an input-dependent group was skipped, its reason appears in the report. The official archive is bundled with [its attribution](../examples/sources/README.md). Optional flag: `--trap /path/to/original.zip`.

Allow two to three minutes for the full run on a typical laptop. The command prints the run directory and the location of `report.json`. Use the per-case receipt paths and saved heads in that report. In the console, **Run now** creates a new run for the selected scenario. **Inspect saved evidence** opens previously measured configurations in Reports.

### Saved comparison and full regeneration

The included verification opens and validates the saved result matrix. It verifies the 19,704 settings, the additional case and 39,602 receipt chains offline. The separate generation command reruns both pinned code revisions on new boards. It takes several minutes and needs Git history with the measured commits, either from a clone or the accompanying Git bundle. Follow [the exact regeneration commands](CATALOG-COMPARISON.md#verify-or-reproduce-offline) and write into a new output file.

## Run your own plan

```sh
python3 -m relay run-plan --output .local/judge
```

The default imports the bundled [sample plan](../examples/company-plan.json). A supervisor starts on a fresh local SQLite file and acknowledges its inbox watch. The command then publishes the [sample estimate event](../examples/migration-update.json) from the estimator channel. Relay decides, commits and independently reads the result. The result points to a fresh receipt, saved digest and shutdown receipt. The supervisor exits at the end. Its board path and Stop command are printed before delivery so an operator can stop a pending run from another terminal. The sample's expected outcome is a verified one-task repair.

Replace the two inputs and choose the proper source for the event.

```sh
python3 -m relay run-plan --output .local/judge --plan examples/company-plan.json --event examples/migration-update.json --source estimator
```

The plan requires teams (slot capacity and skill list), tasks (team, slot, deadline and integer workload), commitments (protected task groups and deadlines) and objects for equipment, approvals and intake templates. Give a movable task explicit allowed team and slot pairs. Integers are in hours for workload and capacity and unitless ordered slots for dates. Relay checks the selected source against the event kind. For example, estimator supplies estimates, staffing supplies team capacity, scheduler supplies equipment availability, supplier supplies milestone changes, and owner supplies explicit approvals. Each event includes an ID, kind, target, value, version and source reference. [Operational schema and authority details](../AGENT.md)

For a different outcome with the same plan, save this input from the repository root and rerun with `--event .local/over-limit.json`.

```sh
mkdir -p .local
python3 -c 'import json,pathlib; source=pathlib.Path("examples/migration-update.json"); event=json.loads(source.read_text()); event.update(event="migration-22h",value=22,reference="record/migration-22h"); pathlib.Path(".local/over-limit.json").write_text(json.dumps(event))'
python3 -m relay run-plan --output .local/judge --event .local/over-limit.json
```

The new estimate exceeds the capacity that the authorized move can free, so Relay records a verified review. The supervisor does not grant a missing approval. The destination in both runs is the generated local SQLite file. The archived Flask and textile inputs run offline. Only the separate command `python3 -m relay release-event --live` reads GitHub over HTTPS. ERP or Jira write-back requires an authorized connector.

To check a receipt independently, use the `receipt` path and `sha256` value emitted by the command.

```sh
python3 -m relay verify-proof /path/to/receipt.json --head SAVED_SHA256
```
