import { hostFenceReason } from "./officeHostGuard.ts";
import { rows, type Program } from "./officeAuthority.ts";
import { validAmount } from "./officeBudget.ts";
import { observeNativeOrder } from "./officeOrderHistory.ts";

export function tokenCount(value:unknown):value is number {
  return typeof value==="number" && Number.isSafeInteger(value) && value>=0;
}

function partialModelTokens(payload:unknown,failedModel?:string):{input:number;output:number}|null {
  if (typeof payload!=="string") return null;
  try {
    const report=JSON.parse(payload);
    if (!report || typeof report!=="object" || Array.isArray(report)) return null;
    const usage=report.turnTokenUsage;
    if (failedModel!==undefined && (usage?.usageStatus!=="partial" || usage.hasSubagents!==false ||
        usage.localCommand===true || usage.otherUsage!==undefined || !tokenCount(usage.inputTokens) ||
        !tokenCount(usage.outputTokens) || !Array.isArray(usage.models) || usage.models.length!==1 ||
        usage.models[0]!==failedModel)) return null;
    if (usage===undefined) return {input:0,output:0};
    if (!usage || usage.usageScope!=="main_agent" || typeof usage.hasSubagents!=="boolean" ||
        !["partial","unavailable"].includes(usage.usageStatus) ||
        (usage.localCommand!==undefined && typeof usage.localCommand!=="boolean")) return null;
    const {inputTokens,outputTokens,cacheCreationTokens,cachedInputTokens,reasoningTokens,otherUsage}=usage;
    for (const count of [inputTokens,outputTokens,cacheCreationTokens,cachedInputTokens,reasoningTokens]) {
      if (count!==undefined && !tokenCount(count)) return null;
    }
    if (otherUsage!==undefined && (!otherUsage || !tokenCount(otherUsage.inputTokens) ||
        !tokenCount(otherUsage.outputTokens))) return null;
    // Local command counters describe its result. Separately reported provider
    // work still represents physical model requests, including subagents.
    if (usage.localCommand) return {input:otherUsage?.inputTokens??0,output:otherUsage?.outputTokens??0};
    const cache=(cacheCreationTokens??0)+(cachedInputTokens??0);
    const reasoning=reasoningTokens??0;
    if ((inputTokens!==undefined && inputTokens<cache) ||
        (outputTokens!==undefined && outputTokens<reasoning)) return null;
    return {input:(inputTokens??cache)+(otherUsage?.inputTokens??0),
      output:(outputTokens??reasoning)+(otherUsage?.outputTokens??0)};
  } catch { return null; }
}

/** Interrupted provider turns can lack their aggregate report after a native form is cancelled.
 * The admitted per-request ledger is authoritative only when the same worker's complete
 * set of priced requests already has a bounded settlement for every original reservation. */
export function* interruptedPhysicalTokens(thread:string,state:"paused"|"failed"="paused"):Program<number|null> {
  // An ordinary or historical settlement must never require optional native
  // projections. Failed OpenCode admissions also require the native error item
  // on the exact failed turn. Text alone never suffices to account for a charge.
  const failed=state==="failed";
  const [nativeSchema]=yield* rows(`SELECT COUNT(*) AS n FROM sqlite_schema WHERE type='table' AND name IN
    ('sobol_control_native_orders','orchestration_v2_projection_runs','orchestration_v2_projection_run_attempts')`);
  if (nativeSchema?.n!==3) return null;
  const [terminal]=yield* rows(`SELECT r.status AS run,t.status AS attempt FROM sobol_control_native_orders j
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
    JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run AND t.thread_id=j.thread
    WHERE j.thread=? AND j.settled=0`,thread);
  if (!terminal) return null;
  if (failed) {
    if (terminal.run!=="failed" || terminal.attempt!=="failed" ||
        !(yield* rows("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='orchestration_v2_projection_turn_items'")).length) return null;
  } else if (![terminal.run,terminal.attempt].every(s=>s==="interrupted"||s==="cancelled")) return null;
  const [schema]=yield* rows(`SELECT COUNT(*) AS n FROM sqlite_schema WHERE type='table' AND name IN
    ('sobol_control_native_grants','sobol_control_native_physical','sobol_control_native_prices','sobol_control_charge_evidence',
     'sobol_control_activations','sobol_control_charges','orchestration_v2_projection_provider_turns')`);
  if (schema?.n!==7) return null;
  const [job]=yield* rows(`SELECT j.attempt,j.native_session,j.order_id,j.order_key,j.model,j.model_id,a.branch,a.generation+1 AS generation
    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
    JOIN sobol_control_native_grants g ON g.thread=j.thread AND g.turn_attempt=j.attempt
    WHERE j.thread=? AND j.settled=0 AND j.usage_problem IS NULL
      AND NOT EXISTS (SELECT 1 FROM sobol_control_charges c WHERE c.attempt=j.attempt)
      AND NOT EXISTS (SELECT 1 FROM sobol_control_charges c LEFT JOIN sobol_control_charge_evidence e
        ON e.attempt=c.attempt AND e.action='reserve' LEFT JOIN sobol_control_native_physical p ON p.attempt=c.attempt
        WHERE c.settlement IS NULL AND c.branch=a.branch AND (e.work=j.order_key OR e.work IS NULL) AND p.attempt IS NULL)`,thread);
  if (!job) return null;
  if (failed) {
    if (yield* hostFenceReason(String(job.branch))) return null;
    const evidence=yield* rows(`SELECT i.payload_json FROM sobol_control_native_orders j
      JOIN orchestration_v2_projection_provider_turns t ON t.thread_id=j.thread
        AND t.run_attempt_id=j.attempt AND t.provider_thread_id=j.provider_thread
      JOIN orchestration_v2_projection_turn_items i ON i.thread_id=j.thread AND i.run_id=j.run
        AND i.provider_thread_id=j.provider_thread AND i.provider_turn_id=t.provider_turn_id
      WHERE j.thread=? AND j.instance='opencode' AND t.status='failed' AND i.type='error' AND i.status='failed'`,thread);
    if (evidence.length!==1) return null;
    try {
      const error=JSON.parse(String(evidence[0]!.payload_json)).failure;
      if (error?.class!=="provider_error" || error.message!=="Native model admission: reserve was refused") return null;
    } catch { return null; }
  }
  const physical=yield* rows(`SELECT p.kind,p.work_order_id,p.generation,p.session_id,p.model,p.max_input,p.max_output,p.max_wall,
      c.settlement,c.hold,c.branch,c.account,price.model_id,price.input_rate,price.output_rate,
      reserved.amount AS reserve_amount,settled.amount AS settled_amount
    FROM sobol_control_native_physical p LEFT JOIN sobol_control_charges c ON c.attempt=p.attempt
    LEFT JOIN sobol_control_native_prices price ON price.attempt=p.attempt
    LEFT JOIN sobol_control_charge_evidence reserved ON reserved.attempt=p.attempt AND reserved.action='reserve'
      AND reserved.branch=c.branch AND reserved.account=c.account AND reserved.work=?
    LEFT JOIN sobol_control_charge_evidence settled ON settled.attempt=p.attempt AND settled.action='settle'
      AND settled.branch=c.branch AND settled.account=c.account AND settled.work=?
    WHERE p.turn_attempt=?`,String(job.order_key),String(job.order_key),String(job.attempt));
  if (!physical.some(row=>row.session_id===job.native_session)) return null;
  let paidInput=0,paidOutput=0;
  for (const entry of physical) {
    if (failed && (entry.kind!=="primary" || entry.session_id!==job.native_session)) return null;
    if (entry.work_order_id!==job.order_id || entry.generation!==job.generation || entry.branch!==job.branch ||
        entry.model!==job.model || entry.model_id!==job.model_id || typeof entry.settlement!=="string" ||
        typeof entry.settled_amount!=="string" || typeof entry.hold!=="string" || entry.hold!==entry.reserve_amount) return null;
    let usage:unknown, hold:unknown, paid:unknown;
    try {
      usage=JSON.parse(entry.settlement);
      hold=JSON.parse(entry.hold);
      paid=JSON.parse(entry.settled_amount);
    } catch { return null; }
    if (!validAmount(hold) || !validAmount(paid)) return null;
    if (!Array.isArray(usage) || usage.length!==2) return null;
    const [input,output]=usage;
    if (!Number.isSafeInteger(input) || input<0 || input>Number(entry.max_input) ||
        !Number.isSafeInteger(output) || output<0 || output>Number(entry.max_output)) return null;
    const rates=[entry.input_rate,entry.output_rate];
    if (!rates.every(rate => typeof rate==="number" && Number.isSafeInteger(rate) && rate>=0)) return null;
    const cost=input*Number(entry.input_rate)+output*Number(entry.output_rate);
    const ceiling=Number(entry.max_input)*Number(entry.input_rate)+Number(entry.max_output)*Number(entry.output_rate);
    if (!Number.isSafeInteger(cost) || !Number.isSafeInteger(ceiling) ||
        (hold.money===null ? paid.money!==null :
          paid.money?.currency!==hold.money.currency || paid.money.minorUnits!==cost || hold.money.minorUnits!==ceiling) ||
        (hold.tokens===null ? paid.tokens!==null : paid.tokens!==input+output || hold.tokens!==Number(entry.max_input)+Number(entry.max_output)) ||
        (hold.wallTimeMs===null ? paid.wallTimeMs!==null :
          paid.wallTimeMs===null || paid.wallTimeMs>hold.wallTimeMs || hold.wallTimeMs!==entry.max_wall)) return null;
    paidInput+=input;
    paidOutput+=output;
    if (!Number.isSafeInteger(paidInput+paidOutput)) return null;
  }

  let remainingInput=paidInput,remainingOutput=paidOutput;
  // Terminal per-turn telemetry can arrive before or after the wallet settles. Its
  // partial model counters are lower bounds, including any separately reported work.
  const turns=yield* rows(`SELECT status,payload_json FROM orchestration_v2_projection_provider_turns
    WHERE thread_id=? AND run_attempt_id=?`,thread,String(job.attempt));
  if (!turns.length || (failed && (turns.length!==1 || turns[0]?.status!=="failed"))) return null;
  for (const turn of turns) {
    if (!["completed","cancelled","interrupted","failed"].includes(String(turn.status))) return null;
    const lowerBound=partialModelTokens(turn.payload_json,failed?String(job.model):undefined);
    if (!lowerBound) return null;
    remainingInput-=lowerBound.input;
    remainingOutput-=lowerBound.output;
    if (remainingInput<0 || remainingOutput<0) return null;
  }
  if (failed && (remainingInput!==0 || remainingOutput!==0)) return null;
  return paidInput+paidOutput;
}

export function* finishMeasuredInterruption(thread:string,state:"paused"|"failed"="paused"):Program<boolean> {
  const tokens=yield* interruptedPhysicalTokens(thread,state);
  if (tokens===null) return false;
  yield* observeNativeOrder(thread,state,tokens);
  yield* rows("UPDATE sobol_control_native_orders SET settled=1 WHERE thread=? AND settled=0",thread);
  return true;
}
