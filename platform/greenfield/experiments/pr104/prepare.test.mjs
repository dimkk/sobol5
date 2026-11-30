import test from 'node:test'
import { summarizeCharges } from './ledger.mjs'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { emptyReceipt, makeCommonBrief, readProtocol } from './prepare.mjs'

test('freezes original pins and an identical verified empty start for one triple', () => {
  const { manifest } = readProtocol()
  assert.deepEqual(Object.keys(manifest.arms), ['A', 'B', 'C'])
  assert.equal(manifest.pins['stackblitz-labs/bolt.diy'], '72db5ce846faee4a8b66e68f471635367602a77d')
  assert.equal(manifest.pins['pingdotgg/t3code'], 'c16ad0ce179d46c0ae335e6547e81d1cc3522fda')
  assert.equal(manifest.pins['anomalyco/opencode'], '7badd5f1ff817201dc1f46e6fe59b90d72dea32b')
  assert.equal(manifest.initialConditions.initialGitTreeSha1, '4b825dc642cb6eb9a060e54bf8d69288fbee4904')
  assert.equal(manifest.initialConditions.pilotTriples, 1)
  assert.equal(manifest.commonBrief.taskBodySha256, 'a1de9d4542a50c9f4e429507fee835628077844ee79ce2e078076d107b11aaa6')
})

test('keeps B native and C on one planning and continuation owner', () => {
  const { arms } = readProtocol().manifest
  assert.equal(arms.A.agent, 'Agent Mode')
  assert.equal(arms.A.sobolProductionExtension, false)
  assert.equal(arms.B.runtime, arms.C.runtime)
  assert.equal(arms.B.tools, arms.C.tools)
  assert.equal(arms.B.nativeGoal, true)
  assert.equal(arms.B.experimentalTodo, true)
  assert.equal(arms.B.sobolProductionExtension, false)
  assert.equal(arms.C.nativeGoal, false)
  assert.equal(arms.C.experimentalTodo, false)
  assert.equal(arms.C.sobolProductionExtension, true)
})

test('rejects changed original text and any execution flag', () => {
  assert.throws(() => makeCommonBrief(Buffer.from('changed'), readProtocol().manifest), /SHA-256 mismatch/)
  const cli = fileURLToPath(new URL('./prepare.mjs', import.meta.url))
  const result = spawnSync(process.execPath, [cli, '--run'], { encoding: 'utf8' })
  assert.equal(result.status, 1)
  assert.equal(result.stdout, '')
  assert.match(result.stderr, /Usage:/)
})

test('records missing provider evidence and unused budget as unknown', () => {
  const { manifest, rubric } = readProtocol()
  assert.equal(manifest.paidExecutionAuthorized, false)
  for (const field of ['sharedBudget', 'priceOrQuotaBasis', 'actualModelId', 'reasoningEffort',
    'protocol', 'providerVisionReceipt', 'A2AcceptanceReceipt']) {
    assert.equal(manifest.initialConditions[field], null)
  }
  assert.equal(manifest.accounting.chargeInternalReviewToArm, true)
  assert.equal(manifest.accounting.includeExternalAcceptanceInTotalCost, true)
  const receipt = emptyReceipt(rubric)
  assert.equal(receipt.artifactSha256, null)
  assert.deepEqual(receipt.physicalAttempts, [])
  assert.equal(receipt.actualCost, null)
  for (const item of Object.values(receipt.product)) assert.equal(item.status, 'NOT_EXERCISED')
})

test('charges retries as distinct attempts and includes external acceptance', () => {
  const make = (id, phase, charge) => ({
    logicalRequestId: phase === 'producer' ? 'request-1' : 'review-1',
    physicalAttemptId: id, phase, charge, unit: 'quota-units',
  })
  const attempts = [make('first', 'producer', 3), make('retry', 'producer', 4),
    make('review', 'externalAcceptance', 2)]
  assert.deepEqual(summarizeCharges(attempts, 1), {
    physicalAttempts: 3, unit: 'quota-units', producerCharge: 7, externalAcceptanceCharge: 2,
    totalCharge: 9, chargePerAccepted: 9,
  })
  assert.equal(summarizeCharges(attempts, 0).chargePerAccepted, null)
  assert.throws(() => summarizeCharges([...attempts, attempts[0]], 1), /duplicate/)
  assert.equal(summarizeCharges([...attempts, make('unknown', 'producer', null)], 1).totalCharge, null)
  assert.equal(summarizeCharges([...attempts, { ...make('other', 'producer', 4), unit: 'USD-micro' }], 1).totalCharge, null)
  assert.equal(summarizeCharges([], 0).totalCharge, null)
})

test('a local synthetic prompt follows the complete original-to-neutral transformation', () => {
  const source = Buffer.from("Make a red square. Return the complete project as a native Bolt artifact with all file actions.\n")
  const fixture = {
    source: { sha256: 'ddce373f898eda9d248d81b7e2bbc9ba21207a412abc51e081c754f2fd59707a' },
    commonBrief: {
      taskBodySha256: '0bef7a38567653b130f349b29ec7015dc3866e0ae25356007de8e1c9fac79999',
      documentSha256: '1c60e7eb1ed9b019a7a34d2253b62b19bd579e28fb65285d2511fae4f49099e9',
    },
  }
  const body = makeCommonBrief(source, fixture)
  assert.ok(body.startsWith('Make a red square. Deliver the complete project'))
  assert.ok(body.endsWith('Report any remaining limitations accurately.\n'))
})
