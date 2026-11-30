import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { randomUUID } from 'node:crypto'
import { sha256 } from '../prepare.mjs'

const chunks = [
  { choices: [{ index: 0, delta: { content: 'ok' }, finish_reason: null }] },
  { choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] },
  { choices: [], usage: { prompt_tokens: 17, completion_tokens: 1, total_tokens: 18 } },
]
const sse = chunks.map(c => 'data: ' + JSON.stringify({
  id: 'chatcmpl-transport', object: 'chat.completion.chunk', model: 'inert', created: 1, ...c,
})).concat('data: [DONE]').join('\n\n') + '\n\n'

// Separate port per arm. Keep the content and all request headers out of the receipt.
export async function receiver(arm, workerToken) {
  const wires = [], control = [], errors = []
  const server = createServer(async (req, res) => {
    try {
      assert.equal(req.method, 'POST')
      const chunks = []
      let size = 0
      for await (const part of req) {
        assert.ok((size += part.length) <= 64 * 1024)
        chunks.push(part)
      }
      const raw = Buffer.concat(chunks), msg = JSON.parse(raw)
      if (req.url === '/api/sobol/v1/admit') {
        assert.equal(arm, 'C')
        assert.equal(req.headers.authorization, 'Bearer ' + workerToken)
        assert.ok(['model.reserve', 'model.settle'].includes(msg.kind))
        control.push({ kind:msg.kind, bodyDigest:msg.bodyDigest, physicalAttemptId:msg.attemptID,
          logicalRequestId:msg.logicalID, inputTokens:msg.inputTokens, outputTokens:msg.outputTokens })
        res.setHeader('content-type', 'application/json')
        res.end(JSON.stringify({ allowed:true, attemptID:msg.attemptID, logicalID:msg.logicalID,
          bodyDigest:msg.bodyDigest, workOrderId:msg.workOrderId, generation:msg.generation, workerId:'7'.repeat(64) }))
        return
      }
      assert.equal(req.url, '/v1/chat/completions')
      if (arm === 'C') assert.equal(req.headers.authorization, undefined)
      assert.equal(msg.tools?.length ?? 0, 0)
      const messages = msg.messages.map(({role, content}) => ({role, parts:
        (Array.isArray(content) ? content : [{ type:'text', text:content }]).map(part => {
          if (part.type === 'text') return { type:'text', sha256:sha256(part.text) }
          assert.equal(part.type, 'image_url')
          assert.match(part.image_url.url, /^data:image\/png;base64,[A-Za-z0-9+/]+=*$/)
          return { type:'image/png', sha256:sha256(Buffer.from(part.image_url.url.split(',')[1], 'base64')) }
        }) }))
      wires.push({ physicalAttemptId:randomUUID(), bodySha256:sha256(raw), bytes:raw.length,
        messages, model:msg.model, stream:msg.stream, temperature:msg.temperature,
        maxOutputTokens:msg.max_tokens ?? msg.max_completion_tokens ?? null,
        toolCount:msg.tools?.length ?? 0 })
      res.setHeader('content-type', 'text/event-stream')
      res.end(sse)
    } catch (err) {
      errors.push(err)
      res.writeHead(400).end()
    }
  })
  await new Promise((yes, no) => server.once('error', no).listen(0, '127.0.0.1', yes))
  return { wires, control, errors, origin:'http://127.0.0.1:' + server.address().port,
    close: () => new Promise(done => { server.close(done); server.closeAllConnections() }) }
}
