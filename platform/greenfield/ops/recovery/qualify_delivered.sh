#!/usr/bin/env bash
# Fresh receiver: checkout is used only for the independent trusted extractor.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $# == 7 ]]
runtime=$(realpath "$1"); archive=$(realpath "$2"); expected_tar=$3; generation=$4; expected_oci=$5; output=$(realpath -m "$6"); expected_extractor=$7
tools=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d /tmp/s5kit-XXXXXXXX)
store=$(mktemp -d /tmp/s5oc-XXXXXXXX)
user="sobol-recv-${work##*-}"; user=${user,,}; created=0
cleanup() {
  if sudo test -s "$work/home/office-mcp.json"; then
    sudo cat "$work/home/office-mcp.json" > "$(dirname "$output")/installed-office-mcp.json"
  fi
  podman unshare rm -rf -- "$store"
  if (( created )); then sudo userdel "$user"; fi
  sudo rm -rf -- "$work"
}
trap cleanup EXIT
# Move from the runner-owned download directory into a new user's accessible mount.
mv -- "$runtime" "$work/runtime.tar.gz"
bootstrap=$(dirname "$runtime")/extract_kit.py
[[ $(sha256sum "$bootstrap" | cut -d" " -f1) == "$expected_extractor" ]]
cmp -- "$bootstrap" "$tools/offline_bundle.py"
install -m 444 "$bootstrap" "$work/extract.py"
# The receiver owns its driver and oracle. They stay outside the artifact.
verifier="$work/independent"
install -d -m 755 "$verifier" "$verifier/driver"
install -m 444 "$tools/../../qualification/handoff2/"{installed.py,native_mcp.py,office_mcp_scenario.py,installed_office.mjs} "$verifier/"
install -m 444 "$tools/../../qualification/owner-ui/"{package.json,package-lock.json} "$verifier/driver/"
npm ci --prefix "$verifier/driver" --ignore-scripts --no-fund --no-audit
install -m 444 "$tools/../../qualification/handoff2/contracts/mcp-tool-catalog.v1.json" "$verifier/catalog.json"
chromium=$(command -v google-chrome || command -v chromium)
test -x "$chromium"
sudo useradd --no-create-home --home-dir "$work/home" --user-group "$user"; created=1
mkdir -m 700 "$work/home"; chmod 711 "$work"; sudo chown "$user:$user" "$work/home"
chmod 444 "$work/runtime.tar.gz"
sudo unshare --mount --net -- bash -euc '
  mount --make-rprivate /
  ip link set lo up
  mount -t tmpfs -o size=1m tmpfs /home/runner
  cd "$1/home"
  exec setpriv --reuid="$2" --regid="$2" --init-groups env -i HOME="$1/home" PATH=/usr/bin:/bin \
    /bin/bash -euc '\''python3 -I "$1/extract.py" extract "$1/runtime.tar.gz" "$2" "$HOME/kit" > extracted.json
      cd "$HOME/kit"
      python3 -I platform/greenfield/ops/recovery/verify_toolkit.py generation --expect "$3"
      python3 -B platform/greenfield/ops/recovery/runtime_generation.py health generation --expect "$3" --owner-tools "$HOME/kit/platform/greenfield/ops/organization" > "$HOME/health.json"
      python3 -B "$1/independent/installed.py" --kit "$HOME/kit" --archive "$1/runtime.tar.gz" \
        --runtime-sha256 "$2" --generation "$3" --chromium "$4" --playwright-root "$1/independent/driver" \
        --catalog "$1/independent/catalog.json" --output "$HOME/office-mcp.json"
    '\'' _ "$1" "$3" "$4" "$5"
' _ "$work" "$user" "$expected_tar" "$generation" "$chromium"
# A different rootless store is selected explicitly for this physical receiving host.
# The Actions user has configured subordinate UIDs for rootless Podman. Use the
# delivered operator code, copied out of the private health user's verified kit.
for file in ops/recovery/worker_image.py ops/recovery/recovery.py worker/worker.py worker/image.lock.json; do
  mkdir -p "$work/platform/greenfield/$(dirname "$file")"
  sudo cat "$work/home/kit/platform/greenfield/$file" > "$work/platform/greenfield/$file"
done
python3 -B "$work/platform/greenfield/ops/recovery/worker_image.py" restore "$archive" "$store" --expect "$expected_oci" > "$work/oci.json"
pin=$(jq -er .imageId "$work/oci.json")
engine=(podman --remote=false --root "$store/images" --runroot "$store/run" --storage-driver=vfs --events-backend=file)
"${engine[@]}" run --rm --pull=never --network=none --cap-drop=all --security-opt=no-new-privileges \
  --user=1000:1000 --read-only --tmpfs /tmp:rw,mode=1777 --env HOME=/tmp --entrypoint /usr/local/bin/node "$pin" -e '
const fs=require("node:fs"),p=require("node:path"),cp=require("node:child_process");
const stack=["/ms-playwright"]; let chrome;
while(stack.length&&!chrome){const d=stack.pop();for(const e of fs.readdirSync(d,{withFileTypes:true})){const f=p.join(d,e.name);if(e.isDirectory())stack.push(f);else if(e.isFile()&&["chrome","headless_shell","chrome-headless-shell"].includes(e.name)){chrome=f;break;}}}
const dom=cp.execFileSync(chrome,["--no-sandbox","--disable-gpu","--headless","--disable-dev-shm-usage","--user-data-dir=/tmp/kit-prof","--dump-dom","data:text/html,<p>sobol-delivered</p>"],{encoding:"utf8",timeout:45000});
if(!dom.includes("sobol-delivered"))throw Error("restored Chromium DOM unavailable"); console.log(process.version);
' > "$work/browser.txt"
sudo cat "$work/home/extracted.json" > "$work/extracted.json"
sudo cat "$work/home/health.json" > "$work/health.json"
sudo cat "$work/home/office-mcp.json" > "$work/office-mcp.json"
python3 - "$work" "$archive" "$output" <<'PY'
import json,sys
from pathlib import Path
w,archive,output=map(Path,sys.argv[1:])
get=lambda name:json.loads((w/name).read_bytes())
health,extracted,oci=get("health.json"),get("extracted.json"),get("oci.json")
assert health["anchor"]==extracted["generation"] and health["health"]["t3Authenticated"]
assert health["health"]["deliveredOwnerCommands"]["restoreRetryMatched"] is True
assert health["health"]["officeAssetDigests"]["/office"]
assert health["health"]["newNativeFactRetained"] is True and health["health"]["modelAttempts"]==0
with output.open("x") as destination:
    json.dump({"format":"sobol.second-linux-host-install.v1","verdict":"pass","checkoutBuilt":False,
        "runtimeTarBytes":(w/"runtime.tar.gz").stat().st_size,"ociTarBytes":archive.stat().st_size,
        "nativeOfficeMcp":get("office-mcp.json"),"runtime":extracted,"health":health,"worker":oci,"workerNode":(w/"browser.txt").read_text().strip(),
        "independentRootlessChromiumDom":True},destination,sort_keys=True,indent=2)
PY
