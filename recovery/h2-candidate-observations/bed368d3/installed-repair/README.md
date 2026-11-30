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
