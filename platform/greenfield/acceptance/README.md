# Frozen candidate and independent verifier

A2 uses a finite snapshot operation at finish time. The T3 writer must revoke new producer admissions for the bound generation. The bound-worker command verifies the recorded A1 container, stops it, checks that its private workspace volume has no active container writer, reads it twice and confirms the same stop before publishing complete bytes. It retains the original container and volumes. The A1 worker package and rootless Podman are required for this path.

The snapshot contains directories, raw file contents and executable bits, including untracked and ignored files. Top-level Git administrative metadata is omitted. Links, special files, unstable inputs and oversized trees are rejected. The engineering fixture supports up to 8 MiB of contents, 2,048 records and 32 directory levels. Publication is a no-clobber atomic hard link into a control-owned store. Digest-addressed artifacts are portable to Git as release evidence. The store is private to the control plane.

A verifier reads exact bytes and a trusted criteria manifest. The included criterion parses an original single-box Sokoban level and searches for a legal solution within a fixed move limit. It executes no submitted code. A producer-written verdict has no authority. The verifier signs its observations with an external Ed25519 private key. The consuming authority checks against its own public key, expected work order, generation, input, plan, criteria and artifact digests. It must select this tuple from current T3 state. The qualification generates a temporary key solely for this fixture.

```sh
python3 -m unittest discover -s platform/greenfield/acceptance -v
python3 platform/greenfield/acceptance/qualify.py produce /tmp/a2-candidates
python3 platform/greenfield/acceptance/qualify.py evaluate /tmp/a2-candidates /tmp/a2-verdicts
```

CI transfers only the frozen candidates and their IDs between producer and verifier jobs. The verifier runs on a fresh machine with a read-only input directory. Generation 1 contains an unreachable goal. Generation 2 receives a prepared corrected fixture. This measures snapshot and verification behavior. Delivery of the negative receipt to the native session and a model's independent repair remain separate integration tests.

```text
freeze.py bound-worker CONTAINER_ID WORK_ORDER GENERATION TRUSTED_STORE
freeze.py closed-directory OFFLINE_FIXTURE TRUSTED_STORE
verify.py issue TRUSTED_STORE CURRENT_TUPLE.json CRITERIA.json PRIVATE_KEY RECEIPT.json
verify.py check TRUSTED_STORE CURRENT_TUPLE.json CRITERIA.json PUBLIC_KEY RECEIPT.json
```

Use the directory command for a closed offline fixture. Re-scanning a live directory does not fence its writer. The protected verifier key and trusted rubric belong outside the submitted workspace. The digest covers every captured file, so an edit requires a new snapshot and receipt.
