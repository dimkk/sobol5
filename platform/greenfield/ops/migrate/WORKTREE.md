# Restore a closed Git worktree privately

Use `worktree_capture.py` on Linux with an explicitly approved, stationary ordinary checkout and a separate operator-owned private store. Keep the store and its snapshot ID within the private migration boundary. It can contain full file contents, original HEAD author metadata, internal paths, and unpublished staged changes. Use the aggregate exercised scope in public migration records.

The operator selects nonignored untracked files individually. A selection file containing `[]` excludes every untracked file.

```sh
python3 -B worktree_capture.py capture /offline/checkout /private/case \
  --untracked-json /private/selected.json > /private/snapshot.json
snapshot=$(jq -er .snapshot /private/snapshot.json)
python3 -B worktree_capture.py restore /private/case "$snapshot" /private/restored
```

The destination must be new and outside any existing Git worktree and the object store. The command records the original HEAD commit and tip tree, the symbolic or detached HEAD, the stage-zero index, exact working bytes for index paths, and explicitly selected untracked bytes. Git executable bits and staged or unstaged deletions survive. Restored regular files are owner-readable and owner-writable, with execute permission for Git mode 100755. The restored commit is a shallow boundary when it has parents. Full history, other branches, filesystem ACLs, timestamps, and excluded untracked contents need separate inventory.

The committed snapshot reference and its reachable Git objects suffice for a private transfer. A qualification round-trip streams that reference through native Git pack-objects and index-pack into an empty private bare store, removes the original store, and restores a staged deletion with replacement untracked bytes. Full source history and unrelated objects stay on the original installation.

The capture uses two read-only observations against isolated shadow Git metadata. Each working file is opened relative to pinned directory descriptors, checked before and after reading, and compared across observations. A private Git reference is published only after both observations agree. Failed captures can leave unreferenced immutable objects in the private store. Identical retries reuse the same snapshot reference. Restore verifies the original HEAD, stage tree and actual Git porcelain status in a temporary directory before it publishes a private new checkout without replacing any existing path. Git ignores global configuration, hooks and network transports while observing the source.

Unmerged or extended index stages, active Git transactions, SHA-256 source repositories, custom checkout filters, LFS pointers, submodules, symlinks, hard-linked working files, linked worktrees, and out-of-scope paths require independent handling. A scoped error produces no completed snapshot and grants no cutover clearance. The default 256 MiB limit covers unique HEAD/index blobs and captured working/untracked bytes per observation. Unselected, ignored and external content stays outside this scoped capture.

The regression suite creates native Git repositories, compares HEAD, index, status, file bytes and executable modes after restore, verifies source content/metadata preservation, and injects a concurrent change, a native three-stage conflict, gitlink, intent-to-add and index lock. Run from the repository root.

```sh
python3 -B -m unittest discover -s platform/greenfield/ops/migrate/tests -p test_worktree_capture.py -v
```
