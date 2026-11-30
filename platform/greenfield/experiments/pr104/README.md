# PR104 preparation

Generate an offline trial packet for original Bolt (A), stock OpenCode V2 through T3 (B), and OpenCode V2 through T3 with Sobol production tools (C). The packet carries the common literal task, arm recipes, a reproducible pilot order and a blank evaluator receipt. It reads local files and writes JSON to stdout.

From this directory, use Node 22+ and a local checkout of the [source repository](https://github.com/dimkk/hero-siege-poe2).

```sh
git -C /path/to/hero-siege-poe2 show 9ea1d879d5a8ddbe79fee4e03023792d83f8d03d:tools/bolt-diy/brief.txt > /tmp/pr104-original.txt
node prepare.mjs /tmp/pr104-original.txt > /tmp/pr104-packet.json
node --test prepare.test.mjs
```

The program checks the original bytes, applies the delivery and observation edits, then verifies the resulting task payload and titled Markdown against both frozen SHA-256 values. The generated games start from an empty tree. The source repository supplies the prompt. The automated tests use only local fixtures.

## Conditions for a future trial

The null values in `protocol.json` identify pending preflight evidence. A live trial requires independently accepted A2, a spending decision, a finite common budget and wall time, evidence of per-physical-attempt admission, effective runtime and tool fingerprints for each arm, and a verified common provider/account route, model, effort, sampling, limits, protocol and quota or tariff. Record unsupported settings explicitly. Pin all auxiliary routes to the same model and effort, or disable them. Verify serialized image, DOM, console and interaction delivery offline. Record actual endpoint vision evidence separately.

Record cache state, provisioning time, starter hash and arm-specific browser limitations before comparison. A protocol or initial-condition mismatch limits the report to description. Generate blinded reviewer labels outside producer workspaces after freezing outputs. The independent evaluator applies the same rubric to each arm and records evidence against each frozen artifact hash. Visual scores supplement mandatory product checks.

## Receipts and accounting

For each attempt retain its trial, unique `physicalAttemptId`, `logicalRequestId`, inference kind, actual model and effort, sanitized request digest, start/end times, outcome, cached/uncached input, output/reasoning tokens when available, measured charge and unit. Include retries, failed sends with uncertain outcome and auxiliary calls. Attribute C's internal verification to the producer. Use `externalAcceptance` for the common evaluator and include it in total costs. Use `null` for unknown quantities. `ledger.mjs` aggregates charge fields across a complete measurement set, rejects duplicate IDs and reports incomparable totals or cost per zero accepted artifacts as null.

Record each screenshot, DOM observation and diagnostic with its revision and whether it reached the producer. Log all post-start human and harness help, its role and duration. Record pre-start preparation separately. Keep raw traces and blinded assignments with the trial operator. The initial receipt contains no experiment results.

## Published Gloamward pilot

The separate Mac pilot compared Fresh Sobol (T3 with the Codex provider) and Superpowers (`codex exec`) using GPT-6 Luna Max. Its report gives each fresh product 5/5 and the archived Bolt product 4/5. Fresh Sobol took 2,247 seconds with 5,214,791 input and 113,901 output tokens. Superpowers took 3,326 seconds with 12,419,236 input and 178,088 output tokens. The archived Bolt run lacks a comparable usage ledger. The per-arm evidence includes a false `all_3_territories_shared_clear` check for Fresh Sobol and a false `incoming_damage` check for Superpowers. Keep those observations alongside the aggregate verdicts. The pilot informs coverage of two-client shared state, restart and reward idempotency. Its harnesses and artifact revisions differ from this pinned A/B/C experiment. [Pilot report](https://github.com/dimkk/model-intelligence-gym/pull/5) · [Pinned receipts and independent evaluations](https://github.com/dimkk/model-intelligence-gym/tree/9167a1a25b86145d3e3c5d596e494990014b36bb/results/sobol-factory-benchmark-v1/20261130-gloamward)
