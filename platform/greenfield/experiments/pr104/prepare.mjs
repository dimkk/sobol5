import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

const manifestURL = new URL('./protocol.json', import.meta.url)
const rubricURL = new URL('./rubric.json', import.meta.url)

const originalEnding = 'Return the complete project as a native Bolt artifact with all file actions.\n'
const commonEnding = [
  'Deliver the complete project using the native file and artifact tools of your environment, with runnable source files and startup instructions.',
  'Before declaring completion, run the actual game and inspect it in a browser. Exercise the controls and essential gameplay, inspect screenshots and runtime errors, test the two-player case and restart persistence, and fix defects you discover within the assigned budget. Do not ask the owner to perform routine setup, run commands, or inspect the product for you. Report any remaining limitations accurately.',
].join('\n\n') + '\n'

export const sha256 = bytes => createHash('sha256').update(bytes).digest('hex')

function requireDigest(bytes, expected, label) {
  if (sha256(bytes) !== expected) throw new Error(label + ' SHA-256 mismatch')
}

export function readProtocol() {
  const bytes = readFileSync(manifestURL)
  const manifest = JSON.parse(bytes)
  const rubricBytes = readFileSync(rubricURL)
  if (manifest.status !== 'PREPARED_ONLY' || manifest.paidExecutionAuthorized !== false) {
    throw new Error('Only unpaid experiment preparation is supported')
  }
  requireDigest(rubricBytes, manifest.rubricSha256, 'Rubric')
  return { manifest, protocolSha256: sha256(bytes), rubric: JSON.parse(rubricBytes) }
}

export function makeCommonBrief(source, manifest) {
  requireDigest(source, manifest.source.sha256, 'Original input')
  const original = source.toString('utf8')
  if (!original.endsWith(originalEnding)) throw new Error('Unrecognized delivery instruction')
  const body = original.slice(0, -originalEnding.length) + commonEnding
  requireDigest(body, manifest.commonBrief.taskBodySha256, 'Task body')
  requireDigest('# PR104 — common literal task body for A/B/C\n\n' + body,
    manifest.commonBrief.documentSha256, 'Common document')
  return body
}

export function emptyReceipt(rubric) {
  return {
    anonymizedTrialId: null,
    artifactSha256: null,
    rubricSha256: null,
    blockingDefects: null,
    product: Object.fromEntries(Object.keys(rubric.productCriteria)
      .map(id => [id, { status: 'NOT_EXERCISED', evidence: [] }])),
    process: {
      observations: [],
      interventions: [],
      resilience: { toolError: 'NOT_EXERCISED', interruption: 'NOT_EXERCISED', compaction: 'NOT_EXERCISED' },
    },
    physicalAttempts: [],
    externalAcceptanceAttempts: [],
    visualScores: null,
    elapsedSeconds: null,
    timeToFirstPlayableSeconds: null,
    timeToAcceptanceSeconds: null,
    actualCost: null,
    usageOrPriceUnknown: true,
  }
}

export function makePacket(source) {
  const { manifest, rubric, protocolSha256 } = readProtocol()
  const body = makeCommonBrief(source, manifest)
  const arms = Object.keys(manifest.arms)
  // Freeze a reproducible pilot permutation without assigning reviewer labels.
  const orderKey = arm => sha256('pr104-pilot-1/' + manifest.commonBrief.taskBodySha256 + '/' + arm)
  arms.sort((a, b) => orderKey(a) < orderKey(b) ? -1 : 1)
  const receipt = emptyReceipt(rubric)
  receipt.rubricSha256 = manifest.rubricSha256
  return {
    status: 'PREPARED_ONLY',
    paidExecutionAuthorized: false,
    protocolSha256,
    rubricSha256: manifest.rubricSha256,
    order: arms,
    taskBody: body,
    common: manifest.initialConditions,
    arms: arms.map(id => ({
      id, config: manifest.arms[id], taskBodySha256: manifest.commonBrief.taskBodySha256,
      initialGitTreeSha1: manifest.initialConditions.initialGitTreeSha1, effectiveConfigSha256: null,
    })),
    receiptTemplate: receipt,
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const [source, ...extra] = process.argv.slice(2)
    if (!source || source.startsWith('-') || extra.length) {
      throw new Error('Usage: node prepare.mjs /path/to/pinned/original-brief.txt')
    }
    process.stdout.write(JSON.stringify(makePacket(readFileSync(source)), null, 2) + '\n')
  } catch (error) {
    process.stderr.write(error.message + '\n')
    process.exitCode = 1
  }
}
