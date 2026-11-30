# Native synthetic services audit

This profile uses the existing compiled T3, its bound OpenCode V2 turn, a retained worker, and the public XHTML register. The worker receives the register, the scope, a deterministic report generator and an initial evidence-selection policy. The reference report, grader and private review key stay outside the worker.

After recording the plan and reading the primary records, the native shell generates the first CSV annex and XHTML conclusion. The controlled policy defect treats a draft as confirmation for the second placement. A separate host-side reader freezes the two actual worker files, checks them against the original source and signs the specific defects. The native turn reads the signed rejection. Its next allowed shell operations change the evidence rule to signed records and generate a new report. The draft and corrected grants each bind their expected source SHA and evidence policy. A duplicate attempt to spend either grant is denied by the native reservation ledger. A reader in a fresh CI job receives both frozen pairs and the public key. That job checks the run-bound signed observations, redoes the calculations and inspects the rendered result.

The report generator accepts the published six-column synthetic XHTML row format, one order and one canonical claim and signed record per placement, and one outstanding placement. Each version includes the SHA-256 of the source, evidence locators in each CSV row and a conclusion consistent with the selected proof. The worker publishes a readiness manifest after both document writes. A mismatched partial write is rejected during capture. Re-running the transformation completes the pair.

The actor follows scripted loopback tool decisions. A deterministic subject-specific program calculates and writes the documents. The receipts distinguish this execution from a model-authored audit or a qualified business opinion. No client data, private Auditoria implementation or external inference is used.

Use the prepared native candidate and the same retained-worker toolchain as the engineering qualification:

```sh
python3 platform/greenfield/native-smoke/run.py --t3 "$CANDIDATE/t3" --opencode "$CANDIDATE/opencode" \
  --t3-bundle --opencode-bin "$CANDIDATE/opencode/packages/cli/dist/cli-linux-x64/bin/opencode" \
  --audit-output "$OUTPUT" --receipt "$OUTPUT/native.json"
```

The native receipt records the work order, actual settled attempts, physical request hashes, token counts, authorized worker actions and pinned executables. The producer writes the signed observations into `before.json` and `after.json`, the public key into `reviewer-public.pem`, and content-addressed frozen output into `store`. Only the input hash, plan digest, work order and public-key fingerprint are passed as expected values from the producer job to the independent job. Source and criteria are pinned by the verifier's checkout.
