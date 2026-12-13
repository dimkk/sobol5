# Production cutover after a portable restore

Use the loopback owner endpoint `POST /api/sobol/v1/organization` on each installed server with its own current owner bearer. These administrative commands require a whole-organization scope. Obtain the bearer through the installation's normal owner sign-in. A browser or provider binding cannot carry out the cutover.

1. On the new installation B, send `{"op":"cutover.target","requestId":"<UUID>"}`. Keep the entire returned `target` object, including the local authority and random reservation. Retrying that request ID on B recovers its reservation.
2. Pause the entire source organization A, drain native work, and checkpoint its current revision. Export the exact checkpoint using `state.export`. Copy the verified portable bundle to B and restore it using its independently obtained manifest digest. B keeps the restored branch paused. Review actual native effect evidence and resolve any ambiguous external outcomes.
3. Read each host's stamp with `{"op":"cutover.status","scope":{...}}`. Build `expected` from `branchRevision`, `policyRevision` and `activationGeneration` (the status field named `generation`). A whole scope has `rootId:null` and `extent:"subtree"`.
4. On A send `{op:"cutover.retire",scope,expected,manifestDigest,target}` with B's saved reservation and the exported SHA-256. **Successful retirement permanently disables A for this branch.** Native SQLite commits the retirement seal and grant invalidation before returning success. The source checks that the exported checkpoint still names its paused head and that its attempts, reservations and leases have terminal evidence. If quiescence cannot be established, the command refuses retirement. Repeating a successful request for the same target and manifest returns the retained seal.
5. Transfer `seal` to B. Obtain `sealDigest` independently from A's authenticated owner response or a separate trusted owner record of it. On B send `{op:"cutover.activate",scope,expected,seal,expectedSealDigest}` with B's restored scope and current stamp. The digest is an owner-attested trust input. An untrusted bundle containing both a seal and its self-described hash cannot establish the donor's retirement. B checks the reservation, source installation and branch, exact checkpoint, source generation recorded in the seal, manifest, receiver provenance, and current paused state.
6. Verify `cutover.status` on both hosts. A reports `source-retired`, B reports `receiver-authorized`, and both show the same `sealDigest`. An activation receipt records the initial paused phase. Transfer a new allocation from the local B organization's root account with `budget.allocate`, provision fresh scoped grants, and explicitly resume on B. Preserve the separate approval for irreversible external effects.

An interrupted handoff may leave both sides paused. Inspect status and retry the same reservation, manifest and seal. The host fencing record is part of A's durable database. Restoring an older full copy of that database outside the supported recovery procedure requires retaining the retirement record and excluding any concurrent copy of A. No network coordination service participates in these commands.

## Reconcile an external effect with a lost acknowledgement

For work that can produce an external effect, the installation owner stages the exact action and its business UUID with the work order. The native T3 writer retains the actual run, attempt, provider thread, item ID and declared action digest when it observes the corresponding tool. The external system can commit its operation before its response arrives. The retained effect stays `unknown` on A and `reconcile` in a paused restore on B until the receiver has evidence of the outcome.

The independent verifier on B reads the external ledger and signs the following body with its Ed25519 review key. Configure B with the corresponding public PEM through `SOBOL_VERIFIER_PUBLIC_KEY`. The native verifier checks a canonical, UTF-8 JSON document with object keys sorted, no whitespace and no newline. Ordinary UUIDs and digest values below stand for evidence from the actual run.

```json
{
  "schemaVersion": "sobol.external-effect.receipt.v1",
  "receiverAuthority": "<32 hex from B cutover.status>",
  "manifestDigest": "sha256:<exported manifest>",
  "effectOrigin": "<stable source effect origin>",
  "effectDigest": "sha256:<immutable B reconcile entity>",
  "operationId": "<business UUID>",
  "actionDigest": "sha256:<declared and observed native action>",
  "outcome": "applied",
  "physicalCalls": 1,
  "uniqueEffects": 1,
  "ledgerDigest": "sha256:<external receipt bytes>"
}
```

While B still reports `restore-awaiting-cutover`, its owner posts `{op:"control.effectEvidence", scope, expected, observation:{body,signature}}` to the same owner endpoint. `signature` is canonical base64. An independently verified `not_applied` outcome uses `physicalCalls:1` and `uniqueEffects:0`. Each registration checks the receiver, restored manifest, retained entity version, business UUID, exact action digest, one native invocation and signed ledger outcome. Repeating the identical registration recovers its receipt.

Pass the returned `decisionRequestId` and single `evidenceRef` to the normal scoped `decision.record` operation with `decision:"approved"` and a current expected stamp. An applied effect becomes `settled`; a witnessed non-application becomes `cancelled`. The registered receipt and effect origin remain auditable. `cutover.activate` can subsequently issue a fresh paused generation.

### Delivering the witnessed decision through MCP

While B remains fully paused in `restore-awaiting-cutover`, its installation owner may authorize one live, writable local `mcp-client` session to deliver one approved settlement. This requires B’s registered, independently signed `applied` observation for the exact unresolved effect and manifest. Use a fresh UUID, whole restored scope, current expected revisions and generation, the returned decision request ID, exactly one registered evidence reference, the agreed rationale and `deferUntil: null`. The owner sends `{op:"control.approveEffectDecision", targetSessionId, input}` to the local owner endpoint. Here `input` is the complete canonical `decision.record` request. Keep the session credential on B.

The session calls `sobol_decision_record` with that same input. The approval expires after ten minutes. The same live session can retry that exact request and use `sobol_operation_get` with the same scope, live read point and request ID to recover its own receipt until expiry, revocation or cutover. Changing the payload requires a new request and fresh approval. To revoke, the owner sends `{op:"control.revokeEffectDecision", targetSessionId, input}` with the original session and input. Revocation cannot undo a committed decision. The approval confers no general read or decision rights, cannot initiate work or spend funds, and leaves the activation fence in place.
