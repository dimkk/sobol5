import { rows, type Program } from "./officeAuthority.ts";
import { validAmount } from "./officeBudget.ts";
import { observeNativeOrder } from "./officeOrderHistory.ts";

/** Interrupted provider turns can lack their aggregate report after a native form is cancelled.
 * The admitted per-request ledger is authoritative only when the same worker's complete
 * set of priced requests already has a bounded settlement for every original reservation. */
export function* interruptedPhysicalTokens(thread:string):Program<number|null> {
  // An ordinary or historical settlement must never require optional native
  // projections. Only an interrupted run and attempt can use this fallback.
  const [nativeSchema]=yield* rows(`SELECT COUNT(*) AS n FROM sqlite_schema WHERE type='table' AND name IN
    ('sobol_control_native_orders','orchestration_v2_projection_runs','orchestration_v2_projection_run_attempts')`);
  if (nativeSchema?.n!==3) return null;
  const [terminal]=yield* rows(`SELECT 1 FROM sobol_control_native_orders j
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
    JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run AND t.thread_id=j.thread
    WHERE j.thread=? AND j.settled=0 AND r.status IN ('interrupted','cancelled') AND t.status IN ('interrupted','cancelled')`,thread);
  if (!terminal) return null;
  const [schema]=yield* rows(`SELECT COUNT(*) AS n FROM sqlite_schema WHERE type='table' AND name IN
    ('sobol_control_native_grants','sobol_control_native_physical','sobol_control_native_prices','sobol_control_charge_evidence',
     'sobol_control_activations','sobol_control_charges','orchestration_v2_projection_provider_turns')`);
  if (schema?.n!==7) return null;
  const [job]=yield* rows(`SELECT j.attempt,j.native_session,j.order_id,j.order_key,j.model,j.model_id,a.branch,a.generation+1 AS generation
    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
    JOIN sobol_control_native_grants g ON g.thread=j.thread AND g.turn_attempt=j.attempt
    WHERE j.thread=? AND j.settled=0 AND j.usage_problem IS NULL
      AND NOT EXISTS (SELECT 1 FROM orchestration_v2_projection_provider_turns v
        WHERE v.thread_id=j.thread AND v.run_attempt_id=j.attempt
          AND json_extract(v.payload_json,'$.turnTokenUsage') IS NOT NULL
          AND COALESCE(json_extract(v.payload_json,'$.turnTokenUsage.usageStatus'),'invalid') NOT IN ('partial','unavailable'))
      AND NOT EXISTS (SELECT 1 FROM sobol_control_charges c WHERE c.attempt=j.attempt)
      AND NOT EXISTS (SELECT 1 FROM sobol_control_charges c LEFT JOIN sobol_control_charge_evidence e
        ON e.attempt=c.attempt AND e.action='reserve' LEFT JOIN sobol_control_native_physical p ON p.attempt=c.attempt
        WHERE c.settlement IS NULL AND c.branch=a.branch AND (e.work=j.order_key OR e.work IS NULL) AND p.attempt IS NULL)`,thread);
  if (!job) return null;
  const physical=yield* rows(`SELECT p.work_order_id,p.generation,p.session_id,p.model,p.max_input,p.max_output,p.max_wall,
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
  let total=0;
  for (const entry of physical) {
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
    total+=input+output;
    if (!Number.isSafeInteger(total)) return null;
  }
  return total;
}

export function* finishMeasuredInterruption(thread:string):Program<boolean> {
  const tokens=yield* interruptedPhysicalTokens(thread);
  if (tokens===null) return false;
  yield* observeNativeOrder(thread,"paused",tokens);
  yield* rows("UPDATE sobol_control_native_orders SET settled=1 WHERE thread=? AND settled=0",thread);
  return true;
}
