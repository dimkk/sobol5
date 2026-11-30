# Native observation component test

The C build registers `browser_screenshot({url})` in the OpenCode tool registry. T3 grants the exact worker loopback URL once per order/generation. The built-in tool starts the bound worker's Playwright MCP on stdio, navigates to the page, obtains a PNG in the same client and closes the MCP session. Native OpenCode records a file part in the transcript. The OpenAI Chat route emits its bytes as an `image_url` in a user message accompanying the tool response.

The default native test starts a deterministic stdio peer that returns a one-pixel PNG. The live component fixture runs Chromium and the official Playwright MCP implementation against an ephemeral HTML page. It uses the package's supplied-context API and a disposable worker-controller fixture. The test checks PNG signature, viewport dimensions and exact byte equality at a loopback HTTP provider. The production-image, two-client and restart checks run through the worker preflight and composed native smoke.

With the pinned patches applied and OpenCode's frozen dependencies installed, use a Linux host with Node, Bun and a Chromium executable. Run from the Sobol repository with `OPENCODE_TREE` and `CHROMIUM_EXECUTABLE` set to the absolute paths of the prepared OpenCode checkout and the test browser.

```sh
set -eu
fixture_dir=$(mktemp -d)
trap 'rm -rf "$fixture_dir"' EXIT
cp platform/greenfield/production-plugin/observation-component.mjs "$fixture_dir/"
npm install --prefix "$fixture_dir" --no-audit --no-fund @playwright/mcp@0.0.86 @modelcontextprotocol/sdk@1.29.0
export SOBOL_TEST_MCP_CLI="$fixture_dir/observation-component.mjs"
export SOBOL_TEST_NODE="$(command -v node)"
export SOBOL_TEST_CHROMIUM="$CHROMIUM_EXECUTABLE"
cd "$OPENCODE_TREE/packages/core"
bun test test/sobol-guard.test.ts
```
