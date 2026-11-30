# Model attempts in the fixture candidate

The candidate enables one producer model, `sobol-fixture/inert`, using the pinned native OpenAI-compatible chat package. Start an inert HTTP server owned by the qualification harness on an ephemeral IPv4 loopback port. Bind its exact `/v1/chat/completions` URL and an attempt count (1–1000) to the work order in T3. Use a dedicated OpenCode process for that binding.

The native session request carries the session ID, request kind and a logical ID through Effect context. The terminal HTTP client snapshots the submitted body after hook processing and authenticates to T3 with the worker credential. Each send receives a fresh attempt ID. T3 compares the URL, model, generation and live native binding and commits a reservation before replying. A duplicate reservation cannot authorize a second send. The producer-facing request carries the JSON body and a content-type header. The control bearer stays on the separate T3 connection.

Every reserved attempt consumes one slot of its funding work order, including across generations. The initial SQLite state is `unknown`. A complete fixture event stream with a single valid usage record settles the same attempt. Refusals, response loss and missing usage preserve the conservative allocation. Conflicting settlements fail. No automatic HTTP redirects or transport retries take place. A retry by the native session needs another permit.

The profile supports a bounded, buffered SSE response from the local test fixture. Fixture ownership and absence of upstream forwarding are harness prerequisites. Remote models, custom SDK adapters, variants, provider-executed tools, media operations and WebSocket transport have no approved billing profile. A paid route requires a separately qualified price and maximum charge per physical attempt, durable monetary reservations, and evidence for its provider-specific usage and failures.

## Native checks

After applying the source patch queues and installing the locked dependencies, run the following in the respective checkouts.

```sh
# OpenCode
(cd packages/core && bun test test/sobol-model-attempt.test.ts)

# T3
(cd apps/server && pnpm exec vp test run src/sobol/modelAdmission.test.ts)
```

The OpenCode test uses the native RequestExecutor and real loopback HTTP connections with an inert provider and a synthetic authority. The T3 test uses the actual Node SQLite client, migration and admission implementation. Full session mapping and user-visible behavior require the native smoke.
