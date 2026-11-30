#!/usr/bin/env bash
# Offline round trip into an initially empty store, using the pinned image already cached by the worker job.
set -euo pipefail
[[ $# == 1 && ${GITHUB_ACTIONS:-} == true ]] || { echo "usage (isolated Linux Actions): qualify_worker_image.sh RECEIPT" >&2; exit 2; }
receipt=$(realpath -m "$1")
[[ ! -e "$receipt" ]]
tools=$(cd "$(dirname "$0")" && pwd)
# Podman rejects runroot pathnames over 50 bytes on this Linux runner.
scratch=$(mktemp -d /tmp/s5oci-XXXXXXXX)
trap 'podman unshare rm -rf -- "$scratch"' EXIT
python3 -B "$tools/worker_image.py" retain "$scratch/worker.tar" > "$scratch/retained.json"
archive=$(jq -er .archiveSha256 "$scratch/retained.json")
python3 -B "$tools/worker_image.py" restore "$scratch/worker.tar" "$scratch/store" --expect "$archive" > "$scratch/restored.json"
pin=$(jq -er .imageId "$scratch/restored.json")
# The new store cannot use cached default-engine layers. The fixed image ID
# and pull=never prevent acquisition; the fresh container has no network.
engine=(podman --remote=false --root "$scratch/store/images" --runroot "$scratch/store/run" --storage-driver=vfs --events-backend=file)
"${engine[@]}" run --rm --pull=never --network=none --cap-drop=all --security-opt=no-new-privileges \
  --user=1000:1000 --read-only --tmpfs /tmp:rw,mode=1777 --env HOME=/tmp --entrypoint /usr/local/bin/node "$pin" -e '
const fs=require("node:fs"),p=require("node:path"),cp=require("node:child_process");
const pending=["/ms-playwright"];const names=new Set(["chrome","headless_shell","chrome-headless-shell"]);
let chrome;
while(pending.length && !chrome){const dir=pending.pop();for(const e of fs.readdirSync(dir,{withFileTypes:true})){const file=p.join(dir,e.name);if(e.isDirectory())pending.push(file);else if(e.isFile()&&names.has(e.name)){chrome=file;break;}}}
if(!chrome)throw Error("missing retained Chromium");
const out=cp.execFileSync(chrome,["--no-sandbox","--disable-gpu","--headless","--disable-dev-shm-usage","--user-data-dir=/tmp/profile","--dump-dom","data:text/html,<p>sobol-offline-runtime</p>"],{encoding:"utf8",timeout:45000});
if(!out.includes("sobol-offline-runtime"))throw Error("offline DOM missing");
console.log(JSON.stringify({node:process.version,chromiumDom:true}));
' > "$scratch/browser.json"
python3 - "$scratch/restored.json" "$scratch/browser.json" "$receipt" <<'PY'
import json, sys
from pathlib import Path
restore, probe = (json.loads(Path(p).read_bytes()) for p in sys.argv[1:3])
with Path(sys.argv[3]).open("x") as out:
    json.dump({"verdict":"pass","restore":restore,"runtime":probe},out,indent=2,sort_keys=True)
print(json.dumps({"restore":restore,"runtime":probe},sort_keys=True))
PY

if [[ ${SOBOL_EXPORT_OFFLINE:-0} == 1 ]]; then
  mkdir -m 700 "$RUNNER_TEMP/offline-oci"
  mv -- "$scratch/worker.tar" "$RUNNER_TEMP/offline-oci/worker.oci.tar"
  cp -- "$receipt" "$RUNNER_TEMP/offline-oci/oci-delivery.json"
  echo "oci_sha=$archive" >> "$GITHUB_OUTPUT"
fi
