#!/usr/bin/env bash
set -eu

if [[ $# != 2 ]]; then
  echo "Usage: bash test-plan.sh <prepared-t3> <prepared-opencode>" >&2
  exit 2
fi
t3=$(realpath -- "$1")
opencode=$(realpath -- "$2")
log=$(mktemp)
SOBOL_PLAN_PROFILE=1 node "$t3/apps/server/src/sobol/servePlanFixture.ts" 0 >"$log" 2>&1 &
server=$!
cleanup() {
  kill "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  rm -f "$log"
}
trap cleanup EXIT
for ((attempt=0; attempt<200; attempt++)); do
  if grep -q '"ready":true' "$log"; then break; fi
  if ! kill -0 "$server" 2>/dev/null; then cat "$log" >&2; exit 1; fi
  sleep 0.1
done
port=$(python3 - "$log" <<'PY'
import json
import sys

with open(sys.argv[1]) as stream:
    for line in stream:
        if line.startswith("{"):
            ready = json.loads(line)
            if ready.get("ready") and 0 < ready["port"] <= 65535:
                print(ready["port"])
                break
    else:
        raise SystemExit("T3 plan fixture did not bind a loopback port")
PY
)
cd "$opencode/packages/core"
SOBOL_TEST_PLAN_URL="http://127.0.0.1:$port/api/sobol/v1/admit" \
  SOBOL_TEST_PLAN_SESSION=ses_plan SOBOL_TEST_PLAN_ORDER=order \
  SOBOL_TEST_PLAN_GENERATION=1 bun test test/sobol-plan.test.ts
