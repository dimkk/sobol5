import { providerGrant } from "@t3tools/shared/sobolLaunchGrant";
import { installOfficeCatalog } from "./sobolOfficeConnection.ts";
import { join } from "node:path";

/** Isolated compatibility adapter for previously qualified engineering profiles. */
export function engineeringServerEnvironment(child:NodeJS.ProcessEnv,instanceId?:string):NodeJS.ProcessEnv {
  child.OPENCODE_DISABLE_MODELS_FETCH = "1";
  child.OPENCODE_DISABLE_AUTOUPDATE = "1";
  child.OPENCODE_DISABLE_FFF = "1";
  if (process.env.SOBOL_ORG_GRANTS_DIR !== undefined) {
    if (!instanceId) throw new Error("missing native provider instance");
    const grant = providerGrant(instanceId)!;
    const config = JSON.parse(process.env.OPENCODE_CONFIG_CONTENT ?? "{}");
    const provider = grant.provider;
    const entry = config?.providers?.[provider];
    const local = provider === "sobol-local";
    const model = local ? entry?.models?.[grant.model] : entry?.models?.[grant.model] ?? entry?.models?.inert ?? entry?.models?.["inert-alt"];
    if (!model || !entry.settings || typeof entry.settings !== "object" ||
        (local && (model.modelID !== grant.model || (model.package ?? entry.package) !== "@opencode/ai/providers/openai-compatible")))
      throw new Error("missing scoped native model configuration");
    config.model = provider + "/" + grant.model;
    config.providers = { [provider]: {...entry, settings:{...entry.settings,baseURL:grant.fixtureUrl.slice(0,-"/chat/completions".length)},
      models:{[grant.model]:{...model,modelID:grant.model}}} };
    child.HOME = grant.runtimeHome;
    for (const [name, part] of [["XDG_CONFIG_HOME","config"],["XDG_DATA_HOME","data"],["XDG_CACHE_HOME","cache"],["XDG_STATE_HOME","state"]])
      child[name!] = join(grant.runtimeHome, part!);
    if (local && process.env.SOBOL_LOCAL_MODEL === "qwen3-vl-2b-instruct-q4km") {
      child.SOBOL_LOCAL_MODEL = process.env.SOBOL_LOCAL_MODEL;
      if (process.env.SOBOL_SCOPED_LINE_EDIT === "1") child.SOBOL_SCOPED_LINE_EDIT = "1";
      if (process.env.SOBOL_LOCAL_MODEL_WITNESS) child.SOBOL_LOCAL_MODEL_WITNESS = process.env.SOBOL_LOCAL_MODEL_WITNESS;
    }
    child.SOBOL_T3_ADMIT_URL = process.env.SOBOL_T3_ADMIT_URL;
    child.SOBOL_WORKER_CLI = process.env.SOBOL_WORKER_CLI;
    child.SOBOL_WORKER_TOKEN = grant.token;
    child.SOBOL_WORK_ORDER_ID = grant.order;
    if (grant.intent.officeMcp === true) {
      installOfficeCatalog(grant.runtimeHome);
      child.SOBOL_OFFICE_HOME = grant.runtimeHome;
      child.SOBOL_PROVIDER_INSTANCE_ID = instanceId;
    }
    child.SOBOL_GENERATION = String(grant.generation);
    child.OPENCODE_CONFIG_CONTENT = JSON.stringify(config);
    if (grant.intent.planEnabled === true) child.SOBOL_PLAN_PROFILE = "1";
    if (grant.intent.planEnabled === true && grant.intent.completionEnabled === true) child.SOBOL_COMPLETION_PROFILE = "1";
    return child;
  }
  for (const key of ["SOBOL_LOCAL_MODEL", "SOBOL_LOCAL_MODEL_WITNESS", "SOBOL_SCOPED_LINE_EDIT", "SOBOL_T3_ADMIT_URL", "SOBOL_WORKER_TOKEN", "SOBOL_WORK_ORDER_ID", "SOBOL_GENERATION",
    "SOBOL_WORKER_CLI", "OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT"]) {
    if (process.env[key] !== undefined) child[key] = process.env[key];
  }
  child.OPENCODE_CONFIG_CONTENT ??= "{}";
  if (process.env.SOBOL_PLAN_PROFILE === "1") child.SOBOL_PLAN_PROFILE = "1";
  if (process.env.SOBOL_PLAN_PROFILE === "1" && process.env.SOBOL_COMPLETION_PROFILE === "1") child.SOBOL_COMPLETION_PROFILE = "1";
  return child;
}
