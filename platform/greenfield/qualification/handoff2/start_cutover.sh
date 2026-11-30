#!/usr/bin/env bash
set -euo pipefail
role=$1
runtime_sha=$2
generation=$3
extractor_sha=$4
case "$role" in donor|receiver|experiment) ;; *) exit 2 ;; esac
work=$5
user="sobol-cutover"
finish() {
  rc=$?
  if sudo -u "$user" -- test -s "$work/home/receipt.json"; then
    sudo -u "$user" -- cat "$work/home/receipt.json" > "$work/receipt.json"
  elif [[ ! -s $work/receipt.json ]]; then
    jq -n --arg digest "$runtime_sha" --arg generation "$generation" --arg phase "$phase" --argjson code "$rc" \
      '{schema:"sobol.h2.receiver-counterexample.v1",disposition:"hold",runtimeSha256:$digest,generation:$generation,phase:$phase,exitCode:$code}' > "$work/receipt.json"
  fi
  mkdir -p "$work/public"
  for name in office-fanout.json receipt.png signed-transfer-views/office-visual-decision.json \
      signed-transfer-views/compare-provenance.png signed-transfer-views/compare-cost-split.png \
      signed-transfer-views/independent-review.png signed-transfer-views/staged-transfer.png \
      receipt.defective.grader/observed.json receipt.defective.grader/tally.png \
      receipt.fixed.grader/observed.json receipt.fixed.grader/tally.png \
      receipt.branch-{a,b}.grader/{observed.json,tally.png} \
      historical-replay/office-historical-replay.json historical-replay/replay-{L1,L2,L3}-{3d,graph,table}.png \
      historical-replay/replay-speed-{1,4,10}.png; do
    if sudo -u "$user" -- test -s "$work/home/$name"; then
      mkdir -p "$work/public/$(dirname "$name")"
      sudo -u "$user" -- cat "$work/home/$name" > "$work/public/$name"
    fi
  done
  for slot in a b; do
    if [[ -s $work/reviewer/grading-$slot/verdict.json ]]; then
      cp -- "$work/reviewer/grading-$slot/verdict.json" "$work/public/reviewer-$slot-verdict.json"
    fi
  done
  for name in recovered-verdict.json recovered-grading/observed.json recovered-grading/tally.png; do
    if [[ -s $work/reviewer/$name ]]; then
      mkdir -p "$work/public/$(dirname "$name")"
      cp -- "$work/reviewer/$name" "$work/public/$name"
    fi
  done
  printf '%s\n' "$rc" > "$work/end.partial"
  mv -- "$work/end.partial" "$work/end"
}
phase=preparation
trap finish EXIT
install -d -m 755 "$work/independent" "$work/independent/driver" "$work/exchange" "$work/exchange/in" "$work/handoff"
chmod 711 "$work"
sudo useradd --no-create-home --home-dir "$work/home" --user-group "$user"
sudo install -d -m 700 -o "$user" -g "$user" "$work/home"
sudo install -d -m 755 -o "$user" -g "$user" "$work/exchange/out"
here=$(cd "$(dirname "$0")" && pwd)
install -m 444 "$here"/scenario_surface.py "$here"/scenario_office*.mjs "$here"/fixtures/scenarios/E2E-*.json "$work/independent/"
install -m 444 "$here"/{installed.py,native_mcp.py,office_mcp_scenario.py,installed_office.mjs,handoff_host.py,rendezvous.py,execution_scenario.py,effect_scenario.py,signed_scenario.py,verify_grading_input.py,provider_mcp_scenario.py,resource_scenario.py,advisor_scenario.py,branch_barrier.py,experiment_scenario.py,experiment_results.py,office_historical_replay.mjs,office_visual_decision.mjs,office_browser_profile.mjs,tally_grader.mjs,tally_grading.py} "$work/independent/"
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
chrome=$(command -v google-chrome || command -v chromium)
phase=isolated-installation
set +e
sudo unshare --mount --net -- bash -euc '
  mount --make-rprivate /
  ip link set lo up
  mount -t tmpfs -o size=1m tmpfs /home/runner
  cd "$1/home"
  exec setpriv --reuid="$2" --regid="$2" --init-groups --no-new-privs \
    env -i HOME="$1/home" PATH=/usr/bin:/bin /bin/bash -euc '\''
      work=$1
      python3 -I "$work/extract.py" extract "$work/runtime.tar.gz" "$2" "$HOME/kit" >/dev/null
      cd "$HOME/kit"
      case "$5" in
        receiver) transfer=(--transport-in "$work/handoff") ;;
        donor) transfer=(--transport-out "$HOME/export") ;;
        experiment) transfer=(--branch-experiment) ;;
      esac
      exec python3 -B "$work/independent/installed.py" --kit "$HOME/kit" --archive "$work/runtime.tar.gz" \
        --runtime-sha256 "$2" --generation "$3" --chromium "$4" --playwright-root "$work/independent/driver" \
        --catalog "$work/independent/catalog.json" --output "$HOME/receipt.json" --rendezvous "$work/exchange" "${transfer[@]}"
    '\'' _ "$1" "$3" "$4" "$5" "$6"
' _ "$work" "$user" "$runtime_sha" "$generation" "$chrome" "$role" &
pid=$!
wait "$pid"
rc=$?
exit "$rc"
