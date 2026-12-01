#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
destination=$1
files=(
  scenario_surface.py scenario_office.mjs scenario_office_experiment.mjs
  installed.py installed_delivery_controls.py native_mcp.py office_mcp_scenario.py
  installed_office.mjs handoff_host.py transfer_surface.py transfer_context.py late_tool_scenario.py rendezvous.py execution_scenario.py
  advisor-definition.signed.json check_advisor_definition.mjs
  repair_auth.mjs repair_fixed_office.mjs repair_scenario.py
  repair_worker_witness.py repair_resume_witness.py native_plan_witness.py scenario_office_repair.mjs physical_request_witness.py effect_scenario.py signed_scenario.py verify_grading_input.py
  provider_mcp_scenario.py resource_scenario.py advisor_scenario.py scoped_office_call.py sealed_review_call.py branch_barrier.py
  experiment_scenario.py experiment_results.py office_historical_replay.mjs office_visual_decision.mjs
  scenario_office_transfer.mjs office_browser_profile.mjs tally_grader.mjs tally_grading.py
)
for file in "${files[@]}"; do
  install -m 444 "$here/$file" "$destination/$file"
done
install -m 444 "$here"/fixtures/scenarios/E2E-*.json "$destination/"
