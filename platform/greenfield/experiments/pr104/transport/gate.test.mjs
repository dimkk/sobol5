import assert from 'node:assert/strict'
import test from 'node:test'
import { classify } from './gate.mjs'

const hash = 'd'.repeat(64)
const match = ['A','B','C'].map((arm, i) => ({
  arm, fixture:false, taskBodySha256:hash, actualModelId:'pinned-model', reasoningEffort:'low',
  protocol:'pinned-transport-v1', accountClass:'same-plan', quotaBasis:'same-price-version',
  budget:10, inputLimit:1000, outputLimit:32, wallSeconds:120,
  samplingFingerprint:hash, evaluatorRubricSha256:hash, providerVisionReceipt:hash,
  providerUsageReceipt:hash, frozenEvaluationReceipt:String(i).repeat(64),
}))
test('all matched, typed conditions are distinct from product acceptance', () => {
  assert.deepEqual(classify(match), {status:'MATCHED_DECLARED_PRECONDITIONS',reasons:[]})
})
test('missing, aliased and divergent trial conditions are descriptive', () => {
  for (const [key,invalid] of Object.entries({actualModelId:null, quotaBasis:'', accountClass:{},
    budget:0, reasoningEffort:false, samplingFingerprint:'unknown', providerVisionReceipt:null,
    frozenEvaluationReceipt:'present', protocol:'other', inputLimit:999, fixture:true, arm:'A'})) {
    assert.equal(classify([...match.slice(0,2),{...match[2],[key]:invalid}]).status,'DESCRIPTIVE_ONLY',key)
  }
  assert.equal(classify(match.map(row => ({...row,quotaBasis:null}))).status,'DESCRIPTIVE_ONLY')
})
