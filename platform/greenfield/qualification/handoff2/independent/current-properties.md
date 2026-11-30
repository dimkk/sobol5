# Current native graph properties

The current graph reviewer runs the actual native SQLite organization transaction against an independent in-memory semantic graph. Each invocation records the exact checked-out commit, including a pull request's head commit. The original historical workflow and trace retain their original source identities.

| Frozen criterion | Current executable evidence | Receipt scope |
| --- | --- | --- |
| PROP-01 | At each generated command cut, compare the entire observed semantic graph with its independent reference. Replay twice, compare canonical hashes, enforce SQLite query-only and unchanged write count. | PROP-01 |
| PROP-02 | Fork three generated subtrees and the full organization at fixed cuts. Compare internal remapping, external identities, immutable Git references and origin uniqueness. Mutate each child and check donor graph and snapshot bytes again. | PROP-02 |
| PROP-03 | Native generated fork budgets exercise allocation, reservation, settlement, unfunded resume and duplicate commands. Delegated inherited limits and narrowing scope across the full generated campaign still require assertions. | Open |
| PROP-04 | Native schedules exercise historical reads with a fixed page limit. Independent acceptance evidence, generated pagination boundaries and reconstruction across every page still require assertions. | Open |
| MODEL-01 | Native linear command schedules track order lists and branch revisions. The complete eleven-invariant reference model still requires coverage. | Open |
| MODEL-02 | Current schedules execute commands in sequence. The concurrent histories, explicit happens-before relations and linearization oracle still require coverage. | Open |
| MODEL-03 | The graph campaign preserves donor cuts and independently checks reads. A generated kill/restart sequence with a recovery authority oracle still requires coverage. | Open |

The reusable workflow accepts the full source SHA, subject and manifest digests and the same-run frozen dossier artifact. A second machine verifies the subject, source tree, lock, reducer, Node digest, campaign schedule and every report anchor before granting its engineering review key exactly the first two criteria. These source-layer receipts record `installed: false`. Installed end-to-end acceptance and owner acceptance retain their separate gates. The workflow exports `review_sha256`, `trust_sha256` and `review_artifact` from its signing job.

For local reproduction, run `generated-graph.mjs CHECKOUT REPORTS` with the pinned Node executable and then `review_graph_properties.py observe --repo CHECKOUT --reports REPORTS --node NODE`. The report records 128 schedules, 5,120 fixed cuts and 512 forks. A failed semantic comparison retains the generated command prefix and seed in `generated-counterexample.json`. The reviewer also rejects a missing schedule, stale source, a missing fork cut, a short replay and altered Git bytes.
