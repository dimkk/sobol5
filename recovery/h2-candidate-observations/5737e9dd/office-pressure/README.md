# Historical #84 installed Office pressure — exact Actions original

- Workflow run: https://github.com/dimkk/sobol5/actions/runs/46484536726
- Job: https://github.com/dimkk/sobol5/actions/runs/46484536726/job/142080442037
- Artifact ID/name: `15419253628` / `historical-84-installed-pressure`
- Actions ZIP bytes: `7247`
- Actions ZIP SHA-256: `d0425cd25603cef4e79235d6b3967aa1d4d445f922e6fc56cb5a0f44bd6e196c`
- Installed runtime SHA-256: `b4be6186d03d2409c85b90a3d12bfd154ebcc37b6d69342121825a0fc512086e`
- Generation: `f0b470b21d915982f192b479fc9cec9f6d33eb85fcc91bb7b2b5ccbc91ac4a02`
- Subject provenance: historical PR #84 installed runtime

The ZIP was downloaded through the authenticated Actions endpoint, verified byte-for-byte against the artifact digest, committed here, then read back from Git.

Observed facts from the original receipt:

- 1,000,000 durable receipts reached; final commit sequence 1,000,008.
- History measurements at 10k / 100k / 1M were produced.
- 1M history read p50 337.21 ms, p95 695.67 ms; compare p50 131.04 ms.
- Steady: 1,500 scheduled / 1,500 successful, 49.62/s, p50 ack 197.04 ms.
- Burst: 5,000 scheduled / 1,842 successful / 3,158 skipped, 179.30/s, p50 ack 332.19 ms.
- No model/provider traffic was made.
- Qualification is **HOLD**: writer-overhead and fan-out checks failed; median writer overhead was 1792.118%.

This is evidence retention only. It is not owner acceptance or a release PASS.
