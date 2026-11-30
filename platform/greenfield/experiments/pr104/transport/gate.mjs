const digest = value => typeof value === 'string' && /^[a-f\d]{64}$/.test(value)
const label = value => typeof value === 'string' && value.trim().length > 0
const limit = value => Number.isSafeInteger(value) && value > 0
const fields = {
  taskBodySha256:digest, actualModelId:label, reasoningEffort:label, protocol:label,
  accountClass:label, quotaBasis:label, budget:limit, inputLimit:limit, outputLimit:limit,
  wallSeconds:limit, samplingFingerprint:digest, evaluatorRubricSha256:digest,
}

// Matching known preconditions cannot by itself establish a product result or authorize a run.
export function classify(rows) {
  const reasons = []
  if (rows.map(row => row.arm).sort().join(',') !== 'A,B,C') reasons.push('missing-or-duplicate-arm')
  if (rows.some(row => row.fixture !== false)) reasons.push('fixture-or-unverified-production')
  for (const [field, verified] of Object.entries(fields)) {
    const values = rows.map(row => row[field])
    if (!values.length || !values.every(verified)) reasons.push('unverified:'+field)
    else if (new Set(values).size !== 1) reasons.push('mismatch:'+field)
  }
  // Evidence differs per arm. Requiring the same hash here would collapse independent evidence.
  for (const field of ['providerVisionReceipt','providerUsageReceipt','frozenEvaluationReceipt']) {
    if (rows.some(row => !digest(row[field]))) reasons.push('missing-receipt:'+field)
  }
  return {status:reasons.length ? 'DESCRIPTIVE_ONLY' : 'MATCHED_DECLARED_PRECONDITIONS', reasons}
}
