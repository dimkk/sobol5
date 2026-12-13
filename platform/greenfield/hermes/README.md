# Managed Hermes Agent

The Linux kit installs the [upstream MIT-licensed Hermes Agent v1.0.3](https://github.com/NousResearch/hermes-agent/tree/0d1146454c1f98757ec420f14ab480c29dc8367e) into private service state.
The installer checks the detached commit and uv lock, then installs the ACP extra
with Python 3.14. Git, uv and the frozen dependencies must be available. A local
checkout containing the release can supply Git objects. The pinned release runs
the native ACP session and agent loop. No copy of an existing Hermes account,
OAuth profile, plugin directory, memory or scheduler is used.

Supply `--endpoint http://127.0.0.1:8000/v1/chat/completions --model MODEL_ID`
to the kit installer to enable the managed provider beside OpenCode. Leave both
unset to install it disabled. Only an approved numeric loopback route may be
selected. The service on that port receives work content and is a trust boundary.
It must implement OpenAI-compatible chat completions, tools and final usage,
report the selected model exactly, and enforce the configured input ceiling.
A local proxy may itself incur charges. It is the operator's responsibility to
declare rates, capacity and any remote data use accurately. The physical meter
records requested effort and measured token counts. The endpoint must support
the requested reasoning level. A usage receipt alone cannot establish that a
particular reasoning algorithm ran.

## Additional managed profiles

At first installation, `ops/install.py` (or the extracted kit installer)
accepts up to 15 additional model and effort pairs, for example
`--model atlas --effort low --hermes-profile atlas high --hermes-profile small none`
along with the authorized endpoint. Each pair must be distinct. Alternatives
share the primary launch command, route, and limits. They cannot specify a
different endpoint, credential, tool set or quota. Their IDs derive from the
original profile digest and the pair, independent of order or install path.
Each instance has its own native session directory. The context digest covers
the installed shim bytes as well as the profile and effort. A changed context
needs a fresh practical exam. Prior observations keep their original context.

Declare shared resource windows once for `sobol-hermes` in `state/pacer.json`.
For a local ACP probe with unknown authentication and no usage snapshot,
recommendations require explicit nonempty owner windows, a monetary budget,
observed episode cost and a PASSED exam for this exact profile. A stale snapshot
remains UNKNOWN. These forecasts do not grant work or authorize expenditure.

## Admission

T3 pins the provider instance, launch command, release, profile digest and
reasoning effort. Stale or missing settings block a new prompt. Each issued
turn receives the current thread's MCP and physical admission capabilities via
ACP metadata. A missing grant, unrecognized tool, altered model, or missing
terminal usage fails the turn. Uncertain cost remains reserved. The managed
provider accepts text work and the canonical Office tool definitions. It has
no general shell or direct host network tool. Native resume retains visible
text inside private state, bound to the same T3 thread and profile. Independent
branches and restored organizations start with fresh authority.

Managed delegated producers can record a plan. The native writer must authorize
each workspace operation against a post carrying an accepted plan revision.
The read and produce action identifiers are SHA-256 of compact UTF-8 JSON
arrays such as `["read_workspace","input.txt"]` and
`["write_result","report.txt"]`. The two tools support single, explicitly
named UTF-8 files up to 64 KiB. Writes create a new file under `results/`.
An exact `tool_forbidden` receipt from the writer records a failed tool call
without touching the workspace. The agent can try a permitted action, subject
to fresh model and tool admission. An incomplete receipt, stale identity or
transport error stops the turn.
The existing T3 sealer records the final tree and Git object IDs. Browser
capture and binary prompt parts require a capable route. The runtime network
guard assumes the verified Python distribution. It is no OS sandbox.

## Offline qualification

Run from the repo root with the product dependencies installed and a free
loopback test port. Use a disposable private directory and a synthetic model
name. The test owns its port and never calls an existing model service.

```sh
ROOT=$(mktemp -d)/hermes
python3 platform/greenfield/hermes/install.py --root "$ROOT" \
  --model sobol-fixture --endpoint http://127.0.0.1:43344/v1/chat/completions
python3 platform/greenfield/hermes/qualify_runtime.py "$ROOT"
python3 platform/greenfield/hermes/qualify_runtime.py "$ROOT" --t3
(cd product/apps/server && node --test src/sobol/officeProgram.test.ts)
```

The direct ACP probe checks restart, cancellation, 24 receipt cases and a
mismatched turn in the native loop. The T3 registry adapter probe records
a plan, reads an input, receives a denied write, corrects it, then calls
Office. It verifies the failed and completed tool statuses separately.
Both probes use deterministic model, Office and meter receivers. The writer
tests exercise native delegation and immutable tool receipts against SQLite.

## Mixed organization on an extracted Linux kit

Add `--multiple-hermes` to the following check to exercise a third member
on the same Hermes model with high effort. It verifies distinct native sessions,
independent qualification contexts, the exact request digests observed for
both efforts and one shared account across all three goals.

Run the following command using a checkout of the pinned Hermes release for
the optional local mirror. For a kit with a matching offline supplement,
replace `--hermes-source /path/to/hermes-agent` with `--offline /path/to/supplement`.
Set `TMPDIR` to a private, executable filesystem with room for the disposable
installation.

```sh
python3 platform/greenfield/hermes/qualify_installed.py /path/to/kit \
  --hermes-source /path/to/hermes-agent
```

The test creates a fresh installation and authenticated Office session,
registers the workspace, selects two members of one organization, and funds
one shared token and time account. The same synthetic model name is served
by two isolated loopback receivers. Both native harnesses must complete
separate goals with their own model requests, verified usage receipts,
distinct threads and sealed workspaces. The test pauses the organization,
reassigns the first member and compares the original trace and account
before removing the disposable installation. This tests routing and
accounting. It does not certify the skills of a real model.
