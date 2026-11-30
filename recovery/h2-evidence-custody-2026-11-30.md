# Handoff 2 evidence custody

The evidence below belongs to the private dimkk/sobol5 repository. The product remains on HOLD. The release drafts and evidence refs must stay unpublished. Source SHA, Actions run and raw ZIP are separate identifiers. Read the linked inventory for every ZIP member and digest.

| Product source | Linux run | Unpublished evidence draft | Exact archive assets and independent verification |
| --- | --- | --- | --- |
| `468eb516b0998e78e31df5c73ca5c4ef35243b71` and the worker at `bbafb822fcbd2756d78c68d291cc17a37b8d921e` | multi-run | 463564106 | 468 runtime 813274747, 468 OCI 813270512, bbafb OCI 813280358, original receipts 813294244, inventory 813294382. [Readback](https://github.com/dimkk/sobol5/actions/runs/46451784813/job/141963975700) |
| `720410be3c638d06517f433a09cd05690a66af2e` | 46443543717 | 463581900 | Runtime 813323050, OCI 813326465, 16 receipt ZIPs 813330512, inventory 813330648. [Readback](https://github.com/dimkk/sobol5/actions/runs/46452946319/job/141968095955) |
| `374af2f992834b6cdedff03de46c6c1b6ccb611b` | 46449834399 | 463578900 | Runtime 813315746, OCI 813312572, native packet 813318514, signed siblings 813338456. All 17 small ZIPs 813397290 (sha256 ca2e8136a5adde5de2ea49d08c42c8886e10abd31e2a6f2830b2aaf9bfa6ca9e), inventory 813397360. [Readback](https://github.com/dimkk/sobol5/actions/runs/46455812766/job/141978373995) |
| `f5182f848ec1694cd3aece2c4f65eff8bce45a61` | 46452998799 | 463622983 | Actual producer frozen dossier ZIP 813443630 (sha256 e4ac0f58aeff9b43eb6974e722bc52377aca8902b8c0b07d9d212d8ef17c82a5). Subject 751f01eae00724d106813e8ec927f6a865ba823e920841988ec8dbe89d1ee836, manifest f4e909f0d8fe9d1934848643b3734e66550b5f5892ef180fb0c1643b516a0e53. Workspace receipt pack 813443999 and inventory 813444067. [Readback](https://github.com/dimkk/sobol5/actions/runs/46457103331/job/141987129255). Additional runtime/OCI/receipts in [capture](https://github.com/dimkk/sobol5/actions/runs/46460147486), check actual readback log lines. |
| `10a3b9b3f0e401ea8000680b245389da206618ef` | 46454831809 | [capture](https://github.com/dimkk/sobol5/actions/runs/46459486482) | Original runtime ZIP 15397442241, OCI ZIP 15395783032. Upstream artifact identifiers until the draft readback completes. Generation 9eb3ce1cdbed4725cbde268484427e62b0e320f823360169cb0d08aa4eda95b5. |

## Reconstructing either initial historical dossier

Use recovery/h2-initial-dossier/archive.py at `8d71affa357b281e799cf801037bb4a9c86a918e`, including its sibling recovery/h2-actions-evidence modules. An isolated preparation job with repository draft read access must download the private assets. The GitHub Actions token needs `contents: write` to read a private draft. Isolate preparation from executing candidate artifacts and from signing. A fresh reviewer uses the frozen bytes delivered by the preparation job with read-only permissions.

| SOBOL_ARCHIVE_REVISION | Immutable recipe asset | Recipe SHA256 | Subject SHA256 | Manifest SHA256 |
| --- | --- | --- | --- | --- |
| 468eb516 | 813355191 | 6b7447065131c0ca73050983282700a446e73d9e2f7d62bfc6cadd1f81c26659 | 3e9b9a10060d7217f6efca9954e6ae71baeedab108eac824c8493ce2877d3d53 | eee8aa8189af9bcc37fd38fca04d6feb2328651bb68c90d7252d391ee0e76488 |
| 374af2f9 | 813340407 | 8e5b918086c5b585f003f1c66d5f7ab38d2275d9edbf14789bcf504003fb243b | d5be0002ed29d72507c44322ad3cb929d62751528d6e540f8b6e399cf0d6287c | 04ae942c57f1356b82483c1d2cf1559f0aaf38d6eda6a46efeaf500e3adce6ca |

```sh
SOBOL_ARCHIVE_REVISION=468eb516 python3 -B recovery/h2-initial-dossier/archive.py recover /fresh/path \
  --recipe-id 813355191 --recipe-sha 6b7447065131c0ca73050983282700a446e73d9e2f7d62bfc6cadd1f81c26659
```

Both dossiers were reproduced and compared file-by-file, including permissions. Each initial assessment recorded 146 missing criteria. [Four small original anchors for read-only review](https://github.com/dimkk/sobol5/tree/d19bf2a2800fe2ccb88cef8c542b030470ca1fdd/recovery/h2-retained-subjects). [Independent reconstruction](https://github.com/dimkk/sobol5/actions/runs/46454333765/job/141973047409).

## Installed lifecycle review

[PR 58](https://github.com/dimkk/sobol5/pull/58) owns the Handoff 2 installed migration and lifecycle reviewer. Its first independent run bound source 374af2f9 to the frozen subject above, with LIFE-02 pass and LIFE-03/04 not_run. [Ten original signed package files](https://github.com/dimkk/sobol5/tree/3b40806d22dec7348a742653079ffb7a5cfabf6f/recovery/h2-candidate-observations/374af2f9/lifecycle/first-signed). Review SHA256 4475ee59da72766fe51ba86bda1bcd39c4a98794da44b6c570a09d96538d86cb and trust SHA256 415bd7e57bd22c7845b0c3685c02ef866bf3f1fe65ff5f13a2c951c087a1ba67. [Subsequent full installed rehearsal](https://github.com/dimkk/sobol5/actions/runs/46461167444).

[Raw separately scoped Office, cutover and transfer diagnostic outputs](https://github.com/dimkk/sobol5/tree/9efb15a9a66293d6c03fb506637c4f1585151dee/recovery). Their generation, observed stopping point and scope apply to each individual record.
