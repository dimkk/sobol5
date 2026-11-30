# Retained A1 work-order history

Migration 123 adds the `sobol` aggregate to T3's existing `orchestration_events`. One local SQLite database owns one organization ID and a monotonic head. Within each work order a revision advances once per semantic change. Native chat events can create gaps in T3's global sequence. A semantic reader follows `stream_version` for its organization and checks its head.

| Recorded change | Source of the fact | Recovery meaning |
| --- | --- | --- |
| `sobol.order.bound` | Owner's validated launch intent and native run binding | Identifies the criteria, initial artifact, worker scope and exact native attempt |
| `sobol.tool.reserved` | Successful final tool reservation | A lost acknowledgement leaves the permit spent |
| `sobol.model.reserved` | Physical request admitted for the local fixture | Its outcome starts as `unknown` and consumes a slot |
| `sobol.model.settled` | First correlated receipt carrying usage | Repeated identical receipts leave the revision unchanged |
| `sobol.model.imported` | Existing pre-123 accounting row | Preserves the known state at upgrade, including an unknown outcome |

T3 writes the A1 projection, receipt and semantic fact in the same SQLite transaction. SQL triggers allocate the ordinal and per-order revision under that write lock. An insertion failure rolls back the change. The organization table holds its stable ID and the stream head. The log contains scope metadata and credential fingerprints. Store the database under the private control account, outside producer volumes.

## Upgrade and verification

Back up the isolated candidate database before running T3 migrations. Upgrade snapshots existing A1 rows in a deterministic order with the `a1-snapshot` provenance and validates their replay before commit. Historical order, human identity and exact issue times for prior permits were never collected by A1. New events distinguish the local launch authority from the bound worker principal.

Run from the patched T3 checkout:

```sh
node --test apps/server/src/sobol/admission.test.ts apps/server/src/sobol/semanticHistory.test.ts
node apps/server/src/sobol/verifyHistory.ts /absolute/path/to/statev2.sqlite
```

The verifier opens the database read-only, uses one read transaction, replays the retained events, and compares every A1 binding, tool permit and model attempt with its persisted projection. Its output includes the organization, verified ordinal and row counts. A gap, missing tail, scope violation or drift fails verification. The verifier cannot grant permissions, mutate projections, contact a model or launch tools. Native global chat subscriptions keep their existing bounded event family. The scoped reader is the verification entry point for this increment.

## Qualification boundary

This increment covers A1 binding, tool admission and model accounting. General work-order transitions, caller-supplied expected revisions on new commands, accepted artifact pinning, endpoint execution reconciliation and supported checkpoint/fork are later increments. Migration 123 must be retained by subsequent releases. Schema rollback after new facts needs compatible recovery rather than database rewind.

The tested file-backed cases cover migration, reopening, spending reservations once, mismatched model parameters, corruption detection and blocked rewrites/deletes, including `INSERT OR REPLACE`. A targeted test in the upstream maintenance suite exercises the full native prune and thread-purge functions:

```sh
pnpm exec vp test run apps/server/src/orchestration-v2/ProjectionMaintenance.test.ts -t 'retains Sobol history'
```

That upstream suite requires the full pinned workspace. Runtime acceptance of the complete B1 work package also requires its crash, recovery, blob and durability checks.
