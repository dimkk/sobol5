#!/usr/bin/env bash
# Prepare two pinned Node generations, then exercise them on isolated Linux loopback.
set -euo pipefail
[[ $# == 2 && ${GITHUB_ACTIONS:-} == true ]] || { echo "usage (isolated Linux Actions): qualify_install.sh DEMO OUTPUT_RECEIPT" >&2; exit 2; }
demo=$(realpath "$1")
receipt=$(realpath -m "$2")
[[ ! -e "$receipt" ]]
tools=$(cd "$(dirname "$0")" && pwd)
private=$(mktemp -d /tmp/sobol-installed-XXXXXXXX)
engineer="sobol-drill-${private##*-}"
engineer=${engineer,,}
created=0
cleanup() {
  if [[ -d "$demo/pre-delivery-health" && -s "$private/health-status" ]]; then
    cp -- "$private/health-status" "$demo/pre-delivery-health/health-status" || echo "Missing pre-delivery exit observation" >&2
  fi
  if (( created )); then sudo userdel "$engineer"; fi
  sudo rm -rf -- "$private"
}
trap cleanup EXIT
generation="$private/generation"
python3 -B "$tools/runtime_generation.py" assemble "$demo" "$generation" > "$private/built.json"
anchor=$(jq -er .anchor "$private/built.json")
# Preserve the immutable pre-delivery manifest if the ordinary stock process later exits.
if [[ ${SOBOL_EXPORT_OFFLINE:-0} == 1 ]]; then
  mkdir -m 700 "$demo/pre-delivery-health"
  cp "$generation/runtime.json" "$demo/pre-delivery-health/runtime.json"
  [[ $(sha256sum "$demo/pre-delivery-health/runtime.json" | cut -d' ' -f1) == "$anchor" ]]
fi
# Preparation may fetch this one exact public package. node_patch validates its pinned SHA-512.
npm pack --silent --ignore-scripts --pack-destination "$private" node-linux-x64@26.13.0 >/dev/null
older="$private/older-generation"
python3 -B "$tools/node_patch.py" "$generation" "$private/node-linux-x64-26.13.0.tgz" "$older" --expect "$anchor" > "$private/older.json"
older_anchor=$(jq -er .anchor "$private/older.json")
# Verifier comes from the reviewed checkout, not the generation to be executed.
install -m 444 "$tools/verify_toolkit.py" "$private/verify_toolkit.py"
sudo useradd --no-create-home --home-dir "$private/home" --user-group "$engineer"
created=1
mkdir "$private/home"
chmod 711 "$private"
sudo chown -hR "$engineer:$engineer" "$generation" "$older" "$private/home"
# The first isolated probe inherits a write-only descriptor to a runner-owned file.
install -m 600 /dev/null "$private/health-status"
# The build workspace and its package directories have no role in runtime.
# The fresh user only receives this relocated generation, system Linux tools
# and loopback. Mount hiding prevents accidental access to the builder's files.
sudo unshare --mount --net -- bash -euc '
  mount --make-rprivate /
  ip link set lo up
  mount -t tmpfs -o size=1m tmpfs /home/runner
  cd "$1"
  setpriv --reuid="$2" --regid="$2" --init-groups env -i HOME="$1" PATH=/usr/bin:/bin \
    /usr/bin/python3 -I "$5" "$3" --expect "$4" >&2
  setpriv --reuid="$2" --regid="$2" --init-groups env -i HOME="$1" PATH=/usr/bin:/bin \
    /usr/bin/python3 -I "$5" "$6" --expect "$7" >&2
  setpriv --reuid="$2" --regid="$2" --init-groups env -i HOME="$1" PATH=/usr/bin:/bin SOBOL_RECEIVER_HEALTH_REPORT=1 \
    /usr/bin/python3 -B "$3/tools/runtime_generation.py" health "$3" --expect "$4" > health.json 3>"$8"
  exec setpriv --reuid="$2" --regid="$2" --init-groups env -i HOME="$1" PATH=/usr/bin:/bin \
    /usr/bin/python3 -B "$3/tools/runtime_upgrade_drill.py" "$6" "$7" "$3" "$4"
' _ "$private/home" "$engineer" "$generation" "$anchor" "$private/verify_toolkit.py" "$older" "$older_anchor" "$private/health-status" > "$private/upgrade.json"
sudo cat "$private/home/health.json" > "$private/health.json"
python3 - "$private/built.json" "$private/health.json" "$private/upgrade.json" "$receipt" <<'PY'
import json, sys
from pathlib import Path
built, check, upgrade = (json.loads(Path(p).read_bytes()) for p in sys.argv[1:4])
if check["anchor"] != built["anchor"] or not check["health"]["t3Authenticated"] or check["health"]["modelAttempts"] != 0:
    raise SystemExit("fresh principal did not verify the same runtime")
if upgrade["verdict"] != "pass":
    raise SystemExit("native A/B/A did not qualify")
with Path(sys.argv[4]).open("x") as f:
    json.dump({"verdict":"pass","scope":"fresh-linux-user/offline-loopback","closure":built,"check":check,"upgrade":upgrade},
              f,indent=2,sort_keys=True)
print(json.dumps(check, sort_keys=True))
PY

# Exercise the policy-gated selector on a second disposable installation with the verified A/B/A record.
sudo chown -hR "$(id -u):$(id -g)" "$generation" "$older"
# This disposable installation is owned by the build account after the UID switch.
# Give its worker runtime the same private-directory guarantee as the receiver.
install -d -m 700 "$private/routine-runtime"
SOBOL_RUNTIME_START_DIAGNOSTICS=1 XDG_RUNTIME_DIR="$private/routine-runtime" python3 -B "$tools/../release/qualify_routine.py" "$older" "$older_anchor" "$generation" "$anchor" \
  "$receipt" "$demo/routine-update.json"

# Export the exact public file manifest exercised above. It contains only
# relative qualified paths, sizes, mode bits, digests and links.
sudo cat "$generation/runtime.json" > "$demo/runtime-closure.json"
[[ $(sha256sum "$demo/runtime-closure.json" | cut -d" " -f1) == "$anchor" ]]
# The explicit release lane retains just the reviewed runtime, notices and operator files.
if [[ ${SOBOL_EXPORT_OFFLINE:-0} == 1 ]]; then
  python3 -B "$tools/offline_bundle.py" pack "$demo" "$generation" "$receipt" \
    "$private/node-linux-x64-26.13.0.tgz" "$RUNNER_TEMP/offline-runtime"
  jq -er '"runtime_sha=" + .tarSha256, "generation=" + .generation, "extractor_sha=" + .extractorSha256' \
    "$RUNNER_TEMP/offline-runtime/delivery.json" >> "$GITHUB_OUTPUT"
fi
