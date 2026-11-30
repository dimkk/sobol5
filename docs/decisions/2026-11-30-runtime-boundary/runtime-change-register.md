# Реестр изменений T3 и OpenCode

**Audit inventory, не разрешение удалить или переписать код.** Статус целевой архитектуры — [PROPOSED](ADR.md). Baseline: Sobol279c841 / T3c16ad0ce. На bbafb изменения runtime отсутствуют; изменён собственный тест и сборочные метаданные.

G означает необходимое свойство и кандидата на generic hook/config. **Не каждая строка G уже доказана как неизбежный core patch.** Перед реализацией проверяется штатный interface на exact pin и минимальный контракт. C — composition/own package; E — инженерный profile; T — сохраняемые тесты.

## 1. Нативные возможности T3

Штатные ProviderAdapter/ProviderHost, capability-based model selection, native auth/RPC/MCP, EventSink/command receipts/outbox/effect worker, threads/checkpoints/provider fork и stable launcher уже существуют.

- [Architecture](https://github.com/pingdotgg/t3code/blob/c16ad0ce179d46c0ae335e6547e81d1cc3522fda/docs/internals/01_architecture.md)
- [Provider contracts](https://github.com/pingdotgg/t3code/blob/c16ad0ce179d46c0ae335e6547e81d1cc3522fda/docs/internals/03_providers.md)
- [Outside-agent MCP](https://github.com/pingdotgg/t3code/blob/c16ad0ce179d46c0ae335e6547e81d1cc3522fda/docs/user/outside-agents.md)
- [MCP composition](https://github.com/pingdotgg/t3code/blob/c16ad0ce179d46c0ae335e6547e81d1cc3522fda/apps/server/src/mcp/McpHttpServer.ts): layerMcpTransport(registrations), toolkitRegistration, McpServer.addTool/addResourceTemplate.
- [EventSink](https://github.com/pingdotgg/t3code/blob/c16ad0ce179d46c0ae335e6547e81d1cc3522fda/apps/server/src/orchestration-v2/EventSink.ts)
- [Updater](https://github.com/pingdotgg/t3code/blob/c16ad0ce179d46c0ae335e6547e81d1cc3522fda/docs/internals/07_server-updates.md)

Утверждение «в T3 нет расширений» неверно. Найденная source-level Effect composition не равна готовому versioned устанавливаемому SDK с atomic callbacks, migrations namespace и durable effects. Достаточность stock T3 для всего H2 не доказана, но и отсутствие документации само по себе не доказывает невозможность.

## 2. Все 35 изменённых upstream-файлов

Путь ниже относителен T3 root. Каждая ссылка ведёт на зафиксированный Sobol product source.

| № | Файл | Класс | Изменение и целевое размещение |
| --- | --- | --- | --- |
| 1 | [apps/desktop/src/ipc/DesktopIpcHandlers.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/desktop/src/ipc/DesktopIpcHandlers.ts) | C | Регистрация sobolOrganization. Собственный desktop composition module. Для web Office не требуется; для Electron остаётся только registration seam. |
| 2 | [apps/desktop/src/ipc/channels.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/desktop/src/ipc/channels.ts) | C | Имя канала — собственный IPC contract, не изменение runtime алгоритма. |
| 3 | [apps/desktop/src/preload.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/desktop/src/preload.ts) | C | Sobol bridge — свой preload adapter с native isolation и IPC validation. |
| 4 | [apps/server/src/mcp/McpHttpServer.test.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/mcp/McpHttpServer.test.ts) | T | Auth/read/revoke/resource subscription tests сохраняются и исполняются против настоящего native transport. |
| 5 | [apps/server/src/mcp/McpHttpServer.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/mcp/McpHttpServer.ts) | C/G/E | Tools/resources регистрируются штатными layerMcpTransport/McpServer; вынести domain registrations. Raw-before-decode validation, protocol parameter и re-authorization notifications требуют отдельной проверки middleware/composition seam. Engineering proof отделить. |
| 6 | [apps/server/src/mcp/McpInvocationContext.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/mcp/McpInvocationContext.ts) | C/E | Именованное sobolOffice поле заменить Sobol Context service либо generic scoped metadata. Native caller/session/thread уже существуют. Ordinary route использует native credential id; extra proof относится к engineering profile. |
| 7 | [apps/server/src/observability/RpcInstrumentation.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/observability/RpcInstrumentation.ts) | C | Три Sobol RPC tags — своя metadata registration, не business logic T3. |
| 8 | [apps/server/src/orchestration-v2/EffectOutbox.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/EffectOutbox.ts) | G | Три effect schemas и replay-safe classification. Generic namespaced registration в существующем outbox; каждая replay-safe декларация требует crash/idempotency proof. |
| 9 | [apps/server/src/orchestration-v2/EffectWorker.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/EffectWorker.ts) | G | Dispatch в OfficeActivationWorker. Handler registration в существующем worker. Отсутствующее расширение закрывает admission; второй scheduler не создаётся. |
| 10 | [apps/server/src/orchestration-v2/EventSink.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/EventSink.ts) | G/E | Admission/binding, semantic capture, usage settlement и outbox в одной native transaction. Generic transactional participant на том же SqlClient + корректная post-commit publication. A1 intent/context остаётся отдельным compatibility adapter. |
| 11 | [apps/server/src/orchestration-v2/ProjectionMaintenance.test.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/ProjectionMaintenance.test.ts) | T | Сохранение semantic history/receipt после native pruning/purge. Тест переносится с provenance. |
| 12 | [apps/server/src/orchestration-v2/ProjectionMaintenance.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/ProjectionMaintenance.ts) | G | Исключение aggregate_kind=sobol из pruning. Заменить generic retention class/pinning либо durable domain tables под тем же writer; не снимать защиту до эквивалентного proof. |
| 13 | [apps/server/src/orchestration-v2/ProviderSessionManager.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/ProviderSessionManager.ts) | G/C | currentMcpCredential даёт id/fingerprint. Opaque trusted-binding accessor без raw secret; необходимость fingerprint сверх sessionId проверить раздельно по profiles. |
| 14 | [apps/server/src/orchestration-v2/ProviderTurnStartService.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/ProviderTurnStartService.ts) | G/E | Native binding/model evidence, A1 intent и portable context. Generic pre-dispatch data для transactional admission; s5/readTurnIntent/portablePrompt не должны стать универсальными runtime понятиями. |
| 15 | [apps/server/src/orchestration-v2/runtimeLayer.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/runtimeLayer.ts) | C | Activation worker/outbox wiring переносится в собственный bootstrap через существующую Effect Layer composition. Один lifecycle и outbox. |
| 16 | [apps/server/src/persistence/Migrations.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/persistence/Migrations.ts) | G | 23 domain migrations встроены в глобальную очередь. Namespaced migration metadata/runner под startup barrier. Уже выполненные IDs121–150 принимаются с проверкой schema/checksum, не перенумеровываются и не выполняются повторно. |
| 17 | [apps/server/src/persistence/Sqlite.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/persistence/Sqlite.ts) | G | synchronous NORMAL→FULL усиливает durability. Нужна generic config с обязательным FULL в Sobol profile, если штатная опция не найдена. Возврат NORMAL без power-failure contract не разрешён. |
| 18 | [apps/server/src/server.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/server.ts) | C/E | Sobol routes регистрируются собственным module на native HttpRouter/auth. A1 route — engineering profile. |
| 19 | [apps/server/src/ws.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/ws.ts) | C | Три Sobol handlers — собственный typed RPC group; transport и server-side authorization остаются native. |
| 20 | [apps/web/src/components/settings/SettingsPanels.tsx](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/web/src/components/settings/SettingsPanels.tsx) | C | Owner panel — Sobol UI package/slot. Готовый компонент сохраняется. |
| 21 | [apps/web/src/components/sidebar/SidebarChrome.tsx](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/web/src/components/sidebar/SidebarChrome.tsx) | C | Office navigation contribution. Это композиция UI, не требование runtime kernel. |
| 22 | [apps/web/src/routeTree.gen.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/web/src/routeTree.gen.ts) | C | Generated route/types генерируются в composed UI build; не сопровождать ручную копию. |
| 23 | [packages/client-runtime/src/rpc/client.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/client-runtime/src/rpc/client.ts) | C | Office subscription tag — own typed RPC group. Connection/reconnect/session ownership остаются native. |
| 24 | [packages/contracts/package.json](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/contracts/package.json) | C | Sobol exports/test entrypoint переходят в versioned Sobol contracts package. |
| 25 | [packages/contracts/src/clientRpcPermissions.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/contracts/src/clientRpcPermissions.ts) | C/G | Scopes read/operate должны объявляться собственными methods; при отсутствии metadata registration нужен generic seam. Server checks нельзя потерять при extraction. |
| 26 | [packages/contracts/src/index.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/contracts/src/index.ts) | C | Sobol owner export — свой contracts package. |
| 27 | [packages/contracts/src/ipc.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/contracts/src/ipc.ts) | C | Sobol desktop method type — свой adapter contract. |
| 28 | [packages/contracts/src/rpc.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/contracts/src/rpc.ts) | C | Три RPC и schemas — свой typed group/registration. Canonical validation сохраняется: Schema.Unknown не является единственным достаточным валидатором. |
| 29 | [packages/provider-opencode/src/server/OpenCodeRuntime.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/provider-opencode/src/server/OpenCodeRuntime.ts) | G/C | Не задавать конфликтующий server password при native OPENCODE_PASSWORD. Generic compatibility fix; подтвердить на точной матрице T3/OpenCode до включения. |
| 30 | [packages/provider-opencode/src/server/OpenCodeServerOwner.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/provider-opencode/src/server/OpenCodeServerOwner.ts) | G/E | Dynamic environmentForSpawn нужен engineering grants при respawn. Lifecycle seam может быть generic; необходимость для normal product отдельно доказывается. |
| 31 | [packages/provider-opencode/src/server/driver.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/provider-opencode/src/server/driver.ts) | G/C | instanceId, configured env names, typed init error. Generic provider isolation/error behavior; upstream candidate. |
| 32 | [packages/provider-opencode/src/server/v2/OpenCode2Server.test.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/provider-opencode/src/server/v2/OpenCode2Server.test.ts) | T | Проверки изоляции ambient secrets и explicit environment сохраняются; отделить generic tests от engineering-only. |
| 33 | [packages/provider-opencode/src/server/v2/OpenCode2Server.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/provider-opencode/src/server/v2/OpenCode2Server.ts) | G/E | Env allowlist/explicit vars плюс engineering grant/owned-only restrictions. Generic sanitization кандидат upstream; restrictions не распространяются автоматически на все normal native instances. |
| 34 | [packages/provider-opencode/src/server/v2/adapter.ts](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/provider-opencode/src/server/v2/adapter.ts) | E | bindOfficeSession/специальная injection guarded profile. Ordinary product использует native MCP injection. Сохранить experiment; его наличие не доказывает per-request guard stock profile. |
| 35 | [packages/shared/package.json](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/packages/shared/package.json) | C/E | Export sobolLaunchGrant переносится в собственный integration/engineering package. |

Дельта этих файлов +608/-27 строк включает прежние изменения из main и три test files; это не размер будущей минимальной очереди. Дельта новых 188 файлов — 66 805 строк с generated content/tests, то есть нельзя использовать её как оценку сложности ручного переписывания.

## 3. Почему ordinary observer недостаточен для главного контракта

Native transaction должна объединять current authority/generation, reservation/binding, semantic fact, native intent/outbox и receipt. [officeRuntime](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/sobol/officeRuntime.ts) и [EventSink](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/EventSink.ts) уже используют одну connection/transaction.

External observer приходит после commit и не может отменить допуск. Отдельная БД создаёт split commits. Даже внешняя Effect-обёртка вокруг EventSink требует проверки: native метод может опубликовать notification после внутреннего savepoint раньше commit внешней transaction. Approved feasibility test должен доказать именно transaction/publication boundary, а не просто успешный вызов метода.

Обязательные негативные контроли: stale grant/session/epoch; race pause→dispatch; failure между domain event и outbox; lost ACK/retry; writer restart; unknown external result; missing extension; nested transaction rollback; notification до commit.

## 4. Retention, миграции и durability

Native T3 log bounded; rebuild-from-zero не обещается. Соболь semantic ledger нужен для своей истории; native transcript/workspace retention отдельно доказывает closure. ProjectionMaintenance guard нельзя удалить лишь потому, что появилась отдельная папка domain.

23 migrations121–150 не конфликтуют с просмотренным upstream main (до120), но это потенциальная будущая коллизия. В текущем native code assertV2MigrationsCanRun сравнивает recorded id/name и отклоняет несовместимость как BadState. Это действующая защита от тихого пропуска, которую migration adoption обязана сохранить; обнаруженного silent skip в этом аудите нет. Историческое происхождение applied migrations, table names, event identities, idempotency keys и historical bytes сохраняется. Новый namespace получает immutable adoption mapping и checksums. Active migration metadata можно переносить отдельно проверяемой миграцией: native MAX(migration_id) не должен видеть Sobol150 и пропускать будущие upstream121/122. Обязательный upgrade test запускает обе новые native migrations ровно один раз, не повторяет старые Sobol schema migrations и сохраняет их исходные ID/checksum/provenance. Исторические IDs не переигрываются.

SQLite FULL — фактическое усиление текущей реализации. Выделение dependency не оправдывает возврат к NORMAL. Upstream config hook предпочтительнее постоянного product-specific изменения.

## 5. OpenCode — оба профиля

[Lock](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/platform/greenfield/candidate.lock.json):

- Upstream commit: 7badd5f1ff817201dc1f46e6fe59b90d72dea32b.
- Stock product tree: 0106f6a56ceeb8774a06bf78d33b85a0592cfedd.
- Guarded engineering tree: e55eeecc4bcb39cbe3c24ba0c4808e89063d2134.
- 17 patches, 30 distinct paths по diff headers.
- [build-native-opencode.py](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/platform/greenfield/ops/build-native-opencode.py) собирает stock CLI отдельно и восстанавливает engineering source index. Это profiles одной нативной системы, не второй Sobol loop.

### Проверенные штатные interfaces

- [Session hooks](https://github.com/anomalyco/opencode/blob/7badd5f1ff817201dc1f46e6fe59b90d72dea32b/packages/plugin/src/effect/session.ts): context, compaction, retry, idle, model/HTTP/WebSocket events.
- [Tool hooks](https://github.com/anomalyco/opencode/blob/7badd5f1ff817201dc1f46e6fe59b90d72dea32b/packages/plugin/src/effect/tool.ts): add/update/transform, execute.before с Tool.Error, execute.after.
- [Permissions](https://github.com/anomalyco/opencode/blob/7badd5f1ff817201dc1f46e6fe59b90d72dea32b/packages/plugin/src/effect/permission.ts): evaluate/assert.
- [Hook registry](https://github.com/anomalyco/opencode/blob/7badd5f1ff817201dc1f46e6fe59b90d72dea32b/packages/core/src/plugin/hooks.ts): callbacks optional/по порядку регистрации; session error channel never.

Наличие API не гарантирует mandatory trusted last-stage check. Поддержка refuse до последней физической отправки, retry identity, secret handling и coverage — отдельные acceptance contracts.

### Все 17 сохранённых патчей

| Патч | Назначение | Решение после согласования |
| --- | --- | --- |
| opencode-required-guard.patch | Mandatory final guard; A1 restrictions external plugins/MCP/PTY/shell | Fail-closed свойство нужно. Широкое урезание product не доказано. Проверить native permissions/tool hook/worker isolation; при gap оставить generic required final-policy hook. |
| 0002-model-attempt.patch | Physical model request reserve/settle | Обязательная гарантия, не факультативный audit log. Native http hooks проверить на veto/retry/auxiliary coverage; при недостаточности нужен generic admission hook без нового model loop. |
| 0002a-default-variant.patch | Default sentinel fixture model | Engineering config/adapter. |
| 0003-worker-observation.patch | Bound browser screenshot | Custom tool/plugin + native browser MCP. Core patch только при отдельно доказанном binding/image delivery gap. |
| 0003a-worker-catalog.patch | Restricted fixture tool catalog | Qualification profile, не production default. |
| 0004-record-plan.patch | RecordPlan/context/revision | Sobol canonical API через MCP/plugin и native context hook. Exact request identity gap исследовать отдельно. |
| 0005-branch-model-selection.patch | Второй inert model | Test profile; current Office native catalog уже generic. |
| 0007-retained-review-capsule.patch | Review delivery after compaction | Native context/compaction plugin; preserve test. |
| 0009-local-inference.patch | Qwen model/timeout/witness | Model config/engineering fixture; не universal inference core. |
| 0011-native-turn-attribution.patch | Message/turn/attempt identity | Сначала native association: tool hook имеет messageID, session context его не гарантирует. При gap — generic identity hook. |
| 0014-scoped-source-line-edit.patch | ReplaceLine app.mjs | Sobol-owned external tool/MCP с sandbox policy. |
| 0014a-scoped-generation-limit.patch | Qwen output ceilings | Provider/config policy; hard ceiling проверяется на фактическом запросе. |
| 0016-pinned-4b-repair-profile.patch | 4B repair opt-in | Engineering/model config. |
| 0017-native-review-idle.patch | Review/continuation on idle | Native experimental.idle/synthetic позволяют plugin; сохранить same-session bounded continuation. |
| 0017a-retry-idle-ack.patch | Retry/reconcile lost ACK | Plugin/domain idempotency, не новый runtime loop. |
| 0017b-independent-native-idle.patch | Independent idle test | Compatibility evidence; production algorithm не меняется. |
| 0018-bound-native-office-mcp.patch | Private binding /36 tools for guarded profile | Stock T3 managed MCP для normal product; hardcoded catalog injection не нужен в universal OpenCode. |

[Patch sources](https://github.com/dimkk/sobol5/tree/279c8411c5fd767212f4037cd58cad04d28379d4/platform/greenfield/patches/opencode); [required guard](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/platform/greenfield/patches/opencode-required-guard.patch). Ничего из этого не удаляется до replacement evidence.

### Бюджет и inference — предел вывода

NativeModelSelection строит каталог по T3 provider inventory; current Office path не Qwen-only. Но legacyEngineeringSelection и historical migrations129/136 содержат Qwen IDs/pricing/checks. Их выделяют в совместимый engineering adapter, сохраняя старые данные; нельзя объявлять весь существующий source уже model-neutral.

Stock Office reserve-at-start и post-terminal usage settlement консервативны, но не доказывают pre-request hard ceiling. Missing/incomplete usage остаётся reserved/reconcile; over-budget usage фиксируется после факта. Требуется отдельный multi-step/retry/subagent/title/compaction/late-usage gate. Это **не воспроизведённый bypass**, а неподтверждённая эквивалентность гарантий stock и guarded profiles.

## 6. Upstream strategy и ledger будущих patches

Предлагать отдельно: generic transactional participant; namespaced durable effect handler/replay policy; migrations namespace/retention class; durability config; opaque trusted context; safe spawn environment; authenticated RPC/MCP registrations; OpenCode required final-policy/request admission/identity.

Не предлагать upstream Sobol entities, Office UI, budgets/acceptance rules, Qwen fixtures, app.mjs tool или собственный каталог36. Upstream acceptance не гарантирована; вариант2 остаётся работоспособным с pinned patchset.

Для каждого future patch обязательны: requirement; exact native interface и предел; failing/pass contract evidence; changed files; security/transaction impact; owner; upstream issue/PR либо решение не предлагать; removal condition; update/rollback compatibility. До этой проверки число и окончательный состав необходимых patches не утверждены.
