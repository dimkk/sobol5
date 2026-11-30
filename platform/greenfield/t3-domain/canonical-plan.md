# Canonical plans in T3

A private launch intent with `planEnabled: true` and the owner process setting `SOBOL_PLAN_PROFILE=1` enable canonical plans for the bound native OpenCode session. T3 compares both settings and refuses a changed binding on retry. It forwards the setting to the guarded provider child. Existing intents use the A1 behavior.

Migration 124 stores the plan profile, captured context revisions, immutable plan bodies and committed plan versions in the existing T3 SQLite database. Each plan body contains one to twelve steps with `text` and `verify`. SHA-256 identifies the UTF-8 JSON serialization in that field order. Text preserves whitespace and each field is limited to 350 UTF-16 code units. Committed content has a `sha256:<hex>` reference. Distinct stable invocation IDs identify individual proposal commands.

## Local protocol

Each request uses the A1 loopback admission endpoint and the worker bearer credential scoped to the native session, work order and generation. The guarded provider supplies the native assistant message ID as `contextKey`.

| Request | Result |
| --- | --- |
| `plan.capture` | T3 stores the head revision on the first capture for that context. Repeated captures return that snapshot. A fresh work order returns revision zero and a null plan. The reply includes the artifact and criteria references from its binding. |
| `plan.record` | T3 checks the body digest, invocation ID, captured revision and current head. It commits the next version, content, retained semantic event and native command receipt in one transaction. An exact retry returns the stored acknowledgement. |
| `plan.receipt` | T3 reads the original acknowledgement for the same scoped command and digest. Recovery is available after the native run terminates. A missing receipt returns 404. |
| `shell` | A plan-enabled work order requires a committed head. The shell context must have captured that head or authored it. A stale context cannot obtain a lease. The A1 allowlist and one-shot lease apply. |

A revision conflict returns HTTP 409 with the current revision. Invalid credentials, changed command bodies, unsupported inputs and out-of-scope writes return HTTP 403. A failed receipt insert aborts the complete plan transaction.

## Verification

The B1 read-only verifier replays plan-enabled and plan-committed facts. It checks the native receipt, event sequence, captured revision, content address and canonical body of every committed version against the projection. A captured context is an input snapshot, and only committed plans contribute to work-order history.

Run in the prepared, dependency-installed T3 tree:

```sh
node --test apps/server/src/sobol/admission.test.ts apps/server/src/sobol/semanticHistory.test.ts apps/server/src/sobol/plan.test.ts
node apps/server/src/sobol/verifyHistory.ts /absolute/path/to/state.sqlite
```

The isolated cross-runtime fixture uses the production handler and migrations over an in-memory database with seeded native projections. `SOBOL_PLAN_PROFILE=1 node apps/server/src/sobol/servePlanFixture.ts 0` prints the ephemeral loopback port for the native OpenCode contract test. The test needs no model or package runtime in the worker. A production build, artifact freeze, verifier decision and durable completion belong to subsequent work-order stages.
