#!/usr/bin/env bash
# Build and exercise the isolated A1 engineering candidate on Linux x86-64.
set -Eeuo pipefail
umask 077

usage() {
  cat <<'EOF'
Usage: bash platform/greenfield/ops/demo.sh [--build-only|--build-product] [NEW_OUTPUT_DIRECTORY]

--build-only prepares pinned source, installs its dependencies and compiles the two
entry points for a separate qualification. The default runs the complete fixture.
--build-product builds the native application without a fixture CLI or worker
qualification. It cannot provide an installed release verdict.

Requires a non-root Linux x86-64 host with glibc, local rootless Podman, Git,
Python 3.10+, npm and standard Linux build utilities. Preparation downloads
locked tools, upstream sources, package dependencies and the worker image.
Runtime requests go only to the inert model fixture on loopback.

The default output is a new private directory under the system temporary
directory. A supplied path must not exist and must be outside this repository.
EOF
}

fail() { printf 'A1 demo: %s\n' "$*" >&2; exit 1; }
if (( $# == 1 )) && [[ "$1" == "--help" || "$1" == "-h" ]]; then usage; exit 0; fi
mode=full
if [[ ${1:-} == --build-only ]]; then mode=build; shift; fi
if [[ ${1:-} == --build-product ]]; then mode=product; shift; fi
if (( $# > 1 )); then usage >&2; exit 2; fi
[[ $(uname -sm) == 'Linux x86_64' ]] || fail "use a Linux x86-64 host"
getconf GNU_LIBC_VERSION >/dev/null || fail "the locked toolchain requires glibc"
(( EUID != 0 )) || fail "run as the non-root account that owns rootless Podman"
for exe in python3 npm node git realpath curl tar sha256sum; do
  command -v "$exe" >/dev/null || fail "missing $exe on PATH"
done
python3 -c 'import sys; sys.exit(sys.version_info < (3,10))' || fail "Python 3.10 or newer is required"
ops=$(cd -- "$(dirname -- "$0")" && pwd -P)
package=$(dirname "$ops")
checkout=$(git -C "$package" rev-parse --show-toplevel)
export PYTHONDONTWRITEBYTECODE=1 CI=1
if (( $# == 1 )); then
  [[ -n "$1" && ! -L "$1" ]] || fail "choose a new output path"
  output=$(realpath -m -- "$1")
  [[ "$output/" != "$checkout/"* ]] || fail "choose an output directory outside the Sobol checkout"
  mkdir -m 700 -- "$output" || fail "choose a new path in an existing writable directory"
else
  tmpbase=$(realpath -e -- "${TMPDIR:-/tmp}")
  [[ "$tmpbase/" != "$checkout/"* ]] || fail "set TMPDIR outside the Sobol checkout"
  output=$(mktemp -d --tmpdir="$tmpbase" sobol-a1-XXXXXXXX)
fi
printf 'A1 demo output: %s\n' "$output"
mkdir "$output/logs" "$output/tools"
source_dir="$output/source"
stage=preflight
trap 'result=$?; if (( result != 0 )); then printf "A1 demo failed during %s (exit %d). See %s/logs and retained receipts.\n" "$stage" "$result" "$output" >&2; fi' EXIT

run_stage() {
  stage=$1
  shift
  printf '\n--- %s ---\n' "$stage"
  "$@" 2>&1 | tee "$output/logs/$stage.log"
}
in_dir() (cd -- "$1"; shift; "$@")

if [[ $mode != product ]]; then
  run_stage rootless-preflight python3 "$package/worker/worker.py" doctor
fi
run_stage prepare-sources python3 "$ops/candidate.py" prepare "$source_dir"
run_stage verify-sources python3 "$ops/candidate.py" verify "$source_dir"

cp "$ops/demo-tools/"{package.json,package-lock.json} "$output/tools/"
# Use the system npm only to unpack verified, prebuilt toolchain packages.
run_stage install-tools npm ci --prefix "$output/tools" --include=optional --ignore-scripts --no-audit --no-fund
modules="$output/tools/node_modules"
# With lifecycle scripts disabled, pnpm's wrapper has no shebang. Invoke its
# lock-verified platform executable directly, including from Python subprocess.
[[ -x "$modules/@pnpm/exe.linux-x64/pnpm" ]] || fail "missing the locked Linux pnpm executable"
export PATH="$modules/node-linux-x64/bin:$modules/@pnpm/exe.linux-x64:$modules/@oven/bun-linux-x64/bin:$modules/.bin:$PATH"
stage=verify-tools
python3 - "$package/candidate.lock.json" <<'PY'
import json, subprocess, sys
for tool, pin in json.load(open(sys.argv[1]))["toolchain"].items():
    seen = subprocess.check_output([tool, "--version"], text=True).strip().removeprefix("v")
    if seen != pin:
        raise SystemExit(f"{tool} version mismatch: expected {pin}, observed {seen}")
    print(f"{tool} {seen}")
PY
t3="$source_dir/t3"
oc="$source_dir/opencode"
run_stage install-t3 in_dir "$t3" pnpm --filter 't3...' --filter '@t3tools/web...' --filter '@t3tools/scripts...' install --frozen-lockfile --reporter=append-only
run_stage build-native-opencode python3 "$ops/build-native-opencode.py" "$source_dir" "$package/candidate.lock.json" "$output/native-opencode.json"
if [[ $mode != product ]]; then
  run_stage install-opencode in_dir "$oc" bun install --frozen-lockfile
fi
if [[ $mode == full ]]; then
  run_stage test-binding in_dir "$t3" env SOBOL_OFFICE_REQUEST_VECTORS="$package/qualification/handoff2/contracts/fixtures/requests.valid.json" node --test apps/server/src/sobol/admission.test.ts apps/server/src/sobol/semanticHistory.test.ts apps/server/src/sobol/plan.test.ts apps/server/src/sobol/orgRuntime.test.ts apps/server/src/sobol/orgRestoreObjects.test.ts apps/server/src/sobol/providerGrant.test.ts apps/server/src/sobol/delegation.test.ts apps/server/src/sobol/visibleTranscript.test.ts apps/server/src/sobol/scopedLineEdit.test.ts apps/server/src/sobol/orgTime.test.ts apps/server/src/sobol/officeProgram.test.ts apps/server/src/sobol/officeBranches.test.ts apps/server/src/sobol/officeBranches.native.test.ts
  run_stage history-pruning in_dir "$t3" pnpm --filter t3 exec vp test run --config ../../vite.config.ts src/orchestration-v2/ProjectionMaintenance.test.ts -t 'retains Sobol history'
  run_stage test-model-admission in_dir "$t3" pnpm --filter t3 exec vp test run --config ../../vite.config.ts src/sobol/modelAdmission.test.ts
  run_stage test-signed-review in_dir "$t3" env SOBOL_TEST_REVIEW_OPENCODE="$oc" node --test apps/server/src/sobol/review.test.ts
  run_stage local-model-upgrade node "$package/qualification/local-model/verify-upgrade.mjs" "$t3"
  run_stage test-plan bash "$package/production-plugin/test-plan.sh" "$t3" "$oc"
  run_stage negative-control python3 "$package/native-smoke/run.py" --negative-only \
    --t3 "$t3" --opencode "$oc" --receipt "$output/negative-a1.json"
fi
# Use T3's native target: it builds @t3tools/web, packs the server and copies
# the matching Vite output into the server's own static directory.
if [[ $mode == product ]]; then export VITE_SOBOL_OFFICE=1; fi
run_stage build-t3 in_dir "$t3" env T3CODE_WEB_SOURCEMAP=false pnpm exec vp run --filter t3 build
[[ -s "$t3/apps/server/dist/client/index.html" && -s "$t3/apps/server/dist/client/.vite/manifest.json" ]] || fail "the native build did not produce the web client"
if [[ $mode == product ]]; then
  printf 'Native product compiled in %s. Worker and installed qualification pending.\n' "$output"
  exit 0
fi
run_stage build-opencode in_dir "$oc/packages/cli" env OPENCODE_CHANNEL=sobol OPENCODE_VERSION=2.4.3 \
  bun run script/build.ts --single --skip-install --skip-web-ui
if [[ $mode == build ]]; then
  printf 'Pinned runtime compiled in %s. Qualification is a separate step.\n' "$output"
  exit 0
fi
run_stage compiled-plan python3 "$package/native-smoke/run.py" --negative-only --record-plan --t3 "$t3" --opencode "$oc" \
  --t3-bundle --opencode-bin "$oc/packages/cli/dist/cli-linux-x64/bin/opencode" --receipt "$output/native-a2-plan.json"
run_stage native-observation python3 "$package/native-smoke/run.py" --t3 "$t3" --opencode "$oc" \
  --t3-bundle --opencode-bin "$oc/packages/cli/dist/cli-linux-x64/bin/opencode" \
  --observe --receipt "$output/native-a1.json"
run_stage inventory bash "$ops/build-inventory.sh" "$source_dir" "$output/build-inventory"
failed=0
run_stage organization-fork python3 "$package/native-smoke/run.py" --t3 "$t3" --opencode "$oc" \
  --t3-bundle --opencode-bin "$oc/packages/cli/dist/cli-linux-x64/bin/opencode" \
  --organization-fork --receipt "$output/native-organization.json" || failed=1
run_stage independent-branches python3 "$package/native-smoke/run.py" --t3 "$t3" --opencode "$oc" \
  --t3-bundle --opencode-bin "$oc/packages/cli/dist/cli-linux-x64/bin/opencode" \
  --organization-parallel --receipt "$output/native-org-parallel.json" || failed=1
(( failed == 0 )) || fail "organization qualification failed; individual receipts are retained"
printf '\nA1 demo passed. Native receipts, logs and build inventory: %s\n' "$output"
