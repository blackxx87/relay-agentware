# Agent

Relay accepts a structured event from an allow-listed connector and observes the current board and source version. It decides whether to keep the new evidence, search for a repair or record a review. The database tool checks whether the decision is authorized, commits within the current epoch and produces a receipt. A separate read connection reconciles the result.

## Tools and resources

- Local inbox transport via watched connector folders or the CLI. Both share the SQLite queue, stop epoch and source-version checks.
- SQLite tool for board snapshots, constrained writes and independent readback.
- Local HTML console for starting sandbox scenarios, inspecting evidence and stopping the worker.
- Python 3.11+ standard library. No credentials, dependencies to install, network calls, or API fees for a sandbox run.

## Inference and planning

Relay uses a local multinomial Naive Bayes classifier trained on short project-authored examples. It suggests a human review queue for free text or abstains with the general queue. No LLM endpoint is involved. Text labels have no authority to change the board or select tools.

A bounded combinatorial search handles scheduling. An optimistic capacity lower bound skips move counts that cannot relieve the existing overload. Relay enumerates permitted placements by move count and ranks complete feasible assignments by hours moved, team changes, slot distance and a stable tie break. The transaction rechecks each move and all hard constraints. The move policy defaults to two and accepts an explicit limit from one through ten. Relay reports budget exhaustion rather than writing a repair whose minimum could not be verified.

## Demo and operational data

The twelve adjustable scenarios and the ten-move exercise use synthetic plans and inputs. The public Flask release replay uses genuine publication metadata with a synthetic integration plan. The adapter maps the recorded UTC date to a plan slot, retains the provider identity and uses a separate local source version. The textile replay imports a scoped slice of a published manufacturing plan and applies a simulated machine outage. The packaged board and intake are local. Any production adapter needs authentication and provider-specific permission enforcement.

## Permissions and human role

The local operator creates synthetic board state and binds the source on enqueue. The agent can attest only the event kinds configured for that source. The agent can modify internal assignments listed in the board policy and record a review. The owner handles any new permissions or changes to contractual commitments. The operator can end the active epoch and cancel old work from a separate process.
