# Handoff 2 evidence custody

The evidence below belongs to the private dimkk/sobol5 repository. The product remains on HOLD. The release drafts and evidence refs must stay unpublished. Source SHA, Actions run and raw ZIP are separate identifiers. Read the linked inventory for every ZIP member and digest.

| Product source | Linux run | Unpublished evidence draft | Exact archive assets and independent verification |
| --- | --- | --- | --- |
| `468eb516b0998e78e31df5c73ca5c4ef35243b71` and the worker at `bbafb822fcbd2756d78c68d291cc17a37b8d921e` | multi-run | 463564106 | 468 runtime 813274747, 468 OCI 813270512, bbafb OCI 813280358, original receipts 813294244, inventory 813294382. [Readback](https://github.com/dimkk/sobol5/actions/runs/46451784813/job/141963975700) |
| `720410be3c638d06517f433a09cd05690a66af2e` | 46443543717 | 463581900 | Runtime 813323050, OCI 813326465, 16 receipt ZIPs 813330512, inventory 813330648. [Readback](https://github.com/dimkk/sobol5/actions/runs/46452946319/job/141968095955) |
| `374af2f992834b6cdedff03de46c6c1b6ccb611b` | 46449834399 | 463578900 | Runtime 813315746, OCI 813312572, native packet 813318514, signed siblings 813338456. All 17 small ZIPs 813397290 (sha256 ca2e8136a5adde5de2ea49d08c42c8886e10abd31e2a6f2830b2aaf9bfa6ca9e), inventory 813397360. [Readback](https://github.com/dimkk/sobol5/actions/runs/46455812766/job/141978373995) |
| `f5182f848ec1694cd3aece2c4f65eff8bce45a61` | 46452998799 | 463622983 | Actual producer frozen dossier ZIP 813443630 (sha256 e4ac0f58aeff9b43eb6974e722bc52377aca8902b8c0b07d9d212d8ef17c82a5). Subject 751f01eae00724d106813e8ec927f6a865ba823e920841988ec8dbe89d1ee836, manifest f4e909f0d8fe9d1934848643b3734e66550b5f5892ef180fb0c1643b516a0e53. Workspace receipt pack 813443999 and inventory 813444067. [Readback](https://github.com/dimkk/sobol5/actions/runs/46457103331/job/141987129255). Additional runtime/OCI/receipts in [capture](https://github.com/dimkk/sobol5/actions/runs/46462472807), check actual readback log lines. |
| `10a3b9b3f0e401ea8000680b245389da206618ef` | 46454831809 | 463646414 | Runtime 813515241, OCI 813517280, original native receipts 813519333, inventory 813519380. [Readback](https://github.com/dimkk/sobol5/actions/runs/46459275120/job/141990723439). [Actual frozen dossier capture](https://github.com/dimkk/sobol5/actions/runs/46461602376). Generation 9eb3ce1cdbed4725cbde268484427e62b0e320f823360169cb0d08aa4eda95b5. |
| `117e6d83955253eb4320af08394128f224e1d919` | [46461630712](https://github.com/dimkk/sobol5/actions/runs/46461630712) | awaiting producer | Source ref `recovery/h2-source-117e6d83` pins this candidate. Product Git tree `77c6f603e4f952729a248790541e7c3e2da8b1ab`. |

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

## f518 original and retrospective assessments

The producer's [original signed assessment](https://github.com/dimkk/sobol5/tree/7a12544cbbad73de4314c3b591a4d0bddf8068e5/recovery/h2-candidate-observations/f5182f84/assessed) recorded HOLD, 145 missing and one verified LIFE-01 receipt with outcome not_run. Assessed manifest 630d6d783a014f3a07dbf102d447c7678aad592bd06d9355a3518044d5bb07b9. Original ZIP 15399326237, SHA256 32ba24a79872ec4ec096f9c081e51e8ab728626e2dc1490ee31096cc94bdffc9.

The [later six-file CON-01 reviewer package](https://github.com/dimkk/sobol5/tree/45130fcd492ea4ea4e1921e480e7c986c30b3f75/recovery/h2-candidate-observations/f5182f84/retrospective/CON-01) attests pass on the same frozen subject. Review 2318389aedce680a3f81e2de656d2a3c7410d5cd6e6646e6dbce8778363f488d, trust 7f3a497fb9b2d5da76886670ef2729d8b11dbc019b0b164c111256d88c43733f. All six retained blobs were re-read in full, including the 394656-byte original observation. The signature was separately verified with OpenSSL on the retained public key and canonical receipt body.

## Additional original-byte readbacks on 30 November

| Frozen source | Raw durable objects in the private evidence draft | Verification |
| --- | --- | --- |
| f5182f84 | Draft 463622983, original runtime 813597450, OCI 813599517, freeze 813443630, assessed package 813601490, additional original ZIPs grouped in 813602061, inventory 813602191 | 21 Actions ZIPs were read back. The last inventory SHA256 is b22492543791a0a90c323d68ddaa3e004198758f1726a310205ba85eb5d4eafa. [Archive job](https://github.com/dimkk/sobol5/actions/runs/46462472807/job/142005411212) |
| 10a3b9b3 | Draft 463646414, runtime 813515241, OCI 813517280, complete producer freeze 813611090, receipts 813614344, inventory 813614438 | Freeze ZIP SHA256 beaaa4ead48cee34f6b48f966e6dc4caf961334c9b91e48741d498ecf997bebc. Source subject 40fdb9d4dcdaf1305f21febebad3fec9226ee6e3b301e9088d59ad9c0d531156. [Archive job](https://github.com/dimkk/sobol5/actions/runs/46461602376/job/142007372394) |

A separate fresh review of the original 374af2f9 delivered bytes signed PASS for LIFE-02, LIFE-03 and LIFE-04. Run 46457815412 used separate receiving, observation and signing jobs. All three Ed25519 signatures verified with OpenSSL. Original ZIP 15401189034 has SHA256 a99391e8b4a2ed74c2a7c9b4983dc44b98232246c6f0625415fd24be3e978e90. Review SHA256 c4eb2f5778e6111ddadcbb5a0d512340a5b6b6f7e5ced972cd25430531895cd2, trust SHA256 7df60da8dc65e50ee586f0c59e8e319f7c69d7fbd3d46b6f6c6c8d8066a254f7. The original ZIP and all ten original members were read back in full. [Retained bytes](https://github.com/dimkk/sobol5/tree/14da0ac683e61641241e5f005bd944ddf3a71f7a/recovery/h2-candidate-observations/374af2f9/lifecycle/first-all-pass) · [Independent signer](https://github.com/dimkk/sobol5/actions/runs/46457815412/job/142004151362).

The three-world start metrics, nine rejected surface substitutions and two physical Office form controls were separately retained for 10a3. The partial observations stop at their recorded boundary. [Bounded observations](https://github.com/dimkk/sobol5/tree/14da0ac683e61641241e5f005bd944ddf3a71f7a/recovery/h2-candidate-observations/10a3b9b3/surface-controls).

Raw candidate archive requests remain discoverable under recovery/h2-retention-57fb8656, recovery/h2-retention-117e6d83, recovery/h2-retention-5737e9dd and recovery/h2-retention-62db23da. A queued job has no verified custody outcome. Re-run the source-specific capture once producer jobs finish to pick up late published ZIPs. A stable source snapshot for the sixth product composition is recovery/h2-source-62db23da. Linux candidate 46461630712 at 117e6d83 failed to build its native ELF; retain that run’s OCI and available diagnostics. [Native producer log](https://github.com/dimkk/sobol5/actions/runs/46461630712/job/141999141805).

## Recent candidate and compiled ELF custody

| Source | Private draft | Original runtime / ELF asset | Original OCI asset | Receipt pack | Re-read inventory |
| --- | ---: | ---: | ---: | ---: | ---: |
| 57fb8656 | 463704494 | 813695550 | 813691660 | 813696990 | 813697045 |
| 117e6d83 | 463699074 | Build failed | 813673974 | 813675546 | 813675643 |
| 2ece652f, standalone compiled OpenCode | 463707008 | 813697439 | — | 813697955 | 813698022 |

The native tar shipped from 57fb8656 has SHA256 200025f5bad7d81fcf7544dd95377a51735626407f5d2ce0dc58b604f02e5f96, generation 03d2175ff4066920b6feeca13513881c610b07d7e0cfcdf854f9df41492dae64, extractor 691b4628b72b9466adcf70cfad1020f2faff89685bbe0cd88a02c310007f4bc7. Its worker OCI tar SHA256 is 2f1e4bd73f54ba66092155f7766d2ff9be2a4af8d532c14c27ca55ee69d223f0. [Verified asset readback](https://github.com/dimkk/sobol5/actions/runs/46467455149/job/142019912753).

The same 57fb8656 producer later froze subject e59ff0e5ee970802f1e4d10d93c40ca31f488be3d54efbc708cbee713a2ec78f, manifest b3a6c7b4276e729ea4bc479d9f8db1b25891332efcc585c37d2e0fd476cd4d84. Complete original ZIP 15403802927, SHA256 54f9cabe42cc923314a7b72f3d87592d9e06b83a33a51b5a3b7fa3dabe50e76a. It was requested for the next readback batch. [Freeze](https://github.com/dimkk/sobol5/actions/runs/46460347486/job/142023369600).

The OpenCode binary in 2ece652f has SHA256 e9768a86d8d9da32a310946dd067f7c2a57da708c9cdd87e891d89c63e9fdc51, from the actual 249268400-byte executable. ELF ZIP 15402131390 and transport evidence ZIP 15402056496 were retained unchanged. [Verified archive job](https://github.com/dimkk/sobol5/actions/runs/46469328249/job/142026595483). The later strengthened 374af2f9 lifecycle rehearsal signed three pass outcomes independently. [Original signed ZIP and public verification metadata](https://github.com/dimkk/sobol5/tree/4466a4ac2e976fab1f8aa451f5bfeea6eccf1698/recovery/h2-candidate-observations/374af2f9/lifecycle/repeated/15402344810).


## Installed assessments and reproducible evidence after the 10a3 freeze

The producer's original assessed ZIP 15406101834 carried subject 40fdb9d4dcdaf1305f21febebad3fec9226ee6e3b301e9088d59ad9c0d531156. A second operator ran the shipped assessor over the received package. The result matched the original 11 signed mutation passes, 135 missing criteria, zero blocked and HOLD. The separate receipt campaign on the same product added LIFE-02, LIFE-03 and LIFE-04. Its three Ed25519 signatures were independently verified. A separately assembled dossier then verified all 14 passes, with 132 missing criteria, including all three end-to-end scenarios. The supplementary manifest is 870076213491672b42d35213bc4249d46387e2dd0920f040a29af9811cf3194c. Seven-dimensional invariant coverage remains zero of 77. [Original assessment and repeat](https://github.com/dimkk/sobol5/tree/a67b92ed27c4be9748adaa5388c0732b873189a9/recovery/h2-candidate-observations/10a3b9b3/as-issued-assessment) · [Two original reviewer ZIPs, frozen archive coordinate, executable recipe, supplementary assessment and trust](https://github.com/dimkk/sobol5/tree/068ad90930623e7ac925368fc2fd335beba1a179/recovery/h2-candidate-observations/10a3b9b3/supplementary-mutation-lifecycle).

A fourth retrospective independent lifecycle review on the 374af subject also verified all three signatures. The exact source, review, trust, runtime and ZIP hash accompany the original bytes. [Original review](https://github.com/dimkk/sobol5/tree/54c4a5bfa1ceb42b071045e731f292833102c314/recovery/h2-candidate-observations/374af2f9/lifecycle/repeated/15405565980).

Original ELF and receiver transport ZIPs for source 659677bb were read back from private draft 463722434. Its ELF asset is 813740312, receipt pack 813740765 and inventory 813740842. The SHA-256 of the 249260208-byte executable is 2000c0ea27f7ff85aad25c8ebd994ff2dde6923dc01a96a6ced5417feb786832. The inventory SHA-256 is 9aa46280fa46aa05c98be40b2c9bc07822981119dbf6f9973aea55d12118dfcf.

The f5182f84 custody extension added the late Office pressure original. The verified receipt pack asset is 813794125 and the inventory is 813794224, SHA-256 7856b50ae8d46743d8fcc5c7ceb0bbe604703dc365b44771863f189f5058bde7. [Independent draft readback](https://github.com/dimkk/sobol5/actions/runs/46472671619/job/142038435507).

Two independent hosted rehearsals with the original delivered 7-layer OCI verified a private receiving account, isolated loopback networking, actual worker startup, Chromium DOM, Node v26.13.1, retirement and teardown of a deliberately failed system service. The image configuration digest is 4249270e0127b590470ae9e1e954319fec9171504f955ad97eb36eb31331662a. The second job additionally checked a distinct service home. These exercises cover receiver provisioning. [Original ZIPs and raw public observation JSON](https://github.com/dimkk/sobol5/tree/b4e821127d157818c375bfa8d39182a870ad3e46/recovery/h2-candidate-observations/receiver-rootless-oci).

Private archive branch recovery/h2-retention-5737e9dd requested the #84 runtime and OCI from run 46466780985. Branch recovery/h2-retention-62db23da requested nine originals from #90 run 46468463543, including runtime ZIP 15406291753 and OCI ZIP 15405542927. Check each source-specific retained inventory before treating a newer ZIP as read back. Source snapshots recovery/h2-source-71eccf75 and recovery/h2-source-2116f50a pin subsequent combined qualifications. [Full 2116f50a producer](https://github.com/dimkk/sobol5/actions/runs/46479548707).

Matched Office SQLite observations preserve 300 genuine canonical writes per phase and both repetitions on the earlier and proposed code. The subscriber workload reduces durable reader transactions from 301 per client to 17–24 while observing the same final cursor. All 20 tests in the existing Office program suite completed. Actual installed Office full-pressure and cross-host comparisons have separate scopes. [Measurements, algorithm, and component results](https://github.com/dimkk/sobol5/tree/680e3d91bd5aae4ea0a62b725d67b3ffe6535ad3/recovery/h2-candidate-observations/10a3b9b3/office-stream-comparison) · [Dedicated installed comparison](https://github.com/dimkk/sobol5/actions/runs/46478465845).


## Recovery for 5737e9dd and later diagnostic work

The 5737e9dd private draft is 463760397. Direct native ZIP asset 813865888 has SHA-256 70fc916f5c94e931b96f092c5c3cab15ffe786384a6615333d529c30858cba9e. Worker ZIP asset 813860659 has SHA-256 715da8dd19ee00ec5975946ba2d2c741d17dfe2d4a2ade14745a06cf0ae8999a. Grouped small original ZIPs are in asset 813868689 and the verified inventory is asset 813868764 with SHA-256 aedd95eb6bcff7390aa8e7e597814ab7faee29b3cdeae8f64c9b1c5bb4df231e. The archive job downloaded each released object again. [Verified byte readback](https://github.com/dimkk/sobol5/actions/runs/46473879593/job/142042711822).

An independent reconstruction from the delivered inputs predicted 5737e9dd subject 9a1fa937b88290854588c1c6b43ff8b93dc8c0ceb9aa07b9748ed5b926c5d893 and manifest 5c7f584a490121fbf47c6ec592c60173ce6951c740e4391433782389bd0e3b06. The producer subsequently issued original ZIP 15408608765, size 114125166, SHA-256 2b68fa6096a862443e375727aad06f355e5f848b2f1147127e7a17cd99c0957d. Independent byte comparison matched all 15 dossier objects, subject, manifest and the complete initial HOLD assessment. Initial assessment SHA-256 076e1e31fcbcb36a10f921e8ee982d448bd60a087e3d36ad82ec2c4453c30063 covers 146 missing and zero signed outcomes. The follow-up private freeze capture is on recovery/h2-retention-5737e9dd. [Producer](https://github.com/dimkk/sobol5/actions/runs/46466780985/job/142049710804) · [Independent comparison and restore inputs](https://github.com/dimkk/sobol5/tree/be7a44d21bb9455e650c40d4211bbeb12d149531/recovery/h2-candidate-observations/5737e9dd/independent-subject).

The 57fb8656 freeze ZIP was also read back in full. Draft 463704494 contains the complete source freeze in asset 813844250, raw receipt pack 813845321 and new verified inventory 813845387 with SHA-256 00ce2323091a40c111285a7ac6fa8e991f21b5d9a1d2cb5dc8b67f56b2da457b. [Readback job](https://github.com/dimkk/sobol5/actions/runs/46474423041/job/142044613804).

Full 71eccf75 qualification is the **push** run 46474006244. Pull request run 46474095798 used the same source with the release export disabled. Both reached the fresh-user positive offline A/B/A and then failed in the separate policy-gated rehearsal before its OAuth probe. The push retained the true OCI ZIP 15407033659 and eight original artifacts. Its original candidate-receipts ZIP 15407997631 includes offline-install.json, SHA-256 0a4e85390df356f9a33a14b8bfef935a72ff5d88e50b23b35654a770b0a470fd. Runtime source and limits are preserved under recovery/h2-source-71eccf75 and recovery/h2-retention-71eccf75. [Full native job](https://github.com/dimkk/sobol5/actions/runs/46474006244/job/142043160998) · [Observed first offline rehearsal](https://github.com/dimkk/sobol5/blob/be7a44d21bb9455e650c40d4211bbeb12d149531/recovery/h2-candidate-observations/71eccf75/worker-runtime-host/same-run-first-offline.json).

The 5737e9dd visual and pressure jobs both stopped before measurement because the receiver lacked the frozen organization pricing document. The complete original small visual and pressure ZIPs and a bounded fresh receiver startup comparison are collected in Git. Subsequent pressure replay 46484536726 starts from unchanged 5737e9dd and the original installed artifact, adding only the missing fixture to the receiver. PR 113 also restores a newer unconditional Python dependency for all current browser modes. [Historical refusal and isolated measurement setup](https://github.com/dimkk/sobol5/tree/7789df28d563cf55ffec1c009f54464a13586d6e/recovery/h2-candidate-observations/5737e9dd/office-pressure-receiver) · [Installed replay](https://github.com/dimkk/sobol5/actions/runs/46484536726) · [Staging fix](https://github.com/dimkk/sobol5/pull/113).
