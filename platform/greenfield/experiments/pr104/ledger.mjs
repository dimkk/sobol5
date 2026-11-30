// Charge one completed measurement set in a common unit such as quota units or USD microunits.
export function summarizeCharges(attempts, acceptedArtifacts) {
  if (!Number.isSafeInteger(acceptedArtifacts) || acceptedArtifacts < 0) {
    throw new Error('Invalid accepted artifact count')
  }
  const ids = new Set()
  const units = new Set()
  const buckets = { producer: 0, externalAcceptance: 0 }
  let complete = true
  for (const attempt of attempts) {
    const { physicalAttemptId, logicalRequestId, phase, charge, unit } = attempt
    if (typeof physicalAttemptId !== 'string' || !physicalAttemptId.trim() ||
        typeof logicalRequestId !== 'string' || !logicalRequestId.trim() ||
        ids.has(physicalAttemptId)) {
      throw new Error('Missing or duplicate attempt identity')
    }
    ids.add(physicalAttemptId)
    if (!Object.hasOwn(buckets, phase)) throw new Error('Invalid charge phase')
    if (charge === null) {
      complete = false
      continue
    }
    if (!Number.isSafeInteger(charge) || charge < 0 || typeof unit !== 'string' || !unit.trim()) {
      throw new Error('Charge must be null or a nonnegative integer with a unit')
    }
    units.add(unit)
    buckets[phase] += charge
    if (!Number.isSafeInteger(buckets[phase])) throw new Error('Charge exceeds safe integer range')
  }
  const total = buckets.producer + buckets.externalAcceptance
  if (!Number.isSafeInteger(total)) throw new Error('Charge exceeds safe integer range')
  const comparable = attempts.length > 0 && complete && units.size === 1
  return {
    physicalAttempts: ids.size,
    unit: comparable ? [...units][0] : null,
    producerCharge: comparable ? buckets.producer : null,
    externalAcceptanceCharge: comparable ? buckets.externalAcceptance : null,
    totalCharge: comparable ? total : null,
    chargePerAccepted: comparable && acceptedArtifacts > 0 ? total / acceptedArtifacts : null,
  }
}
