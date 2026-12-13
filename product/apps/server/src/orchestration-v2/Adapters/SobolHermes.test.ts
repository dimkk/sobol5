// @effect-diagnostics nodeBuiltinImport:off
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import { EnvironmentId, ProviderInstanceId, ProviderSessionId, ThreadId } from "@t3tools/contracts";
import { resolveSelfInvocation } from "@t3tools/shared/nodeRuntime";
import { makeAcpRegistryAdapterV2 } from "@t3tools/provider-acp-registry/testing";
import { AcpRegistrySettings } from "@t3tools/provider-acp-registry/settings";
import * as Catalog from "@t3tools/provider-acp-registry/server/AcpRegistrySupport";
import * as IdAllocator from "@t3tools/provider-core/server/IdAllocator";
import * as Mcp from "@t3tools/provider-core/server/McpProviderSessions";
import * as Provider from "@t3tools/provider-core/server/ProviderAdapter";
import * as TestHost from "@t3tools/provider-testing/TestProviderHost";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Schema from "effect/Schema";
import * as Queue from "effect/Queue";
import * as Stream from "effect/Stream";
import * as HttpClient from "effect/http/HttpClient";
import * as Settings from "../../serverSettings.ts";
import { makeTurnInput } from "./AcpAdapterV2.testkit.ts";

const dependencies = Layer.mergeAll(
  NodeServices.layer, NodeCrypto.layer, IdAllocator.layer, Mcp.layer, Settings.layerTest(),
  TestHost.layer().pipe(Layer.provide(NodeServices.layer)),
  Layer.succeed(HttpClient.HttpClient, HttpClient.make(() => Effect.die("No external catalog"))),
);
const layers = Catalog.layerFromHost.pipe(Layer.provideMerge(dependencies));

// Opt in via platform/greenfield/hermes/qualify_runtime.py --t3. No host model is used.
const root = process.env.SOBOL_HERMES_ROOT;
const targetInstance = process.env.SOBOL_TEST_HERMES_INSTANCE ?? "sobol-hermes";
const targetThread = process.env.SOBOL_TEST_THREAD ?? "managed-hermes";
const authority = process.env.SOBOL_TEST_HERMES_AUTHORITY;
it.live.skipIf(!root || !authority)(
  "spawns pinned Hermes via T3 ACP, receives Office results and accounts for physical requests",
  () => Effect.gen(function* () {
    if (!authority || !root) return;
    const installed = JSON.parse(readFileSync(join(root, "t3-provider.json"), "utf8"));
    const bytes = readFileSync(join(root, "profile.json"));
    const profile = JSON.parse(bytes.toString("utf8"));
    const config = installed.providerInstances["sobol-hermes"].config;
    const instanceId = ProviderInstanceId.make(targetInstance);
    const release = JSON.parse(readFileSync(join(root, "release.json"), "utf8"));
    const base = createHash("sha256").update(bytes).digest("hex");
    let digest = base;
    if (instanceId !== "sobol-hermes") {
      Object.assign(profile, release.profiles[0]);
      digest = createHash("sha256").update(JSON.stringify([base, profile.model, profile.effort])).digest("hex");
      assert.equal(instanceId, "sobol-hermes-" + digest.slice(0, 16));
      config.commandArgs.push(instanceId);
      config.customModels = [profile.model];
    }
    const settings = yield* Schema.decodeUnknownEffect(AcpRegistrySettings)(config);
    const threadId = ThreadId.make(targetThread);
    const sessions = yield* Mcp.McpProviderSessions;
    const token = "Bearer " + "X".repeat(43);
    yield* sessions.set({environmentId: EnvironmentId.make("isolated"), threadId,
      providerSessionId: "credential", providerInstanceId: instanceId, authorizationHeader: token,
      nativeAdmissionEndpoint: authority, endpoint: new URL("/mcp", authority).href, browserToolsAvailable: false});
    const adapter = yield* makeAcpRegistryAdapterV2({
      instanceId, selfInvocation: yield* resolveSelfInvocation(), settings, environment: {},
    });
    const options = [
      { id: "effort", value: String(profile.effort) },
      { id: "sobolProfileDigest", value: digest },
      { id: "sobolShimDigest", value: String(release.shim) },
    ];
    const modelSelection = { instanceId, model: String(profile.model), options };
    const runtimePolicy = Provider.ProviderAdapterV2RuntimePolicy.make({
      runtimeMode: "approval-required", interactionMode: "default", cwd: process.cwd(),
    });
    const runtime = yield* adapter.openSession({ threadId, providerSessionId: ProviderSessionId.make("hermes"),
      modelSelection, runtimePolicy });
    assert.isTrue(runtime.supportsSobolPhysicalAdmission);
    const events = yield* Queue.unbounded<Provider.ProviderAdapterV2Event>();
    yield* runtime.events.pipe(Stream.runForEach(event => Queue.offer(events, event)), Effect.forkScoped);
    const providerThread = yield* runtime.ensureThread({threadId, modelSelection, runtimePolicy});
    const turn = makeTurnInput({threadId, instanceId, providerThread, runtimePolicy, modelSelection, now: yield* DateTime.now});
    assert.isTrue(yield* Effect.isFailure(runtime.startTurn(turn)));
    const bearer = "a".repeat(64);
    const sobolPhysicalGrant = { bearer, workOrderId: "order", generation: 2, managedWorkPlan: true } as const;
    for (const invalid of [
      [],
      options.map(o => o.id === "effort" ? { ...o, value: profile.effort === "high" ? "low" : "high" } : o),
      options.map(o => o.id === "sobolProfileDigest" ? { ...o, value: "0".repeat(64) } : o),
      options.slice(0, 2),
      options.map(o => o.id === "sobolShimDigest" ? { ...o, value: "0".repeat(64) } : o),
      options.map(o => o.id === "sobolProfileDigest" ? { ...o, value: digest === base ? "1".repeat(64) : base } : o),
      [...options, ...options],
    ]) {
      assert.isTrue(yield* Effect.isFailure(runtime.startTurn({
        ...turn, sobolPhysicalGrant, modelSelection: { ...modelSelection, options: invalid },
      })));
    }
    yield* runtime.startTurn({ ...turn, sobolPhysicalGrant });
    const seen: Provider.ProviderAdapterV2Event[] = [];
    while (true) {
      const event = yield* Queue.take(events);
      seen.push(event);
      if (event.type === "turn.terminal") {
        assert.equal(event.status, "completed", JSON.stringify(event.failure));
        break;
      }
    }
    const finishedTools = seen.flatMap(event => {
      if (event.type !== "turn_item.updated" || event.turnItem.type !== "dynamic_tool") return [];
      const item = event.turnItem;
      if (item.status === "pending") return [];
      if (item.status === "failed") assert.include(JSON.stringify(item), "tool_forbidden");
      return [[item.toolName, item.status]];
    });
    assert.deepEqual(finishedTools.slice(0, 4), [
      ["record_work_plan", "completed"],
      ["read_workspace", "completed"],
      ["write_result", "failed"],
      ["write_result", "completed"],
    ]);
    const emitted = JSON.stringify(seen);
    assert.include(emitted, "verified response");
    assert.notInclude(emitted, token);
    assert.notInclude(emitted, bearer);
  }).pipe(Effect.provide(layers)), 90_000);
