#!/usr/bin/env bash
# Disposable Linux CI. Build from an already qualified demo without fetching new packages.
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
  if (( created )); then sudo userdel "$engineer"; fi
  sudo rm -rf -- "$private"
}
trap cleanup EXIT
generation="$private/generation"
python3 -B "$tools/runtime_generation.py" assemble "$demo" "$generation" > "$private/built.json"
anchor=$(jq -er .anchor "$private/built.json")
# Verifier comes from the reviewed checkout, not the generation to be executed.
install -m 444 "$tools/verify_toolkit.py" "$private/verify_toolkit.py"
sudo useradd --no-create-home --home-dir "$private/home" --user-group "$engineer"
created=1
mkdir "$private/home"
chmod 711 "$private"
sudo chown -hR "$engineer:$engineer" "$generation" "$private/home"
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
  exec setpriv --reuid="$2" --regid="$2" --init-groups env -i HOME="$1" PATH=/usr/bin:/bin \
    /usr/bin/python3 -B "$3/tools/runtime_generation.py" health "$3" --expect "$4"
' _ "$private/home" "$engineer" "$generation" "$anchor" "$private/verify_toolkit.py" > "$private/health.json"
python3 - "$private/built.json" "$private/health.json" "$receipt" <<'PY'
import json, sys
from pathlib import Path
built, check = (json.loads(Path(p).read_bytes()) for p in sys.argv[1:3])
if check["anchor"] != built["anchor"] or not check["health"]["t3Authenticated"] or check["health"]["modelAttempts"] != 0:
    raise SystemExit("fresh principal did not verify the same runtime")
with Path(sys.argv[3]).open("x") as f:
    json.dump({"verdict":"pass","scope":"fresh-linux-user/offline-loopback","closure":built,"check":check},
              f,indent=2,sort_keys=True)
print(json.dumps(check, sort_keys=True))
PY
