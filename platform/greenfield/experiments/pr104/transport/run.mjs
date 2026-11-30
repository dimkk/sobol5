import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomBytes, randomUUID } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { makePacket, readProtocol, sha256 } from '../prepare.mjs'
import { summarizeCharges } from '../ledger.mjs'
import { receiver } from './receiver.mjs'
import { observe } from './observation.mjs'
import { classify } from './gate.mjs'

const paths = process.argv.slice(2).map(p => resolve(p))
if (paths.length !== 5) throw Error('Usage: node run.mjs ORIGINAL_BRIEF BOLT_CHECKOUT PATCHED_OPENCODE_CHECKOUT NPM_PREFIX CHROMIUM')
const [brief, boltDir, oc, deps, chromium] = paths
const git = (dir, ...args) => execFileSync('git', ['-C', dir, ...args], { encoding:'utf8' }).trim()
const lockURL = new URL('../../../candidate.lock.json', import.meta.url)
const {sources:{ opencode:source }} = JSON.parse(readFileSync(lockURL))
const {manifest} = readProtocol(), packet = makePacket(readFileSync(brief))
assert.equal(git(boltDir, 'rev-parse', 'HEAD'), manifest.pins['stackblitz-labs/bolt.diy'])
assert.equal(git(boltDir, 'status', '--porcelain'), '')
for (const dir of [boltDir,oc]) assert.equal(git(dir, 'ls-files', '--others'), '')
assert.equal(source.commit, manifest.pins['anomalyco/opencode'])
assert.equal(git(oc, 'write-tree'), source.patchedTree)
git(oc, 'diff', '--exit-code')
git(oc, 'diff', '--cached', '--exit-code', source.commit, '--', 'packages/ai', 'packages/schema')
assert.equal(sha256(readFileSync(join(oc, source.dependencyLock.path))), source.dependencyLock.sha256)
const require = createRequire(join(deps, 'package.json'))
const packages = {'esbuild':'0.28.2', 'effect':'4.1.0', 'playwright-core':'1.60.0',
  '@ai-sdk/openai':'4.0.121', '@ai-sdk/provider':'4.0.39', '@ai-sdk/provider-utils':'5.0.82',
  '@standard-schema/spec':'1.1.0', '@workflow/serde':'4.1.0', 'eventsource-parser':'3.1.1',
  'json-schema':'0.4.0', 'zod':'4.6.7'}
for (const [name, version] of Object.entries(packages)) {
  assert.equal(JSON.parse(readFileSync(join(deps, 'node_modules', name, 'package.json'))).version, version)
}
const tmp = mkdtempSync(join(tmpdir(), 'pr104-wire-'))
const build = join(tmp, 'adapters.mjs')
try {
  const harness = fileURLToPath(new URL('adapters.mjs', import.meta.url))
  const bundled = await require('esbuild').build({
    entryPoints:[harness], outfile:build, metafile:true,
    platform:'node', format:'esm', bundle:true, logLevel:'silent',
    nodePaths:[join(deps,'node_modules')], plugins:[{ name:'pinned-sources', setup(b) {
      b.onResolve({filter:/^bolt-source$/}, () => ({path:join(boltDir,'app/lib/modules/llm/base-provider.ts')}))
      b.onResolve({filter:/^@opencode\/schema$/}, () => ({path:join(oc,'packages/schema/src/index.ts')}))
      b.onResolve({filter:/^sobol-source$/}, () => ({path:join(oc,'packages/core/src/session/sobol-model-attempt.ts')}))
      b.onResolve({filter:/^oc-source\//}, a => ({path:join(oc,'packages/ai/src',a.path.slice(10)+'.ts')}))
      b.onResolve({filter:/^@opencode\/schema\//}, a => ({path:join(oc,'packages/schema/src',a.path.split('/').pop()+'.ts')}))
    }}],
  })
  const allowed = [[oc,'opencode'],[boltDir,'bolt'],[join(deps,'node_modules'),'npm']]
  const modules = Object.keys(bundled.metafile.inputs).map(name => {
    const path = resolve(name), root = allowed.find(([dir]) => path.startsWith(dir+'/'))
    assert.ok(path === harness || root, 'Unexpected module outside pinned sources')
    const id = root ? root[1] + path.slice(root[0].length) : 'adapter'
    return [id,sha256(readFileSync(path))]
  }).sort(([a],[b]) => a < b ? -1 : a > b ? 1 : 0)
  const adapters = await import(pathToFileURL(build))
  const {observation,png,browser} = await observe(require('playwright-core').chromium, chromium)
  const arms = []
  for (const arm of packet.order) {
    const token = randomBytes(32).toString('hex'), logicalID = randomUUID()
    const api = await receiver(arm, token)
    try {
      const request = { baseURL:api.origin+'/v1', task:packet.taskBody, observation, png, logicalID }
      if (arm === 'A') await adapters.bolt(request)
      else {
        if (arm === 'C') Object.assign(process.env, { SOBOL_WORKER_TOKEN:token, SOBOL_T3_ADMIT_URL:api.origin+'/api/sobol/v1/admit',
          SOBOL_WORK_ORDER_ID:'pr104-transport', SOBOL_GENERATION:'1' })
        await adapters.openCode(arm, request)
      }
      assert.deepEqual(api.errors, [])
      assert.equal(api.wires.length, 1)
      const [wire] = api.wires
      assert.deepEqual(wire.messages, [{role:'user', parts:[{type:'text', sha256:sha256(packet.taskBody)}]},
        {role:'user', parts:[{type:'text', sha256:sha256(observation)}, {type:'image/png', sha256:sha256(Buffer.from(png,'base64'))}]}])
      assert.equal(wire.model, 'inert')
      assert.equal(wire.stream, true)
      assert.equal(wire.temperature, 0)
      assert.equal(wire.maxOutputTokens, 32)
      if (arm === 'C') {
        assert.deepEqual(api.control.map(x => x.kind), ['model.reserve','model.settle'])
        for (const entry of api.control) {
          assert.equal(entry.logicalRequestId, logicalID)
          assert.equal(entry.bodyDigest, wire.bodySha256)
          assert.equal(entry.physicalAttemptId, api.control[0].physicalAttemptId)
        }
        assert.deepEqual([api.control[1].inputTokens, api.control[1].outputTokens], [17,1])
      } else assert.deepEqual(api.control, [])
      arms.push({ arm, logicalRequestId:logicalID, wire, control:api.control })
    } finally { await api.close() }
  }
  const attempts = arms.map(({logicalRequestId,wire}) => ({physicalAttemptId:wire.physicalAttemptId,
    logicalRequestId, phase:'producer', charge:0, unit:'local-provider-USD-microunits'}))
  const conditions = arms.map(({arm,wire}) => ({arm, taskBodySha256:wire.messages[0].parts[0].sha256,
    budget:packet.common.sharedBudget, actualModelId:packet.common.actualModelId, reasoningEffort:packet.common.reasoningEffort,
    protocol:packet.common.protocol, accountClass:null, quotaBasis:packet.common.priceOrQuotaBasis,
    inputLimit:packet.common.maxInputTokens, outputLimit:packet.common.maxOutputTokens,
    wallSeconds:packet.common.wallTimeLimit, samplingFingerprint:null, evaluatorRubricSha256:packet.rubricSha256,
    providerVisionReceipt:null, providerUsageReceipt:null, frozenEvaluationReceipt:null, fixture:true }))
  console.log(JSON.stringify({schema:'sobol.pr104.transport.v1', scope:'native-provider-adapters/local-loopback',
    protocolSha256:packet.protocolSha256, pins:manifest.pins, opencodeCandidateTree:source.patchedTree, packages,
    bundledModuleCount:modules.length, bundledModulesSha256:sha256(JSON.stringify(modules)),
    node:process.versions.node, browser,
    arms, charges:summarizeCharges(attempts,0), chargeableLunaAttempts:0,
    measuredLunaQuota:null, acceptedProducts:0, conditions, comparison:classify(conditions)}, null, 2))
} finally { rmSync(tmp,{recursive:true,force:true}) }
