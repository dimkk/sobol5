#!/usr/bin/env bash
set -euo pipefail
role=$1
runtime_sha=$2
generation=$3
extractor_sha=$4
case "$role" in donor|receiver|experiment|repair) ;; *) exit 2 ;; esac
work=$5
variant=${CUTOVER_SURFACE:-}
clean_transfer=${SOBOL_CLEAN_TRANSFER:-0}
case "$clean_transfer" in
  0) ;;
  1) [[ ( "$role" == donor || "$role" == receiver ) && -z "$variant" ]] || exit 2 ;;
  *) exit 2 ;;
esac
experiment_surface=${EXPERIMENT_SURFACE:-api}
case "$experiment_surface" in api|mcp|office) ;; *) exit 2 ;; esac
case "$variant" in ""|api|mcp|office) ;; *) exit 2 ;; esac
scenario=$experiment_surface
oci_sha=${SOBOL_WORKER_OCI_SHA:-}
if [[ "$role" == repair ]]; then
  scenario=${SOBOL_SCENARIO_VARIANT:?fresh repair requires an independent scenario variant}
  case "$scenario" in api|mcp|office) ;; *) exit 2 ;; esac
  [[ "$oci_sha" =~ ^[a-f0-9]{64}$ ]]
elif [[ -n "$oci_sha" ]]; then
  [[ "$oci_sha" =~ ^[a-f0-9]{64}$ ]]
fi
user="sobol-cutover"
if [[ "$role" == repair ]]; then user="sobol-recv-repair"; fi
finish() {
  rc=$?
  if sudo -u "$user" -- test -s "$work/home/receipt.json"; then
    sudo -u "$user" -- cat "$work/home/receipt.json" > "$work/receipt.json"
  elif [[ ! -s $work/receipt.json ]]; then
    jq -n --arg digest "$runtime_sha" --arg generation "$generation" --arg phase "$phase" --argjson code "$rc" \
      '{schema:"sobol.h2.receiver-counterexample.v1",disposition:"hold",runtimeSha256:$digest,generation:$generation,phase:$phase,exitCode:$code}' > "$work/receipt.json"
    if (( rc == 0 )); then rc=1; fi
  fi
  mkdir -p "$work/public"
  if sudo -u "$user" -- test -s "$work/home/oci.json"; then
    sudo -u "$user" -- cat "$work/home/oci.json" | jq --arg sha "$runtime_sha" --arg generation "$generation" \
      '. + {runtimeSha256:$sha, generation:$generation}' > "$work/public/installed-worker-store.json"
  elif sudo -u "$user" -- test -s "$work/home/oci-image.json"; then
    sudo -u "$user" -- cat "$work/home/oci-image.json" | jq --arg sha "$runtime_sha" --arg generation "$generation" \
      '. + {runtimeSha256:$sha, generation:$generation, workerBrowserQualification:"incomplete"}' \
      > "$work/public/installed-worker-store.json"
  fi
  for name in clean-install.json oci-image.json oci.json browser.txt office-fanout.json receipt.png signed-transfer-views/office-visual-decision.json \
      signed-transfer-views/compare-provenance.png signed-transfer-views/compare-cost-split.png \
      signed-transfer-views/independent-review.png signed-transfer-views/staged-transfer.png \
      receipt.defective.grader/observed.json receipt.defective.grader/tally.png \
      receipt.fixed.grader/observed.json receipt.fixed.grader/tally.png \
      receipt.branch-{a,b}.grader/{observed.json,tally.png} \
      historical-replay/office-historical-replay.json historical-replay/replay-{,r2-}{L1,L2,L3}-{3d,graph,table}.png \
      historical-replay/replay-speed-{1,4,10}.png restored-replay/r{1,2}-{space,table}.png; do
    if sudo -u "$user" -- test -s "$work/home/$name"; then
      mkdir -p "$work/public/$(dirname "$name")"
      sudo -u "$user" -- cat "$work/home/$name" > "$work/public/$name"
    fi
  done
  for slot in a b; do
    if [[ -s $work/reviewer/$slot.pub ]]; then
      cp -- "$work/reviewer/$slot.pub" "$work/public/reviewer-$slot.pub"
    fi
    if [[ -f $work/reviewer/$slot.mjs && ! -L $work/reviewer/$slot.mjs ]]; then
      mkdir -p "$work/public/grading-$slot"
      cp -- "$work/reviewer/$slot.mjs" "$work/public/grading-$slot/artifact.mjs"
    fi
    for name in input.json signed-body.json verdict.json observed.json tally.png tally-normalized.png; do
      source="$work/reviewer/grading-$slot/$name"
      if [[ -s "$source" ]]; then
        mkdir -p "$work/public/grading-$slot"
        cp -- "$source" "$work/public/grading-$slot/$name"
      fi
    done
    if [[ -s $work/reviewer/grading-$slot/verdict.json ]]; then
      cp -- "$work/reviewer/grading-$slot/verdict.json" "$work/public/reviewer-$slot-verdict.json"
    fi
  done
  if [[ "$role" == repair ]] && sudo -u "$user" -- test -d "$work/home/repair-artifacts" \
      && sudo -u "$user" -- test -s "$work/home/receipt.json"; then
    mkdir -p "$work/public/repair-artifacts"
    if sudo -u "$user" -- python3 -I - "$work/home" > "$work/repair-artifacts.partial.tar" <<'ARTIFACTS'
import hashlib, io, json, os, re, stat, sys, tarfile
from pathlib import Path

home = Path(sys.argv[1])
directory = home / "repair-artifacts"
name_pattern = re.compile(r"([0-9a-f]{64})\.(png|mjs|py|json)")
references = set()

def collect(value):
    if isinstance(value, dict):
        for key, element in value.items():
            collect(key)
            collect(element)
    elif isinstance(value, list):
        for element in value:
            collect(element)
    elif isinstance(value, str):
        match = re.fullmatch(r"(?:sha256:)?([0-9a-f]{64})", value)
        name = name_pattern.fullmatch(value.rsplit("/", 1)[-1])
        if match or name:
            references.add((match or name).group(1))

collect(json.loads((home / "receipt.json").read_bytes()))
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as output:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in sorted(os.listdir(fd)):
            match = name_pattern.fullmatch(name)
            if not match or match.group(1) not in references:
                continue
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                    raise ValueError("unexpected referenced repair artifact")
                data = source.read()
            if hashlib.sha256(data).hexdigest() != match.group(1):
                raise ValueError("referenced repair artifact was modified")
            header = tarfile.TarInfo(name)
            header.size = len(data)
            header.mode = 0o444
            output.addfile(header, io.BytesIO(data))
    finally:
        os.close(fd)
ARTIFACTS
    then
      tar -xf "$work/repair-artifacts.partial.tar" --no-same-owner --no-same-permissions -C "$work/public/repair-artifacts" || rc=1
    else
      rc=1
    fi
    rm -f -- "$work/repair-artifacts.partial.tar"
  fi
  for name in recovered-verdict.json recovered-grading/observed.json recovered-grading/tally.png; do
    if [[ -s $work/reviewer/$name ]]; then
      mkdir -p "$work/public/$(dirname "$name")"
      cp -- "$work/reviewer/$name" "$work/public/$name"
    fi
  done
  printf '%s\n' "$rc" > "$work/end.partial"
  mv -- "$work/end.partial" "$work/end"
  trap - EXIT
  exit "$rc"
}
phase=preparation
trap finish EXIT
install -d -m 755 "$work/independent" "$work/independent/driver" "$work/exchange" "$work/exchange/in" "$work/handoff"
chmod 711 "$work"
sudo useradd --no-create-home --home-dir "$work/home" --user-group "$user"
sudo install -d -m 700 -o "$user" -g "$user" "$work/home" "$work/run"
if [[ -n "$oci_sha" ]]; then
  for mapping in /etc/subuid /etc/subgid; do
    awk -F: -v user="$user" '$1 == user && $3 >= 65536 { found=1 } END {exit !found}' "$mapping"
  done
fi
sudo install -d -m 755 -o "$user" -g "$user" "$work/exchange/out"
here=$(cd "$(dirname "$0")" && pwd)
recovery="$here/../../ops/recovery"
bash "$here/stage_receiver.sh" "$work/independent"
if [[ "$clean_transfer" == 1 ]]; then
  install -m 444 "$here/clean_lifecycle_transfer.py" "$work/independent/"
fi
if [[ -n "$oci_sha" ]]; then
  src=${SOBOL_WORKER_OCI_PATH:-"$RUNNER_TEMP/incoming-worker/worker.oci.tar"}
  [[ -f "$src" && ! -L "$src" ]]
  mv -- "$src" "$work/worker.oci.tar"
  chmod 444 "$work/worker.oci.tar"
  install -m 444 "$recovery/qualify_receiver_worker.sh" "$work/independent/"
fi
install -m 444 "$here/fixtures/organization.fixture.v1.json" "$here/../../worker/fixtures/shared-canvas.mjs" "$work/independent/"
install -m 444 "$here/../../production-repair/contract.py" "$work/independent/tally_contract.py"
install -m 444 "$here/contracts/mcp-tool-catalog.v1.json" "$work/independent/catalog.json"
install -m 444 "$here/../owner-ui"/{package.json,package-lock.json} "$work/independent/driver/"
npm ci --prefix "$work/independent/driver" --ignore-scripts --no-fund --no-audit
incoming="$RUNNER_TEMP/incoming-runtime"
echo "$extractor_sha  $incoming/extract_kit.py" | sha256sum --check --strict
install -m 444 "$incoming/extract_kit.py" "$work/extract.py"
mv -- "$incoming/sobol-engineering-linux-x64.tar.gz" "$work/runtime.tar.gz"
chmod 444 "$work/runtime.tar.gz"
if [[ "$clean_transfer" == 0 ]]; then
  install -d -m 700 "$work/reviewer"
  for key in a b; do
    openssl genpkey -algorithm ed25519 -out "$work/reviewer/$key.pem"
    openssl pkey -in "$work/reviewer/$key.pem" -pubout -out "$work/reviewer/$key.pub"
  done
  if [[ $role == receiver ]]; then
    openssl genpkey -algorithm ed25519 -out "$work/reviewer/key.pem"
    openssl pkey -in "$work/reviewer/key.pem" -pubout > "$work/independent/receiver-public.pem"
  fi
  cat "$work/reviewer/"{a,b}.pub >> "$work/independent/receiver-public.pem"
  chmod 444 "$work/independent/receiver-public.pem"
fi
chrome=$(command -v google-chrome || command -v chromium)
phase=isolated-installation
# Older cutover jobs predate shipped worker provisioning. Their receiver keeps
# its original no-new-privileges restriction. Rootless newuidmap/newgidmap are
# needed solely for the explicitly supplied OCI path.
if [[ -z "$oci_sha" ]]; then export SOBOL_RECEIVER_NO_NEW_PRIVILEGES=1; fi
bash "$recovery/receiver_namespace.sh" "$work" "$user" "$work" "$runtime_sha" "$generation" \
  "$chrome" "$role" "$variant" "$scenario" "$oci_sha" "$clean_transfer" <<'RECEIVER'
work=$1
export SOBOL_E2E03_SURFACE=$6 SOBOL_SCENARIO_VARIANT=$7
[[ $(ls /sys/class/net) == lo ]]
python3 -I "$work/extract.py" extract "$work/runtime.tar.gz" "$2" "$HOME/kit" >/dev/null
cd "$HOME/kit"
if [[ -n "$8" ]]; then
  python3 -I platform/greenfield/ops/recovery/verify_toolkit.py generation --expect "$3"
  bash "$work/independent/qualify_receiver_worker.sh" "$work/worker.oci.tar" "$8" \
    "$HOME/kit/generation/worker/worker.py" "$HOME/kit/platform/greenfield/ops/recovery/worker_image.py" "$HOME"
fi
case "$5" in
  receiver) scenario_args=(--transport-in "$work/handoff") ;;
  donor) scenario_args=(--transport-out "$HOME/export") ;;
  experiment) scenario_args=(--branch-experiment) ;;
  repair) scenario_args=(--fresh-repair --scenario-variant "$SOBOL_SCENARIO_VARIANT") ;;
esac
if [[ "$9" == 1 ]]; then scenario_args+=(--clean-transfer); fi
exec python3 -B "$work/independent/installed.py" --kit "$HOME/kit" --archive "$work/runtime.tar.gz" \
  --runtime-sha256 "$2" --generation "$3" --chromium "$4" --playwright-root "$work/independent/driver" \
  --catalog "$work/independent/catalog.json" --output "$HOME/receipt.json" --rendezvous "$work/exchange" "${scenario_args[@]}"
RECEIVER
