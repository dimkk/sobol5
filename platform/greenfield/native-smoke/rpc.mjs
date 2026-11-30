// Run next to a node_modules link to the pinned T3 apps/server dependencies.
import { randomUUID } from "node:crypto";
import { access, writeFile } from "node:fs/promises";
import { join } from "node:path";
import * as NodeWS from "@effect/platform-node/NodeWS";
import { ORCHESTRATION_PROTOCOL_HEADER, ORCHESTRATION_PROTOCOL_VERSION, WsRpcGroup } from "@t3tools/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { RpcClient, RpcSerialization } from "effect/rpc";
import { Socket } from "effect/socket";

const [origin, workspace, threadId, output, brief, selectedModel = "inert", providerInstance = "opencode", readyDirectory, priorRunId] = process.argv.slice(2);
const realInference = ["qwen3-vl-2b-instruct-q4km", "qwen3-vl-4b-instruct-q4km"].includes(selectedModel);
const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const token = Buffer.concat(chunks).toString("utf8").trim();
const headers = {
  Authorization: "Bearer " + token,
  "Content-Type": "application/json",
  [ORCHESTRATION_PROTOCOL_HEADER]: String(ORCHESTRATION_PROTOCOL_VERSION),
};
async function post(path, payload) {
  const response = await fetch(origin + path, {
    method: "POST", headers, redirect: "error",
    ...(payload !== undefined && { body: JSON.stringify(payload) }),
  });
  if (!response.ok) throw new Error(path + " HTTP " + response.status);
  return response;
}

const projectId = randomUUID();
if (!priorRunId) await post("/api/projects/mutate", {
  type: "project.create", commandId: randomUUID(), projectId,
  title: "Isolated Sobol native smoke", workspaceRoot: workspace,
});
const { ticket } = await (await post("/api/auth/websocket-ticket")).json();
const ws = new URL("/ws", origin.replace(/^http:/, "ws:"));
ws.searchParams.set("orchestrationProtocol", String(ORCHESTRATION_PROTOCOL_VERSION));
ws.searchParams.set("wsTicket", ticket);

await Effect.runPromise(Effect.scoped(Effect.gen(function* () {
  const protocol = yield* Layer.build(RpcClient.layerProtocolSocket().pipe(
    Layer.provide(Socket.layerWebSocket(ws.href)),
    Layer.provide(RpcSerialization.layerJson),
    Layer.provide(NodeWS.layerWebSocketConstructor),
  ));
  const client = yield* RpcClient.make(WsRpcGroup).pipe(Effect.provideContext(protocol));
  if (!priorRunId) yield* client["orchestration.launchThread"]({
    commandId: randomUUID(), threadId, projectId, title: "Sobol A1 native turn",
    modelSelection: { instanceId: providerInstance, model: (realInference ? "sobol-local/" : "sobol-fixture/") + selectedModel },
    runtimeMode: "full-access", interactionMode: "default", workspaceStrategy: { type: "root" },
  });
  if (readyDirectory) {
    const counterpart = { "sobol-source":"sobol-alternative","sobol-alternative":"sobol-source", "keeper-left":"keeper-right", "keeper-right":"keeper-left" }[providerInstance];
    if (!counterpart) throw new Error("unknown branch launch participant");
    yield* Effect.promise(() => writeFile(join(readyDirectory,providerInstance+".ready"),"ready",{ flag:"wx" }));
    for (let n=0; n<400; n++) {
      const ready = yield* Effect.promise(() => access(join(readyDirectory,counterpart+".ready")).then(()=>true,()=>false));
      if (ready) break;
      if (n===399) throw new Error("the second native thread did not reach launch");
      yield* Effect.sleep("50 millis");
    }
  }
  yield* client["orchestration.dispatchCommand"]({
    type: "message.dispatch", commandId: randomUUID(), threadId, messageId: randomUUID(),
    text: brief ?? "SOBOL_A1_FIXTURE: run the harmless negative-control check and report the result.",
    attachments: [], dispatchMode: { type: "queue_after_active" },
    createdBy: "user", creationSource: "server",
  });
  for (let poll = 0; poll < (realInference ? 1800 : 240); poll++) {
    const projection = yield* client["orchestration.getThreadProjection"]({ threadId });
    if (projection.runs.length) {
      const run = projection.runs.at(-1);
      if (run.id === priorRunId) { yield* Effect.sleep("200 millis"); continue; }
      if (run.status === "completed") {
        if (!realInference && !JSON.stringify(projection).includes(priorRunId ? "SOBOL_RESUME_COMPLETE" : "SOBOL_NATIVE_OK")) {
          throw new Error("completed T3 projection lacks the fixture's reply");
        }
        yield* Effect.promise(() => writeFile(output, JSON.stringify({ threadId, runId: run.id })));
        return;
      }
      if (["failed", "cancelled", "interrupted"].includes(run.status)) {
        const items = JSON.parse(JSON.stringify(projection));
        function failure(node) {
          if (!node || typeof node !== "object") return undefined;
          if (node.failure?.message) return node.failure.message;
          for (const value of Object.values(node)) {
            const result = failure(value);
            if (result) return result;
          }
        }
        throw new Error("T3 run ended with " + run.status + ": " + (failure(items) ?? "no provider error"));
      }
    }
    yield* Effect.sleep("500 millis");
  }
  throw new Error("T3 native turn timed out");
})));

