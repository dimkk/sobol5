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
