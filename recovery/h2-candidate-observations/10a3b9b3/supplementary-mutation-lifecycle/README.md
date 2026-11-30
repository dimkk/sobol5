# Independent supplementary assessment of the installed 10a3 subject

The November 30 supplementary result records 14 signed passes, 132 missing criteria and a HOLD decision. Eleven receipts cover MUT-01 through MUT-11. Three cover LIFE-02 through LIFE-04. Two independent reviewer keys have disjoint mandates. The original published assessment retained its 11 passes and 135 missing criteria. All three end-to-end scenarios remain missing. A separate application of the later seven-dimension invariant checker to these same 14 signed indexes found zero of 77 supported dimensions.

## Source files

Use the private evidence release with ID 463646414 for the original frozen ZIP. Its asset 813611090 holds the exact Actions ZIP originally issued as 15398736693. The two original small reviewer packages are beside this recipe. Each input ZIP has an independently recorded SHA-256 in result.json. The official mutation review came from producer run 46454831809, signing job 142017133095. The separate lifecycle review came from run 46467026285, signing job 142034371849. Both name the same immutable subject and exact product source.

## Reassemble

Use a clean checkout of the original source commit 10a3b9b3f0e401ea8000680b245389da206618ef from this repository, Python 3.12 and OpenSSL with Ed25519 support. With authorized credentials for this private repository, download the original frozen ZIP into the input directory under its numeric Actions ID.

```sh
mkdir originals
gh api -H 'Accept: application/octet-stream' repos/dimkk/sobol5/releases/assets/813611090 > originals/15398736693.zip
cp 15403431190.zip 15406580735.zip originals/
python3 -B reassemble.py /path/to/10a3-checkout originals separate-dossier > reconstructed.json
cmp reconstructed.json result.json
cmp separate-dossier/dossier/manifest.json supplementary-manifest.json
cmp separate-dossier/supplementary-trust.json supplementary-trust.json
cmp separate-dossier/supplementary-assessment.json supplementary-assessment.json
```

The receiver verifies all three original ZIP digests, the frozen manifest and subject, the review and trust digests and the exact set of authorized criteria. It invokes the historical production assembler and assessor from the source checkout. Only the public verification keys of those two reviewers enter the supplementary trust file. The production assessor checks the collected Ed25519 signatures, pinned subjects, observed product inputs and referenced evidence. It performs no activation.
