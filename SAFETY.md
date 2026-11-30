# Safety

## Write boundary

The operating system account that owns the local board is trusted. The agent API separates trusted connector identity from the event payload. It accepts known event kinds, versioned records and authorized placement changes. Text, unknown connectors and undocumented fields cannot grant authority. For a file-based adapter, the operator binds source authority to the private connector directory. Keep write access to the owner channel restricted. A scoped owner authorization is tied to an open review and the exact board revision. It can grant one assignment or confirm one matching scope proposal. Conflicting scope observations require a fresh proposal before authorization. All hard scheduling constraints still apply. The sandbox has no tool for sending messages, making purchases, deploying or deleting records.

The writer revalidates the event and each permitted move in a short SQLite write transaction. It checks the current execution epoch, job claim and board revision before writing. The accepted event, applied moves, review and completion receipt are committed together. Equal and older source versions cannot overwrite newer evidence. An absent or conflicting value goes to review with the previous confirmed value preserved.

## Operator stop

`python3 -m relay stop DATABASE` persists a closed gate and marks all queued and running jobs cancelled in one transaction. The browser button reaches the same gate. The worker polls the gate during interruptible waits and during bounded search. The database requires the same live epoch for the final transaction. A stopped worker cannot write through a later re-arm.

Stop and the short commit transaction are serialized by SQLite. A commit that wins that race is preserved with its receipt, and the stop reports the last committed revision. After stop is persisted, the former epoch cannot approve a write. A stopped board stays stopped across process restart. Re-arming is explicit. Cancelled job identities remain cancelled. A supervised worker stays bound to the epoch in which it starts. For the stalled-adapter drill, the separate supervisor waits 250 ms for cooperative exit and terminates its own child process if necessary. The injected stall occurs before the SQLite write transaction. The stop command and suite can exercise this with the console closed.

The measured stop times in [the release report](tests/results.json) include launching the separate stop command and waiting for the worker to exit. They are observations on the sandbox, including a delayed read, a pending write and a pending write with another job queued. They are not a latency guarantee for remote connectors. Recovery search and delayed local calls are interruptible. A disk failure or a terminated process may require operator intervention before new work can be admitted.

## Worker recovery

A claim has a durable generation and a five-second lease. The transaction checks that the worker still owns the current generation and that the lease and stop epoch are valid. If an attempt expires, a new worker can claim it once. The supervisor observes the lease of its own child process, terminates a blocked child and reconciles the expired claim before starting a replacement. A second expired attempt leaves the job in `needs_review` with no partial assignment changes. A running claim from the older schema with no lease is left for review during upgrade. Use one version of the worker on a board during an upgrade.

The receipt and the board update are in the same transaction. A continuous supervisor replaces an exited worker while its epoch is still active, including when the worker exited after commit and no job is marked running. Startup checks receipts without a readback and independently verifies the saved state before processing new work. After two quick restarts, the next failure records restart exhaustion and returns a nonzero status with remaining work preserved. The restart allowance resets when a worker runs for 30 seconds. A supervised worker never starts against a closed epoch. A repeated event retains the original job identity. These recovery guarantees cover the local SQLite board. A write to a separate provider would need its own idempotency and reconciliation protocol.

## Verification and data

The append-ordered audit records sources, versions, decisions, rejected alternatives, stop, commits and readback. It keeps a hash rather than the raw value for unsupported structured fields and omits untrusted document payloads. A fresh connection verifies a receipt against the current board or locates the historical commit marker after later writes. The downloadable proof chains all exported events and the recorded board checkpoint using SHA-256. The verifier rejects changed, missing or reordered entries. Retain the final digest independently to detect replacement of the entire proof. The export does not digitally sign a source, encrypt data or prevent a local administrator from changing the database before export.

Keep the board file, its audit and the application on local storage controlled by the operator. The console is loopback-only and requires the local origin on write requests. It is a synthetic judging environment. A production connector would need authentication, independent provider evidence and permission checks appropriate to that system.
