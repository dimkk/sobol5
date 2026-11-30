// Read-only admission of a reviewed Git home into one physical OpenCode request.
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { isAbsolute } from "node:path";
import { offlineGitEnv } from "./orgRestoreObjects.ts";
import {
  canonical,
  detachedHome,
  historicalOrgGraph,
  instanceId,
  type OrgQuery,
  type OrgRow,
} from "./orgTime.ts";
import { digest, isRecord, readPrivateRecord } from "./intent.ts";

function requireHome<T>(condition: T): asserts condition {
  if (!condition) throw new Error("home_delivery_unavailable");
}

export function* orderHome(
  branch: string,
  key: string,
  physicalOrder: string,
  model: string,
  provider: string,
  generation: number,
  grant: unknown,
): Generator<OrgQuery, Record<string, unknown> | undefined, OrgRow[]> {
  const graph = yield* historicalOrgGraph(branch);
  const order = graph.nodes.get(key);
  requireHome(
    order?.kind === "order" &&
      physicalOrder === instanceId(graph.namespace, key),
  );
  const path: NonNullable<typeof order>[] = [];
  let item: typeof order | undefined = order;
  while (item) {
    requireHome(!path.includes(item));
    path.push(item);
    item = item.parent === null ? undefined : graph.nodes.get(item.parent);
  }
  const liveOwner = path.find((e) => e.kind === "matryoshka");
  const frozen = liveOwner ? undefined : detachedHome(graph.nodes, order);
  const owner =
    liveOwner ??
    (frozen && {
      key: frozen.key,
      origin: frozen.ownerOrigin,
      refs: [frozen.ref],
    });
  const references = owner?.refs.filter((r) => r.kind === "home") ?? [];
  if (references.length === 0) {
    requireHome(
      grant === undefined &&
        !path.some((e) => e.refs.some((r) => r.kind === "home")),
    );
    if (path.some((e) => e.links.some((l) => l.rel === "external-parent"))) {
      return {
        format: "sobol.detached-order-context.v1",
        branch,
        order: physicalOrder,
        origin: order.origin,
        state: order.state ?? null,
      };
    }
    return;
  }
  requireHome(
    owner &&
      references.length === 1 &&
      isRecord(grant) &&
      grant.format === "sobol.home-delivery.v1" &&
      grant.order === physicalOrder &&
      grant.provider === provider &&
      grant.generation === generation &&
      grant.owner === owner.key &&
      isRecord(grant.context),
  );
  const scope = [physicalOrder, provider, generation];
  const ref = "refs/sobol/home-deliveries/" + digest(canonical(scope));
  const gitDir = process.env.SOBOL_ORG_GIT_DIR;
  requireHome(gitDir && isAbsolute(gitDir));
  const retained = execFileSync(
    "git",
    ["--git-dir", gitDir, "cat-file", "blob", ref],
    {
      env: offlineGitEnv(),
      encoding: "utf8",
      timeout: 2000,
      maxBuffer: 4096,
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  requireHome(
    retained ===
      canonical({
        format: "sobol.home-selection.v1",
        scope,
        selection: digest(canonical(grant)),
      }),
  );
  const c = grant.context;
  const fields = [
    "format",
    "branch",
    "revision",
    "instance",
    "origin",
    "home",
    "definition",
    "model",
    "location",
    "policySha256",
    "obligations",
    "totalObligations",
    "obligationsSha256",
    "materials",
  ];
  requireHome(
    Object.keys(c).length === fields.length &&
      fields.every((field) => Object.hasOwn(c, field)) &&
      isRecord(c.definition) &&
      Object.keys(c.definition).length === 2 &&
      typeof c.definition.id === "string" &&
      typeof c.definition.oid === "string" &&
      /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(c.definition.oid),
  );

  requireHome(
    c.format === "sobol.home-context.v1" &&
      c.branch === branch &&
      Number.isSafeInteger(c.revision) &&
      Number(c.revision) <= graph.at &&
      c.home === references[0]?.oid &&
      c.instance ===
        (frozen?.ownerInstance ?? instanceId(graph.namespace, owner.key)) &&
      c.origin === owner.origin &&
      c.model === model &&
      c.location === "local" &&
      Array.isArray(c.materials) &&
      c.materials.length <= 16,
  );
  const oid = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
  for (const material of c.materials) {
    requireHome(
      isRecord(material) &&
        Object.keys(material).every((k) =>
          ["id", "kind", "oid", "decision", "source", "use", "text"].includes(
            k,
          ),
        ) &&
        typeof material.text === "string" &&
        typeof material.oid === "string" &&
        oid.test(material.oid) &&
        typeof material.decision === "string" &&
        oid.test(material.decision),
    );
    const bytes = Buffer.from(material.text, "utf8");
    const actual = createHash(material.oid.length === 40 ? "sha1" : "sha256")
      .update("blob " + bytes.length + "\0")
      .update(bytes)
      .digest("hex");
    requireHome(actual === material.oid);
  }
  const policy = readPrivateRecord(process.env.SOBOL_HOME_ROUTE_POLICY);
  requireHome(
    isRecord(policy) &&
      policy.format === "sobol.home-policy.v1" &&
      digest(canonical(policy)) === c.policySha256 &&
      isRecord(policy.routes) &&
      isRecord(policy.routes[model]) &&
      policy.routes[model].location === c.location,
  );
  const duties = [];
  for (const e of graph.nodes.values()) {
    if (
      !["order", "obligation"].includes(e.kind) ||
      ["accepted", "completed", "cancelled"].includes(e.state ?? "")
    )
      continue;
    if (e.kind === "order" && e.key !== order.key) continue;
    if (e.kind === "obligation") {
      let ancestor = e.parent === null ? undefined : graph.nodes.get(e.parent);
      while (
        ancestor &&
        ancestor.kind !== "order" &&
        ancestor.kind !== "matryoshka"
      ) {
        ancestor =
          ancestor.parent === null
            ? undefined
            : graph.nodes.get(ancestor.parent);
      }
      if (ancestor?.key !== order.key && ancestor?.key !== owner.key) continue;
    }
    duties.push({
      key: e.key,
      id: instanceId(graph.namespace, e.key),
      origin: e.origin,
      state: e.state ?? null,
    });
  }
  duties.sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  requireHome(
    c.totalObligations === duties.length &&
      c.obligationsSha256 === digest(canonical(duties)) &&
      canonical(c.obligations) === canonical(duties.slice(0, 8)),
  );
  return frozen ? { ...c, sourceOwnerAtCheckpoint: true } : c;
}
