// Install the pinned test packages beside this file in a disposable directory.
// The test fixture invokes this entry point with the same viewport and URL options as the MCP CLI.
import { createConnection } from "@playwright/mcp";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { chromium } from "playwright";

function argument(name) {
  const index = process.argv.indexOf(name);
  if (index < 0 || !process.argv[index + 1]) throw new Error(`Missing ${name}`);
  return process.argv[index + 1];
}

const origin = argument("--allowed-origins");
if (!/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.test(origin)) throw new Error("Invalid fixture origin");
const browser = await chromium.launch({
  headless: true,
  executablePath: argument("--executable-path"),
});
const context = await browser.newContext({ viewport: { width: 320, height: 240 }, serviceWorkers: "block" });
await context.route("**/*", (route) =>
  new URL(route.request().url()).origin === origin ? route.continue() : route.abort(),
);

const server = await createConnection({
  capabilities: ["vision"],
  outputDir: argument("--output-dir"),
  ignoreRoots: true,
  imageResponses: "allow",
}, async () => context);
await server.connect(new StdioServerTransport());
process.stdin.once("end", () => void browser.close());
