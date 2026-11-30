# T3 binding and local admission

Apply the T3 patches in filename order to the pinned upstream checkout. The patched server requires a dedicated A1 profile. Prepare one private launch intent on the control host for one existing T3 thread, one owned OpenCode V2 instance and one rootless worker. Set `SOBOL_A1_INTENT` on the T3 process to the absolute path. A regular file owned by the T3 account with mode 0600 is required. Keep both the file and its parent outside the producer's workspace and volumes.

| Field | Meaning |
| --- | --- |
| `commandId`, `workOrderId` | Stable owner intent and work order identifiers |
| `threadId`, `providerInstanceId` | Exact native T3 target chosen before dispatch |
| `generation`, `workerId` | Positive generation and the complete ID returned by worker start |
| `credentialDigest` | Lowercase SHA-256 hex of the 64-lowercase-hex scoped bearer, hashed as UTF-8 |
| `criteriaDigest`, `artifactDigest` | SHA-256 hex of frozen criteria and initial artifact |
| `fixtureUrl`, `maxModelAttempts` | Loopback HTTP chat completions fixture with an explicit port and a 1–1000 attempt limit |
| `browserUrl` | Optional exact worker loopback target such as `http://127.0.0.1:4180/` for one `browser_screenshot` |
| `allowedCommands` | Array of up to 32 literal native shell command strings; an empty array closes shell admission |

The native run-start transaction stores its receipt, the final provider session binding and the worker scope before the provider turn executes. Admission checks the active native thread, run, attempt, generation, exact invocation and worker bearer at the existing T3 listener. Loss of a tool reply leaves the reservation spent. The first profile admits a literal shell action at most once per work order and generation; it cannot infer whether an interrupted action finished. It supports one run/attempt per order. New work, continuation or handoff requires a separate qualified binding protocol.

The OpenCode control process receives `SOBOL_T3_ADMIT_URL`, `SOBOL_WORKER_TOKEN`, `SOBOL_WORK_ORDER_ID`, `SOBOL_GENERATION` and `SOBOL_WORKER_CLI` from the control host. These variables are private launch configuration. The producer worker must not have access to the control host, its config directories or its loopback.

Run the native T3 SQL tests from the patched T3 checkout with the pinned dependencies installed:

```sh
node --test apps/server/src/sobol/admission.test.ts
```

This test uses the T3 SQLite driver with fixture projections. The end-to-end fixture must separately verify the actual owned native process, the live T3 projection mapping and final worker effects.
