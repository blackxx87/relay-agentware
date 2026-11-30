# Agent

Relay accepts a structured event from an allow-listed connector and observes the current board and source version. It decides whether to keep the new evidence, search for a repair or record a review. The database tool checks whether the decision is authorized, commits within the current epoch and produces a receipt. A separate read connection reconciles the result.

## Tools and resources

- Local inbox transport via watched connector folders or the CLI. Both share the SQLite queue, stop epoch and source-version checks.
- SQLite tool for board snapshots, constrained writes and independent readback.
- Local HTML console for starting sandbox scenarios, inspecting evidence and stopping the worker.
- Python 3.11+ standard library. No credentials, dependencies to install, network calls, or API fees for a sandbox run.

## Inference and planning

Relay uses a local multinomial Naive Bayes classifier trained on short project-authored examples. It suggests a human review queue for free text or abstains with the general queue. No LLM endpoint is involved. Text labels have no authority to change the board or select tools.

A bounded combinatorial search handles scheduling. It evaluates authorized placement alternatives against hard constraints and chooses the lowest-disruption valid candidate within its declared search space. Scores rank feasible placements. Hard constraints still enforce capacity, authorization and commitments.

## Demo and operational data

The demo and checked-in traces use synthetic data. The same input contract accepts versioned operational events from a real system after an authorized adapter maps its data and binds the source. The packaged board and intake are local. A production adapter supplies authentication, provider-specific identifiers and permission enforcement.

## Permissions and human role

The local operator creates synthetic board state and binds the source on enqueue. The agent can attest only the event kinds configured for that source. The agent can modify internal assignments listed in the board policy and record a review. The owner handles any new permissions or changes to contractual commitments. The operator can end the active epoch and cancel old work from a separate process.
