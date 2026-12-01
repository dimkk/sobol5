#!/usr/bin/env bash
# Fresh receiver: checkout is used only for the independent trusted extractor.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $# == 7 ]]
runtime=$(realpath "$1"); archive=$(realpath "$2"); expected_tar=$3; generation=$4; expected_oci=$5; output=$(realpath -m "$6"); expected_extractor=$7
role=${SOBOL_H2_HANDOVER_ROLE:-none}
case "$role" in none|donor|recipient) ;; *) exit 2 ;; esac
manifest_sha=${SOBOL_H2_MANIFEST_SHA:-}
signer_sha=${SOBOL_H2_SIGNER_SHA:-}
tools=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d /tmp/s5kit-XXXXXXXX)
user="sobol-recv-${work##*-}"; user=${user,,}; created=0
cleanup() {
  local status_pattern notice
  if [[ -s "$work/health-status" && $(stat -c %s -- "$work/health-status") -le 96 ]]; then
    status_pattern='^(ServeError|PlatformError|SQLiteError|TypeError|Error|Unclassified) (LISTEN_FAILED|ENOTDIR|ENOENT|EACCES|EPERM|EROFS|EADDRINUSE|EADDRNOTAVAIL|ENOSPC|ENOMEM|EPIPE|EMFILE|SQLITE_BUSY|SQLITE_CANTOPEN|SQLITE_TABLE_EXISTS|UNCLASSIFIED|EMPTY_STDERR) (0|-?[1-9][0-9]{0,2})$'
    if IFS= read -r notice < "$work/health-status" && [[ $notice =~ $status_pattern ]]; then
      jq -n --arg type "${BASH_REMATCH[1]}" --arg reason "${BASH_REMATCH[2]}" --argjson status "${BASH_REMATCH[3]}" \
        --arg generation "$generation" --arg runtime "$expected_tar" \
        '{format:"sobol.installed-native-health-failure.v1",program:"opencode",phase:"serve-health",errorType:$type,reason:$reason,
          childStatus:$status,generation:$generation,runtimeSha256:$runtime}' > "$(dirname "$output")/installed-runtime-health-failure.json"
    fi
  fi
  if sudo test -s "$work/home/native-physical.json"; then
    sudo cat "$work/home/native-physical.json" > "$(dirname "$output")/installed-native-physical.json"
  fi
  if sudo test -s "$work/home/office-mcp.json"; then
    sudo cat "$work/home/office-mcp.json" > "$(dirname "$output")/installed-office-mcp.json"
  fi
  if sudo test -s "$work/home/delivery-controls.json"; then
    sudo cat "$work/home/delivery-controls.json" > "$(dirname "$output")/installed-delivery-controls.json"
  fi
  if sudo test -s "$work/home/oci.json"; then
    sudo jq --arg runtime "$expected_tar" --arg generation "$generation" \
      '. + {runtimeSha256:$runtime, generation:$generation}' "$work/home/oci.json" > "$(dirname "$output")/installed-worker-store.json"
  elif sudo test -s "$work/home/oci-image.json"; then
    sudo jq --arg runtime "$expected_tar" --arg generation "$generation" \
      '. + {runtimeSha256:$runtime, generation:$generation, workerBrowserQualification:"incomplete"}' \
      "$work/home/oci-image.json" > "$(dirname "$output")/installed-worker-store.json"
  fi
  if (( created )); then sudo userdel "$user"; fi
  sudo rm -rf -- "$work"
}
trap cleanup EXIT
# Move from the runner-owned download directory into a new user's accessible mount.
mv -- "$runtime" "$work/runtime.tar.gz"
mv -- "$archive" "$work/worker.oci.tar"
archive="$work/worker.oci.tar"
chmod 444 "$archive"
bootstrap=$(dirname "$runtime")/extract_kit.py
[[ $(sha256sum "$bootstrap" | cut -d" " -f1) == "$expected_extractor" ]]
cmp -- "$bootstrap" "$tools/offline_bundle.py"
install -m 444 "$bootstrap" "$work/extract.py"
# The receiver owns its driver and oracle. They stay outside the artifact.
verifier="$work/independent"
install -d -m 755 "$verifier" "$verifier/driver" "$verifier/physical"
install -m 444 "$tools/qualify_receiver_worker.sh" "$verifier/"
install -m 444 "$tools/"{native_admission_smoke.py,native_inference.py,runtime_health.py,component_stage.py,recovery.py} "$verifier/physical/"
bash "$tools/../../qualification/handoff2/stage_receiver.sh" "$verifier"
install -m 444 "$tools/../../qualification/handoff2/fixtures/organization.fixture.v1.json" "$tools/../../worker/fixtures/shared-canvas.mjs" "$verifier/"
install -m 444 "$tools/../../production-repair/contract.py" "$verifier/tally_contract.py"
install -m 444 "$tools/../../qualification/owner-ui/"{package.json,package-lock.json} "$verifier/driver/"
npm ci --prefix "$verifier/driver" --ignore-scripts --no-fund --no-audit
install -m 444 "$tools/../../qualification/handoff2/contracts/mcp-tool-catalog.v1.json" "$verifier/catalog.json"
install -m 444 "$tools/../release/h2-registry.json" "$verifier/h2-registry.json"
chromium=$(command -v google-chrome || command -v chromium)
test -x "$chromium"
sudo useradd --no-create-home --home-dir "$work/home" --user-group "$user"; created=1
# The runner owns this file and its directory. The receiver can write the
# bounded startup record, and cannot replace the file or change its mode.
: > "$work/health-status"
sudo chgrp "$user" "$work/health-status"
chmod 0620 "$work/health-status"
chmod 711 "$work"
sudo install -d -m 700 -o "$user" -g "$user" "$work/home" "$work/run"
for mapping in /etc/subuid /etc/subgid; do
  awk -F: -v user="$user" '$1 == user && $3 >= 65536 { found=1 } END {exit !found}' "$mapping"
done
chmod 444 "$work/runtime.tar.gz"
if [[ "$role" == recipient ]]; then
  [[ "$manifest_sha" =~ ^[0-9a-f]{64}$ && "$signer_sha" =~ ^[0-9a-f]{64}$ ]]
  incoming=$(realpath -e "${SOBOL_H2_INCOMING:?missing receiver handoff}")
  mkdir -m 755 "$work/handoff"
  for name in portable.json manifest.json signer.pem signature.bin; do
    [[ -f "$incoming/$name" && ! -L "$incoming/$name" ]]
    install -m 444 "$incoming/$name" "$work/handoff/$name"
  done
fi
bash "$tools/receiver_namespace.sh" "$work" "$user" "$work" "$expected_tar" "$generation" \
  "$chromium" "$role" "$manifest_sha" "$signer_sha" "$expected_oci" <<'RECEIVER'
[[ $(ls /sys/class/net) == lo ]]
python3 -I "$1/extract.py" extract "$1/runtime.tar.gz" "$2" "$HOME/kit" > extracted.json
cd "$HOME/kit"
cmp "$1/independent/h2-registry.json" platform/greenfield/ops/release/h2-registry.json
python3 -I platform/greenfield/ops/recovery/verify_toolkit.py generation --expect "$3"
bash "$1/independent/qualify_receiver_worker.sh" "$1/worker.oci.tar" "$8" \
  "$HOME/kit/generation/worker/worker.py" "$HOME/kit/platform/greenfield/ops/recovery/worker_image.py" "$HOME"
if [[ "$5" == donor ]]; then
  python3 -I "$1/independent/installed_delivery_controls.py" "$1/extract.py" "$1/runtime.tar.gz" "$2" \
    "$HOME/kit" "$3" > "$HOME/delivery-controls.json"
fi
if [[ "$5" != recipient ]]; then
  python3 -B "$1/independent/physical/native_admission_smoke.py" --installed-generation generation \
    --generation-sha256 "$3" --runtime-sha256 "$2" --output "$HOME/native-physical.json"
fi
SOBOL_RECEIVER_HEALTH_REPORT=1 python3 -B platform/greenfield/ops/recovery/runtime_generation.py health generation --expect "$3" \
  --owner-tools "$HOME/kit/platform/greenfield/ops/organization" > "$HOME/health.json" 3>"$1/health-status"
transfer=()
if [[ "$5" == donor ]]; then transfer=(--transport-out "$HOME/handoff-export"); fi
if [[ "$5" == recipient ]]; then transfer=(--transport-in "$1/handoff" --manifest-sha256 "$6" --signer-sha256 "$7"); fi
python3 -B "$1/independent/installed.py" --kit "$HOME/kit" --archive "$1/runtime.tar.gz" \
  --runtime-sha256 "$2" --generation "$3" --chromium "$4" --playwright-root "$1/independent/driver" \
  --catalog "$1/independent/catalog.json" --output "$HOME/office-mcp.json" "${transfer[@]}"
RECEIVER
if [[ "$role" == donor ]]; then
  outbox="$(dirname "$output")/qualified-handoff"
  mkdir -m 700 "$outbox"
  for name in portable.json manifest.json signer.pem signature.bin; do
    sudo test -f "$work/home/handoff-export/$name"
    if sudo test -L "$work/home/handoff-export/$name"; then exit 1; fi
    sudo cat "$work/home/handoff-export/$name" > "$outbox/$name"
  done
  for pair in manifest:manifest.json signer:signer.pem; do
    kind=${pair%%:*}; name=${pair#*:}
    actual=$(sha256sum "$outbox/$name" | cut -d" " -f1)
    recorded=$(sudo jq -er --arg key "${kind}Sha256" '.hostExport[$key]' "$work/home/office-mcp.json")
    [[ "$recorded" == "$actual" ]]
    echo "${kind}_sha=$actual" >> "$GITHUB_OUTPUT"
  done
fi
sudo cat "$work/home/oci.json" > "$work/oci.json"
sudo cat "$work/home/browser.txt" > "$work/browser.txt"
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
