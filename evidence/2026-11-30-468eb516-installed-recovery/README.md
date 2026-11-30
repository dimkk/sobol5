# Installed recovery probe for historical 468eb516

Runtime source 468eb516b0998e78e31df5c73ca5c4ef35243b71, Linux candidate run 46436821918, artifact 15387319272. Extractor SHA-256 32408b5a96dcf2dcdb17d75e03d38ea0b843aefb8e671181ffa98f574f5b692c. The two probes ran on the same freshly extracted tar, in separate Linux user and network namespaces with only loopback enabled. The original extractor reported 5177 entries and 1163245526 uncompressed regular-file bytes. Each probe checked the delivered operator toolkit and generation before starting T3.

- original-receiver.json contains the unmodified output of the source revision's Handoff 2 installed.py with the archived runtime, original frozen MCP catalog and isolated HOME. The stock-turn invocation in the old harness selected the protected executable through its legacy default. Its stderr reported `Unsupported package for release-witness-provider/release-witness-model: @opencode/ai/providers/openai-compatible`. Execution stopped before Office or cross-machine cutover. No external model or provider credentials were used.
- explicit-stock.json contains the unmodified output of pinned_stock.py from bbafb822fcbd2756d78c68d291cc17a37b8d921e, which explicitly selects the delivered stock OpenCode and runs one real T3 turn against an isolated local HTTP receiver. Both exact binary hashes, native run identity and physical request digest are in the receipt.
- Local machine dates are 2026-11-30. The full Stage I release remains HOLD pending a qualified current package. A historical kit and a one-host regression cannot qualify E2E-03.

Receipt SHA-256 values, in the above order, are 5262840caeea9b5f90b329885af15fc8fbe37364bd8cdcca590402d0a14e0b00 and a209cfc50f313cb01d9455dbbe179a81516479a9a47bb6553bd515ed46dd1593.
