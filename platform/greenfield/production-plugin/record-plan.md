# Native work-order plan prototype

Variant C uses the native OpenCode Build loop and a single tool named `recordPlan`. Its input is an ordered array of 1–12 steps. Each step has a nonblank action in `text` and a nonblank observable check in `verify`, each at most 350 UTF-16 code units. Example tool arguments follow.

```json
{"steps":[{"text":"Change the title in the worker project","verify":"Open the app and read the updated title"}]}
```

The private T3 intent must specify `planEnabled: true`, and the isolated T3 launch must set `SOBOL_PLAN_PROFILE=1`. T3 passes this profile into its owned OpenCode process. The native permission policy must allow the `recordPlan` action for the Build agent. A1 defaults to its existing tool set. A stock B comparison uses the unmodified pinned OpenCode checkout, its own state directory and its native todo mechanism. The C process omits the native todo and goal-continuation plugins.

## Revision and acknowledgement

Each primary request scopes its session-context hook to the upcoming native assistant message. Before the model receives that request, the hook asks T3 to capture the work order's plan revision under that message ID. Rebuilding the same request retains the same snapshot. The compact user-data message carries the captured plan digest, revision, step excerpts and the bound criteria and artifact references. The latest visible tool diagnostic and the presence of a worker PNG after the last shell result come from the native transcript. After compaction the plan is reconstructed from T3. Missing observation history requests a fresh viewport. A1 supplies digests for the criteria and baseline artifact. The brief excerpt comes from the current transcript.

Tool execution uses that request's captured revision. T3 authenticates the active native session and work-order generation, verifies the canonical plan hash, commits through its SQLite transaction and returns the recorded revision and digest. OpenCode accepts only an acknowledgement matching the request binding, invocation, revision and digest. A conflict surfaces the current revision as a tool error. A missing response triggers one read-only receipt lookup with the identical command. If the commit cannot be confirmed, the tool surfaces an unknown outcome. No new model request or command identifier is generated to recover an acknowledgement.

The contained shell sends the same native message ID to T3. In this profile it requires a canonical plan for the relevant model context. A screenshot can provide evidence before planning. Both actions keep the worker binding and native permission checks from A1.

## Free verification

After preparing the sources with this branch's candidate lock and installing their locked dependencies, run the following from the repository on Linux with Node and Bun on PATH.

```sh
bash platform/greenfield/production-plugin/test-plan.sh /path/to/prepared/t3 /path/to/prepared/opencode
```

The runner starts an isolated T3 HTTP listener with the native admission module, synthetic active-session projections and a fresh SQLite database. It drives the native OpenCode model-request formatter, plugin registry, final tool guard and tool executor. A test proxy discards the first committed write response. Checks cover receipt recovery, replay across later revisions, stale and forged commands, unavailable capture, and the separation of transcript diagnostics from system instructions. No model endpoint is contacted.

The native CI job also runs the compiled T3 server and headless OpenCode with a deterministic loopback model. The fixture emits one `recordPlan` call, then checks the tool ACK and next capsule on the raw provider request. The runner joins the canonical plan blob and version to the native event and receipt in the completed turn's database. Its artifact is `native-a2-plan.json`. The receipt includes `plan.revision`, `plan.digest`, `plan.receiptAndEvent` and `plan.ackAndCapsuleAtModel`.

Whether a model independently chooses an effective plan, visual quality and a matched B/C product comparison require separate experiments. This prototype carries no activation or product acceptance.
