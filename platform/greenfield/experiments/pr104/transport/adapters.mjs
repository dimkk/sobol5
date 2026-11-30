import { getOpenAILikeModel } from 'bolt-source'
import { Effect, Layer, Stream } from 'effect'
import { request, stream } from 'oc-source/llm'
import { Message } from "oc-source/schema/messages"
import * as Media from 'oc-source/media'
import { Auth } from 'oc-source/route/auth'
import { LLMClient } from 'oc-source/route/client'
import { RequestExecutor } from 'oc-source/route/executor'
import { route } from 'oc-source/protocols/openai-compatible-chat'
import { sobolModelHttp, SobolModelScope } from 'sobol-source'

export async function bolt({ baseURL, task, observation, png }) {
  const model = getOpenAILikeModel(baseURL, 'loopback-fixture-only', 'inert')
  const response = await model.doStream({
    prompt: [
      { role: 'user', content: [{ type: 'text', text: task }] },
      { role: 'user', content: [{ type: 'text', text: observation },
        { type: 'file', mediaType: 'image/png', data: { type: 'data', data: png } }] },
    ],
    temperature: 0, maxOutputTokens: 32, abortSignal: AbortSignal.timeout(10000),
  })
  for await (const part of response.stream) {
    if (part.type === 'error') throw new Error('Bolt streaming response error')
  }
}

export async function openCode(arm, { baseURL, task, observation, png, logicalID }) {
  const model = route.with({
    provider: 'sobol-fixture', endpoint: { baseURL }, auth: Auth.bearer('loopback-fixture-only'),
  }).model({ id: 'inert' })
  const req = request({ model, temperature: 0, maxTokens: 32, messages: [
    Message.user(task),
    Message.user([Message.text(observation), Message.media(Media.fromDataUrl('data:image/png;base64,' + png))]),
  ] })
  const executor = arm === 'C' ? RequestExecutor.layer.pipe(Layer.provide(sobolModelHttp)) : RequestExecutor.fetchLayer
  await Effect.runPromise(stream(req).pipe(Stream.runDrain,
    Effect.provide(LLMClient.layer.pipe(Layer.provide(executor))),
    Effect.provideService(SobolModelScope, { logicalID, sessionID: 'transport', requestKind: 'primary' }),
    Effect.timeout('12 seconds')))
}
