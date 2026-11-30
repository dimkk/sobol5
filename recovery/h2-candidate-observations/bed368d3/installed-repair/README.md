# bed368d3 installed repair — first real receiver failure

Subject runtime and OCI were produced by run 46509824186 and retained with full read-back in unpublished recovery release 464009598.

The first reuse run after preventing the rootless worker from consuming the receiver script was:
https://github.com/dimkk/sobol5/actions/runs/46524394447

All three independent clean installations reached installed.py and failed closed at the same production guard:

- runtime SHA-256: 0f97a869b2aa8efbcb3f89aebc1e2ecb9f177b845987c1f531d4464e1530730d
- generation: 1ae3ee77febc6b7e09cca716f3ffc9eb7ba4eafa921690dff3b3f91f48148944
- error: ValueError: worker runtime directory must be owned and private
- source: runtime_health.py / recovery.require
- API artifact 15428164670: 4572 B, SHA-256 b6bc8448c79c54e2111524e5eb16961d9cef872685fec2fdaa4066385ce201b3
- MCP artifact 15428502269: 4465 B, SHA-256 e1b1bd589b901a8c224ed052873747de55075fe422e26d7aeb595eea7dab71ca
- Office artifact 15428229363: 4456 B, SHA-256 55f0427be769a431eb2c81642e8738816d5592d4883bd700e4afedb2e414c054

Each ZIP includes the exact counterexample receipt, public OCI observations, supervisor.log and reviewer-control.log. The DBus/Chrome messages are incidental; the retained Python traceback identifies the guard that stopped all three surfaces.

This is recovery evidence, not release acceptance.

## First installed functional counterexample after receiver fixes

The second exact-subject reuse run was:
https://github.com/dimkk/sobol5/actions/runs/46525046028

After restoring the receiver runtime directory to mode 0700, all three clean installations passed bootstrap, clean-state checks, independent provider registration, asset import, organization/topology/delegation setup, immutable input, admission and the S10 native binding. The same canonical T3 work then failed before terminal settlement on every surface; E2E-01 therefore remains incomplete.

- API artifact 15429078381: 28394 B, Actions ZIP SHA-256 8db29899e7a95a9d477023c872b5e2a2bff1bce9d03322b4fab4398ed692a06f; failed before the S10 binding receipt was appended.
- MCP artifact 15429741036: 28673 B, Actions ZIP SHA-256 3ff4c255c83a6ec4aa3872facd4c2c368547ac5ab37a281ff84f46c1032722dd; S10 recorded running/running, then the native run failed.
- Office artifact 15428438052: 31164 B, Actions ZIP SHA-256 1f075bd337a33b601d3e1b6cbd38735f24158f20f14c12d5757cdccb183132ef; S10 recorded running/running, then the native run failed.

The exact ZIPs below contain the original receipts and retained logs. A bounded diagnostic rerun is tracked separately; these bytes remain the unmodified counterexamples.

## Bounded native failure diagnostic

After making provider-registry convergence and MCP reinitialization deterministic, exact-subject reuse run 46528659990 reproduced the same native failure on API, MCP and Office.

Each surface admitted and bound the funded S10 work, sent exactly three accepted physical requests to `release-witness-provider`, then failed with the identical bounded failure object:

- class: `provider_error`
- code: `unknown`
- message: `Native plan admission refused`
- failure SHA-256: `153c48a4141df9a4018a2c3cea71a08b155241385b222f193ed3aef162d7c839`

No `installed-wire-reservation` was recorded, proving the verifier's route callback was not reached although the physical receiver accepted the POSTs. The verifier had searched for a JSON object beginning with `plan`, while the stock runtime supplies the official `[Sobol managed work plan] ` capsule. Commit abe532a1 changes only the independent capsule parser.

- API artifact 15430429085: 28840 B, SHA-256 `4be5e2b2e57086cee1c5da5fdafadcb930e2982c9c9d2f874f227cb37df5d9c2`
- MCP artifact 15430653779: 28961 B, SHA-256 `c123ed379d8ac00bdc588284503e15ccd76c6062f03fbd00858d70dfdc174513`
- Office artifact 15431225488: 31431 B, SHA-256 `c7a5dcdc712bbc33b0e87694162f0eb0dce05121d7c22381c5dacd5a3f92c028`


## Route-decision correction and exact originals

Exact-subject reuse run 46533073771 at verifier 5456f5944040a5db78d4cb5bcfb8c4c860594f2e disproves the earlier inference that the route callback was not reached. On API, MCP and Office, all three accepted physical requests had exactly one active route; the literal work-order ID matched and selected that route on every ordinal. The earlier “callback was not reached” sentence is superseded.

Because no `installed-wire-reservation` was appended, the remaining fault is inside the selected callback before its reservation observation is committed. A follow-up bounded diagnostic records only exception type, a truncated message and its digest.

- API artifact 15432996810: 29070 B, Actions ZIP SHA-256 `64c535f61b77e577ee1b1e8251a6c962568a3d5509595cf682e2443d51e19960`
- MCP artifact 15431323773: 29171 B, Actions ZIP SHA-256 `29ac717744d65ad757d55442998ba4a2f82e07f25222894298090b2586fb10a0`
- Office artifact 15431819529: 31512 B, Actions ZIP SHA-256 `1cc8a970960101e35437cf919183a3de73dc179c28c83214b930c135dedcf2e3`

All three retain the unchanged subject SHA bed368d3b0e9411063b9be852f4e477c88bb5327 and identical native failure SHA-256 `153c48a4141df9a4018a2c3cea71a08b155241385b222f193ed3aef162d7c839`.


## S10 production boundary and exact originals

Exact-subject reuse run 46535598649 at verifier b62a570ac86262949bac7128aee2b7022bdcf7ef separates pre-S10 keeper traffic from the managed S10 attempt. All three installations report:

- physicalRequestsBeforeActivation: 3
- postActivationPhysicalRequests: 0
- managedPlanInput: true
- producerBound: true
- nativeGrantRows: 1
- planSnapshots: 0
- planPosts: 0
- failure: provider_error / Native plan admission refused
- failure SHA-256: `153c48a4141df9a4018a2c3cea71a08b155241385b222f193ed3aef162d7c839`

This proves the production failure is before any S10 provider request. The three earlier POSTs and route decisions belong to keeper-turn setup traffic, so earlier parser/callback diagnoses are superseded.

Production source then identified the exact fail-closed cause: `officeNativePlan.nativeWorkPlan` validates the canonical T3 `turnAttempt` with `planIdentifier`, whose character class rejects percent-encoded `%`. OpenCode passes the canonical run-attempt identity verbatim. Draft PR #119 changes only that boundary to a bounded opaque attempt identity and adds a real encoded-ID regression. Installed rebuilt qualification remains required.

- API artifact 15435245478: 28925 B, Actions ZIP SHA-256 `d462c0e15a360f41deb7e01f75ee5e841f92c2bb749a8b5c5ea9e55f266815b8`
- MCP artifact 15435050866: 29107 B, Actions ZIP SHA-256 `1ceda837c2779f91e8c3599ee3486997d5686ba5f005ffc644b71ee0031ba967`
- Office artifact 15433812444: 31599 B, Actions ZIP SHA-256 `c00e2767884a06f8f2be4e357f5e9ab36e76356c9f1f7b0b2e07c33a76ebc42c`

These ZIPs are unmodified Actions originals for the unchanged product subject `bed368d3b0e9411063b9be852f4e477c88bb5327`.
