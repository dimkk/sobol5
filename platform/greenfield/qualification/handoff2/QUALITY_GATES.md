# QUALITY_GATES

## Definition of Done текущей поставки

Соболь 5 готов к выпуску только когда **точный собранный дистрибутив установлен из чистого состояния, выполняет полные продуктовые сценарии, сохраняет инварианты и имеет независимое проверяемое заключение**. Отдельные реализованные packages, successful build и component tests не достаточны.

В scope текущего release: приложение на базе T3/OpenCode, canonical state/Event Sourcing/time travel/fork/recovery, Office с Claw3D и 2D, MCP, общая authorization/transactions/receipts/reactivity, инженерная инфраструктура и full release qualification. **Firewall и cryptographic storage — design следующей поставки по последнему уточнению владельца.** Сейчас требуется совместимость архитектурных hooks, а не их реализация или security claim.

## 1. Обязательные продуктовые критерии

| Gate ID | Необходимый результат | Доказательство |
|---|---|---|
| QG-01 SOURCE | Один канонический development repo/source path, pinned dependencies/toolchain, воспроизводимый build | Source/lock/tree manifests; AE1 equivalence при переносе из queue |
| QG-02 APP | Один install/start/update путь; production web assets и native runtime | Clean distribution LIFE-01, version/assets hashes, actual Office URL, native worker evidence |
| QG-03 DOMAIN | INV-01…10 сохраняются на fixed+generated sequences, concurrency/fault boundaries | Independent state oracle, minimal counterexamples, critical mutation kills |
| QG-04 OFFICE | L1/L2/L3, inactive entities, Lot Map, 2D fallback, history/replay, fork/compare/control/receipts | Browser E2E, semantic assertions, reviewed visual evidence |
| QG-05 MCP | Все 36 typed tools, native auth/runtime binding, resources/versions, compact queries и mutations | Wire/schema+real native transport tests, allow/deny matrix, provider observation |
| QG-06 PARITY | Одинаковые canonical semantics/guards, сопоставимые audit receipts, двусторонняя реактивность | INV-11; real MCP→Office and Office→MCP/runtime; snapshot-tail latch tests |
| QG-07 PRODUCT | Полные E2E-01/02/03 и independent acceptance внутри сценариев | Actual state/receipts/artifacts/external observations; per-step evidence |
| QG-08 ISOLATION | Current role/scope/binding/generation/reviewer/budget boundaries действуют | Security suite на реальных tools/workers/MCP; no privilege/budget amplification |
| QG-09 LIFE | Whole-org checkpoint/crash/other-host restore, upgrade и safe rollback | Content identity+new authority fencing, backup closure, replay effects=0 |
| QG-10 OPERABILITY | Bounded response/stream/cache; заявленные perf/scalability budgets; no leaks/false liveness | Hardware/dataset report, p95/p99, soak, slow client/reconnect, UI stale states |
| QG-11 EVIDENCE | Required tests действительно выполнены, test oracle не ослаблен, exact candidate | Expected-test manifest, source/test/fixture digests, mutation report, no missing/skipped |
| QG-12 RELEASE | Independent signed verdict на exact candidate и evidence; tested bytes=promoted bytes | qualified_for_scope receipt; activated:false до отдельно разрешённой activation |

Нельзя закрыть QG-07 только unit тестами, QG-06 сравнением двух mock DTO, QG-08 одним HTTP403, QG-09 копированием живой DB без consistent closure, QG-12 подписью автора реализации.

## 2. Уровни доказательств

| Статус | Смысл |
|---|---|
| DESIGNED | Контракт/алгоритм/тест описан; runtime результат отсутствует |
| SOURCE_VERIFIED | Механизм найден на exact SHA; это не executed product proof |
| DESIGN_VALIDATED | Схемы/fixtures/макет прошли проверки своего узкого scope |
| IMPLEMENTED | Код добавлен и собран; требуется соответствующий test level |
| PASS | Указанный критерий выполнен на exact candidate с проверяемым evidence |
| FAIL | Найдено нарушение; сохраняется counterexample и regression |
| NOT_RUN / NOT_EXERCISED | Тест отсутствует/не запускался либо требуемая ветвь сценария не была достигнута |
| HOLD | Нельзя выпускать заявленный scope из-за missing/failed/invalid evidence |

В данном исследовательском пакете Office/MCP/app design имеют DESIGNED, schemas и wireframes — DESIGN_VALIDATED, source audit — SOURCE_VERIFIED. Эти статусы не повышаются до product PASS. Исторические upstream/Sobol CI runs сохраняют собственные SHA и не переносятся на новый candidate.

## 3. Coverage по инвариантам

Для каждого INV-01…11 должны существовать: positive scenario, invalid-command scenario, applicable concurrency boundary, crash/restart case, replay/fork variant, external observation и targeted mutation. Если измерение неприменимо, независимый reviewer фиксирует точную причину; простое отсутствие теста не считается N/A.

Coverage report показывает строки INV × test IDs × scenarios × fault points × seed ranges × killed mutants × evidence. Line/branch coverage остаётся диагностикой, но не целевым доказательством. 100% строк не заменяет assertion о сохранении бюджета или independent reviewer. Generated campaign должна фиксировать semantic transitions/errors, а не только количество случайных команд.

Counterexample corpus — обязательная часть repo. Каждый исправленный дефект получает minimal deterministic trace и regression test, а исходный seed/fault schedule сохраняется. Повторный такой counterexample автоматически открывает gate. Успешный retry не удаляет первый отказ.

## 4. Независимость и запрет фиктивного PASS

Implementation producer не выдаёт себе final acceptance. Reviewer работает с frozen artifact/evidence на другом runner или изолированном verification context, имеет scoped mandate и отдельную signing identity. Модель reviewer может помогать разбирать результаты, но deterministic checks и проверка подписи/criteria/hash обязательны; LLM verdict не заменяет машинное доказательство.

Обязательный gate блокируют: skip/todo/only, missing IDs, zero executed tests, отключение assertions, замена production path test implementation, unreviewed golden/threshold changes, quarantine required scenario, unsupported protocol presented as success, fabricated report, stale hash и чужой candidate. Проверка этих условий встроена в агрегатор и сама имеет negative controls.

Critical mutation suite должна обнаруживать intentional defects INV-01…11. Некритический mutation score можно использовать как диагностический показатель; surviving non-equivalent critical mutant всегда FAIL. Исключения эквивалентности требуют независимого объяснения и точного diff, не комментария автора «тест и так хороший».

## 5. Политика исправлений и релиза

При FAIL: сохранить trace → локализовать минимальный defect → исправить production code и meaningful regression → повторить affected mandatory suites → независимое подтверждение. Расширять запуск только для оставшегося конкретного риска или required gate. Не заменять assertions под текущее поведение без изменения согласованного требования.

Production ready не равно автоматически deployed. qualified_for_scope разрешает следующий шаг в пределах release policy; activation/cutover, платные model runs и внешние необратимые действия требуют соответствующей авторизации. В этом исследовании выполняются design/publication/program updates; приложение не развёрнуто и production не переключён.

## 6. Предварительные бюджетные ограничения

Основные PR/integration/release инженерные проверки не требуют paid inference. Deterministic provider поддерживает весь набор model/tool/error/fault сценариев через настоящий runtime. Отдельные реальные модели проверяют capability/quality/cost при разрешении и лимите; отсутствие такого испытания честно ограничивает model-specific claim, а не блокирует бесплатную проверку ядра.

Perf targets опубликованы в OFFICE_ACCEPTANCE и TEST_ARCHITECTURE как проектные. Изменение threshold допустимо только с измерением, объяснением пользовательского влияния и review. Нельзя снизить порог после failed run, сохранив прежнее утверждение о качестве.

## 7. Текущий и следующий scope

Текущий release не обязан включать Firewall/key broker/encrypted object store. Он должен сохранить typed opaque artifact refs, trusted runtime binding/generation, единый access boundary, versioned event metadata и native provider/context extension seams так, чтобы следующий design мог быть реализован без второго управляющего контура. Эти совместимые interfaces не создают преждевременную реализацию и не делают нынешний plaintext runtime криптографически защищённым.

Следующая поставка получает собственные FW invariants, attack suite, key lifecycle, trust-boundary audit и release gate в FIREWALL_TEST_AND_ACCEPTANCE. Их нельзя включить в текущий required manifest вопреки уточнению владельца; нельзя и обещать их безопасность до реализации/независимой проверки.
