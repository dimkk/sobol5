# PR 120 candidate originals

- Pull request: https://github.com/dimkk/sobol5/pull/120
- Exact source/product head: `7a40b43d686ba5b4879aba772f4f4624f55d2975`
- Linux candidate: https://github.com/dimkk/sobol5/actions/runs/46547999879 — success
- Candidate product tree: `e3c848b795fe1d6c88868832eb14c910e8dcf67d`
- Dependency lock SHA-256: `4fba318d44b84cc6af5c6e70b65560ac0d72486fe033fe2efc835566d641a876`

The exact Actions ZIP originals below were downloaded through the artifact endpoint, checked against the run artifact name, size, head and GitHub-provided SHA-256, stored as Git blobs, and read back after commit.

| Artifact | ID | Bytes | ZIP SHA-256 |
|---|---:|---:|---|
| native-child-checkpoint | 15441065219 | 5419 | 153d39312e20d3f062f8f6abe22e05bca8d45eeaebc1a973ef3a99ef6a79dec0 |
| independent-product-verdicts | 15440731802 | 2062 | 3726a2d1a58790f27c5c7a636154a09166d1b7b48b1dfae50a721f8248ebed5a |
| offline-worker-image | 15440366037 | 442 | dd7fb85d96849c78f8b63c395b74c2b22e1233ee0ee75f488d2d4bf654364c57 |
| candidate-receipts | 15440192284 | 532790 | b2fd8f290e3e30ad59ca9139586f5fcaf72a4f62543993e0a602fd95edce1b4e |
| native-audit-products | 15440078357 | 7178 | 7a1fe3b962d8c535b418cf79bf478f5838c137db7fd3e7392ef59b9d3a373408 |
| frozen-tally-trial | 15440067269 | 7569 | 12aad0bbc742e7131ea877a2e2e6a508d6154066d625bb3e3adcc66a0fc8993b |
| independently-graded-siblings | 15439828763 | 2149 | b52dcdd42732c81b43d45c488dca2540c7469f6925c10999abb7bcdcc78fcd60 |
| physical-delegated-siblings | 15439788436 | 7534 | be51ae88261d5a5e84639d638a536e54650a703c61e4f233776d58cacccd2f17 |
| independently-recovered-native-workspace | 15439688981 | 1032 | a23a43f08f5d7c29c3f23834c91e1487afe710e8e51eca06c2ca1e504ec19c8b |
| independently-read-native-audit | 15439499063 | 1106 | 5a29782c9e7c4879901822426270a59bf7a7e879d11c22137c4f0af012d0a8ab |
| business-source-mutations | 15439338815 | 7307 | d88652aa339973f0d60c8d7da6650804f20664da172c8d0d3def2331c982f370 |

This PR run had `SOBOL_EXPORT_OFFLINE=0`; it proves source/native qualification, not installed-product acceptance.
