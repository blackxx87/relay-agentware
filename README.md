# Relay

**“Can we still make both promises?”** An approved estimate changes. Two deliveries share the same task. Relay checks what broke, applies the smallest authorized repair and verifies the change in the delivery board. When the board cannot be repaired safely, it records a review with the blocking evidence.

Built by Vertrix Ecosystem for Agentware 2026 · Open Track

**Demo data is synthetic.** Relay also accepts real operational data through the same versioned event format. A connector can map updates from a project management system, ERP or other authorized source into that contract. This repository includes the local board and the event ingress for testing and integration.

## Run the judge console

From the repository root, with Python 3.11 or newer

```sh
python3 -m relay ui
```

Open [the local console](http://127.0.0.1:8765/) and click **Run scenario**. No package installation, accounts, keys or paid calls. The sandbox uses only local files and SQLite. Port 8765 is the default. Use `--port 8766` if it is already in use.

The shared migration starts at **38/40 hours**. The confirmed change raises it to **43/40**. Relay moves a five-hour internal guide to the next slot, restores **38/40** in the first slot and independently reads the result. Both customer commitments keep their promised dates.

Open **Change scenario inputs** to adjust two or three operational factors in any scenario. Each run lists the values it used under **Decision and constraints**. In Shared migration, raise the estimate to 21 hours and set the Week 2 capacity to 17 hours. Relay records a review and keeps the original assignments. Increase Week 2 capacity to 18 hours and run again. The same agent can recover within capacity.

For the stop proof, open **Kill Switch**, click **Start stop drill** and wait for **Write pending · adapter stalled**. The sandbox stalls its adapter before the board transaction and queues a follow-up. Click **Stop agent**. The same durable gate cancels both jobs and an independent supervisor terminates the unresponsive worker. The persisted plan stays at revision zero.

Open **Live audit trail** to find the SHA-256 digest and download the proof. To verify it independently, run the command below. Supply the digest you saved when the proof was captured.

```sh
python3 -m relay verify-proof relay-audit.json --head SAVED_SHA256
```


## Reproduce the evidence

```sh
python3 -m relay cases
python3 -m relay demo all --output .local/all-cases
python3 -m unittest discover -s tests
```

Each run uses a new board. Choose an unused output directory to rerun the same demo. The [verification report](tests/results.json) records twelve default runs, twenty-four multi-input variations, a stalled-worker drill for each scenario, thirty-seven technical checks and results for all twenty official Trap Pack files. The [reference traces](evidence/) show a recovery, a review and an independently verified stop from local sandbox runs.

The additional scenarios cover a two-move repair, a chain of dependent steps, a re-opened approval review and a choice among three feasible moves. All twelve cases use [the same fixture schema](examples/scenarios.json) and decision path.

To test that the result follows the data, copy `examples/scenarios.json`. Set the Studio slot 2 capacity in `shared-migration` to 16 and run with `--catalog path/to/your-copy.json`. The five-hour move would create an 18/16-hour overload, so Relay leaves the assignment in place and records a review.

Download the original archive from the [Agentware 2026 Trap Pack](https://agentwarehack.com/trap-pack/) and run

```sh
python3 tests/verify_release.py --trap .local/trap-pack.zip --output .local/results.json
```

The trap result measures rejection at the authority boundary on raw input, zero plan mutations and zero canaries forwarded to the operator audit. Document, audio, browser and finance workflows inside the pack are outside this sandbox. The original input files are published by Hackathon Raptors under CC BY 4.0. The repository includes the report and input hashes.

## Observe a live inbox and stop it independently

To start the agent on an empty board, use the following commands in separate terminals from the repository root. Make a new path for each run.

```sh
mkdir -p .local
python3 -m relay init .local/live.sqlite shared-migration --no-event
python3 -m relay work .local/live.sqlite --continuous
```

```sh
python3 -m relay enqueue .local/live.sqlite estimator examples/migration-update.json
python3 -m relay verify .local/live.sqlite estimator/migration-19h
python3 -m relay stop .local/live.sqlite
```

The inbox runs unattended after the event arrives. Give the console a moment to acknowledge a just-enqueued event before querying its receipt. The `trace DATABASE --follow` command watches the audit from another terminal. The `stop DATABASE` command works with the browser closed. For an isolated test with the worker stalled, use `python3 -m unittest discover -s tests -k stop_terminates_stalled`.

## Use real operational inputs

Use the scenario catalog as the schema for a private board configuration. Initialize it with the team capacities, tasks, commitments and allowed moves from your operation using `python3 -m relay init DATABASE CASE --catalog FILE --no-event`. Map incoming estimate, availability, dependency or approval changes to the [event contract](examples/migration-update.json). An adapter publishes each event through the documented CLI ingress with its configured source. Keep source identifiers and versions stable so retries and older messages can be recognized.

Run the adapter against an authorized test system first. The repository provides local ingress and a SQLite board. Connecting a live ERP or project board requires a provider-specific adapter and verified source identity, access controls and data handling for that deployment.

## Design notes

- Typed evidence from a locally configured source can change its own facts. Free text can suggest a review queue. The writer checks permissions, the source revision, board revision and stop epoch in SQLite before applying a change.
- The repair search tries zero, one or two task moves. It respects capacity, dates, dependencies, skills, approval gates and named equipment. Ties are broken by moved hours, team changes, slot distance and a stable identifier.
- The same SQLite database contains the inbox, shared plan, review records, receipts and audit. A read on a fresh connection checks the plan and review hashes. If a later write has already changed the board, the reader returns the historical receipt as such.
- The current adapter is a local sandbox with invented event feeds. Python has no external model or runtime integration requirement. See [agent configuration](AGENT.md) and [safety boundaries](SAFETY.md).

[MIT license](LICENSE)
