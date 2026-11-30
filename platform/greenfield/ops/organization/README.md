# Portable organizational checkpoint

A native T3 checkpoint identifies the historical revision, selected organization scope, entity origins, links and immutable asset versions. A fork inside one T3 database shares its source checkpoint and Git objects. Transport to another machine materializes the selected projection and the closure of its Git roots once. The destination starts a branch with new instance IDs.

## Save and restore

Use the bare Git store configured on each T3 instance through `SOBOL_ORG_GIT_DIR`. On the source machine, obtain a supported checkpoint ID from the owner-authenticated native `checkpoint` operation. File descriptor 3 in these examples contains the local T3 owner session token. The token can differ on the two machines.

```sh
python3 platform/greenfield/ops/organization/portable.py save \
  "$CHECKPOINT" "$ASSETS" checkpoint.bundle \
  --server http://127.0.0.1:3773 --token-fd 3
```

Keep the returned `bundleSha256` in a trusted receipt. Transport the bundle as private organizational data. The destination needs the pinned Sobol T3 installation and a Git repository with the same object format, typically a new bare repository. Supply the SHA-256 from the trusted source receipt. A hash calculated from an untrusted incoming bundle cannot establish its provenance.

```sh
python3 platform/greenfield/ops/organization/portable.py restore \
  checkpoint.bundle "$BUNDLE_SHA256" "$ASSETS" alternate-strategy restore-request-17 \
  --server http://127.0.0.1:3773 --token-fd 3
```

Restore verifies the outer bundle, native projection digest and all referenced Git objects before sending the native command. It pins the objects at `refs/sobol/checkpoints/<checkpoint-digest>/<oid>` on both machines. T3 validates the destination pins, applies its origin/remapping and capability rules, and commits through its single writer. Repeat an interrupted operation with the same branch and request ID. Verified immutable objects and complete pins may remain after a process crash. The T3 branch becomes visible at its native transaction commit.

For offline qualification, `--t3 /path/to/prepared/t3 --database /path/to/fixture.sqlite` invokes the native fixture entry point. It refuses writes to a live T3 database. The file-only stages are `pack SNAPSHOT.json GIT_REPO BUNDLE` and `unpack BUNDLE SHA256 GIT_REPO VERIFIED.json`. They do not start T3, run inference or resume a worker.

## Supported closure

Git SHA-1 and SHA-256 stores are supported separately. Blobs, trees, annotated tags and commits keep their exact bytes. Commits include their reachable history. Use a tree or blob reference for a workspace, skill or instruction when only that version belongs in the transferable scope. Unrelated refs, remotes, config and index files are excluded from the package. Identical objects are stored once. Unpacking an overlapping checkpoint reuses Git's existing objects. Protected checkpoint refs survive ordinary Git garbage collection.

Missing objects, submodule gitlinks, external Git LFS payloads and mismatched object formats block publication. A bundle supports up to 32,768 unique objects, 128 MiB of raw object data and a 32 MiB native snapshot. The transport does not hydrate external providers or restore hidden inference state. Native capabilities, branch policy and reconciliation of uncertain effects are recorded by T3. Content-addressed artifacts referenced by the source remain subject to its confidentiality and retention policy.

Branch comparison and selective transfer operate on the native projection. Use `compare` to pin both revisions. Use `transfer` with the source branch and revision, the accepted result key, the expected target revision and a stable request ID. T3 admits the selected result under its current acceptance and conflict rules. Whole-branch promotion, live execution authority and budget are outside this operation.
