# Source and installed-byte reconstruction

An operator independently materialized a 15-object Handoff 2 dossier for product source 5737e9ddd0a807805f3f10b715b422e6693dfc0d. The historical production assessor verified every input and returned HOLD with 146 missing receipt-backed criteria. The original Actions freeze was still queued when this record was produced. Check the later producer freeze before using these coordinates for a hosted retrospective review.

The source tree of the product is 5992522bda58f781cdeb882f32c30efae1729059. All originals came from the same Linux producer run 46466780985. The input runtime ZIP is 15404363269, worker is 15403656525, checkpoint is 15403554210, sibling-trial public key is in 15405142096 and the independent worker delivery receipt is in 15403232371. The exact hashes of both large runtime inputs, actual worker archive, producer key, native source checkpoint manifest and resulting release input files appear in independent-result.json. The OCI ZIP was hashed in full alongside both uncompressed members. The native runtime tar was hashed in full and the installed closure and canonical executable inputs were read from the verified install.

Use the original freeze program from the exact product source. Place the extracted runtime ZIP members in incoming/runtime, worker in incoming/worker, native checkpoint in incoming/checkpoint and sibling-trial output in incoming/siblings. The script uses sibling modules from the release and recovery packages. Use the same environment as the original workflow when running the real freeze.

```sh
export PYTHONPATH="$PWD/platform/greenfield/ops/release:$PWD/platform/greenfield/ops/recovery"
python3 -B platform/greenfield/ops/release/freeze_handoff2.py "$PWD" /path/to/incoming /path/to/new-output \
    --source 5737e9ddd0a807805f3f10b715b422e6693dfc0d \
    --runtime "$(jq -r .runtimeTar /path/to/independent-result.json)" \
    --generation "$(jq -r .generation /path/to/independent-result.json)" \
    --extractor "$(sha256sum /path/to/incoming/runtime/extract_kit.py | cut -d' ' -f1)" \
    --worker "$(jq -r '.ociArchiveProof.members["worker.oci.tar"]' /path/to/independent-result.json)" \
    --checkpoint "$(jq -r .sourceManifestSha256 /path/to/independent-result.json)" \
    --producer "$(jq -r .reviewerPublicKeySha256 /path/to/independent-result.json)"
cmp /path/to/new-output/dossier/subject.json /path/to/subject.json
cmp /path/to/new-output/dossier/manifest.json /path/to/manifest.json
cmp /path/to/new-output/initial-assessment.json /path/to/independent-initial-assessment.json
```
