# Retained verifier decisions

An approved verifier signs a decision about the exact frozen candidate, input, criteria, work-order generation and committed plan. T3 reads the closed objects from its configured offline Git store and verifies their object IDs and SHA-256 digests. The public Ed25519 key is supplied by the owner outside the worktree in `SOBOL_VERIFIER_PUBLIC_KEY`. Configure `SOBOL_ORG_GIT_DIR` for the dedicated Git object store. Producers receive neither a verifier private key nor the authenticated owner route.

Use the authenticated localhost organization operation on a bound organization work order. The order must own an `input` Git blob ref. Its artifact and criteria entities must have that order as their nearest owning work order and have one `artifact` and one `criteria` blob ref respectively. Store canonical receipt bytes as a Git blob. The receipt can use `sobol.verdict.v1` or `sobol.tally-verdict.v1`. The server authenticates the signature with its configured independent verifier and checks the current native plan revision, criteria digest, branch revision, work-order instance, generation, subject and exact Git refs in the writer transaction.

```json
{
  "op": "review.submit", "branch": "organization", "request": "accept-feedback-2",
  "expected": 9, "order": "work", "result": "candidate", "criteria": "criterion",
  "key": "review-2", "generation": 1, "expectedPlanRevision": 1,
  "artifactOid": "<frozen artifact blob oid>", "criteriaOid": "<criteria blob oid>",
  "inputOid": "<input blob oid>", "receiptOid": "<canonical signed receipt blob oid>"
}
```

The signed result enters the retained T3 event stream as `sobol.review.recorded`. The same transaction adds a native command receipt and an organizational decision. Replay of the identical command returns its prior acknowledgement. Rebinding the same signed receipt to a new request or decision is rejected. V1 receipts identify a plan by digest, so a digest shared by two plan revisions is ineligible. Before publishing the SQLite decision, T3 atomically pins the input, candidate, criteria and evidence under `refs/sobol/reviews/<receipt-sha256>/`. These refs survive Git garbage collection and can safely precede a retried SQLite transaction. Accepted results become transferable with `decisionMode=verified` for that version. The separate owner-decision route has its own provenance. A rejection stays attached to the failing candidate even if the producer edits files or changes the plan. Every scoped native model request retrieves a bounded excerpt from T3, including the first primary request after transcript compaction.

Retain the verifier public key or its independently trusted fingerprints with the recovery materials. The offline history verifier requires an external trust anchor when a restored database contains signed outcomes. The complete signed observations stay in the event stream and in the pinned evidence blob. The compacted prompt carries at most 640 characters of evidence and references the exact signed receipt. A worker can read the capsule. Only the local owner operation admits a signed result.

From a prepared source candidate with locked dependencies, exercise the signed source, rollback negatives, transfer and native compaction together:

```sh
cd "$source_dir/t3"
SOBOL_TEST_REVIEW_OPENCODE="$source_dir/opencode" node --test apps/server/src/sobol/review.test.ts
```

The test creates temporary verifier keys and a local Git store. Two independent trust roots are involved in production: operator authentication chooses the review target, and the verifier key attests the outcome. This gate checks the evidence binding and the signed decision. Domain-specific graders own the quality of the underlying observations.

## Verified results after a recursive fork

A checkpoint can carry a signed result through several forks before reaching another installation. The receiver imports the exact Git objects, configures the original verifier's public key, and submits `review.reattest` against the imported checkpoint and the intended receiving branch. T3 checks the signed work-order instance and generation, the native plan recorded by that instance, the decision's origin, the accepted artifact and criteria versions, and the Git evidence. The receipt grants that branch permission to promote the exact accepted result. Each independently restored branch or derived fork needs its own receipt before promotion.

New native plan observations also record the stable origin of their work order. This covers an order created in one branch, reviewed in a second, then exported by a third. For older plans missing this field, the receiver can verify a checkpoint exported by the signing branch or a result signed by the order's founding instance. When neither condition holds, use a qualifying historical checkpoint that still identifies the signing branch. The result and its evidence remain visible in the imported history.

## When the producer ends a turn before repair

A fresh owner grant can enable completion checks by setting `planEnabled` and `completionEnabled` to `true` for the same work-order generation. On a completed Build stop with an empty background queue, OpenCode's native `experimental.idle` hook presents the actual assistant message ID to T3. T3 checks the current binding, active turn, available budget, plan revision, signed review, referenced material and authority for the organizational branch. Current signed repair evidence earns one continuation for that material. A second stop on that evidence, an accepted result, missing evidence or unavailable authority leaves the existing output available for inspection.

The reminder enters the current session's native inbox with a deterministic message ID, the affected artifact and the signed receipt reference. Normal input composition retrieves the current evidence. An interrupted call can be retried against the same stop ID. A later independent verdict records acceptance. New work after the native run has stopped follows the ordinary authorized resume path.

The candidate exercises a real OpenCode runner and SQLite inbox with a scripted model in the source-test job. The compiled graph-product trial uses the same signed repair, a premature natural stop, one additional request carrying its receipt, a worker edit and an independent browser check of the frozen result. The model and signer are isolated engineering fixtures.
