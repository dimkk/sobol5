# Входы для детерминированного испытания Office + MCP

**Design only. Harness и mock backend в этом каталоге отсутствуют.** JSON задают машинно читаемые входы будущего испытателя. Они не являются готовыми запросами к production API: runner должен разрешить aliases/recipes, получить реальные grants и expected revisions, сформировать canonical envelope и проверить его по основному контракту перед отправкой. Все JSON имеют `status: DESIGN_ONLY_NOT_RUN`.

## Состав

- `DETERMINISTIC_ORGANIZATION_FIXTURE.md` — проект, source audit, границы текущих проверок и требуемая реализация.
- `organization.fixture.v1.json` — топология, роли, authority profiles, scripts, faults, clocks, номинальная стоимость и invariants.
- `fixture-definition.schema.json` — схема внешней структуры определения fixture; вложенные product records проверяются основным контрактом при материализации.
- `fixture-scenario.schema.json` — закрытый список step kinds, surfaces, operations, invariant IDs и predicates.
- `scenarios/E2E-01-clean-install-repair.json` — seed `4387`.
- `scenarios/E2E-02-history-fork-experiment.json` — seed `8017`.
- `scenarios/E2E-03-cross-machine-safe-resume.json` — seed `9001`.
- `generated-campaign.v1.json` и `generated-campaign.schema.json` — генерация последовательностей и shrinking.
- `SOURCE_AUDIT.json` — cutoff pins, путь реального provider, hashes источников и конкретные implementation gaps.
- `fixture-validation.json` — результат проверки **формата и внутренних ссылок**, не результат E2E.

Основной контракт: [sobol-office-mcp-v1.schema.json](../contracts/sobol-office-mcp-v1.schema.json). Имена tools/operations: [MCP_TOOL_CATALOG.md](../MCP_TOOL_CATALOG.md).

## Контракт будущего runner

1. Загрузить определение fixture и один scenario; проверить JSON Schema, source locks и версии recipes. `seed` — UInt32 от 1 до 4294967295.
2. Проверить `requiredGates` и реальные capabilities кандидата. Неизвестный recipe, отсутствующий Office или неподдержанный fault возвращает `BLOCKED`, не `PASS` и не mock fallback.
3. Создать чистую установку, запустить реальный продукт, получить owner access штатной аутентификацией и подготовить только frozen входные assets/test provider/witness. Не заполнять SQL или projections напрямую.
4. Выполнять steps в порядке массива; `after`, если задан, определяет дополнительные зависимости. `captureAs` сохраняет **фактический** результат для последующих шагов. Строки вроде `historical_checkpoint.projection` — именованные bindings в типизированном registry runner, не исполняемый JavaScript/JSONPath из недоверенных входов.
5. Для `kind=product` разрешить finite `recipe`, scope, aliases, immutable refs и expected tuple из canonical reads. Сформировать валидный запрос к одному domain API через выбранный adapter. CAS conflict не разрешается бесконечным скрытым retry; сценарий должен задавать допустимый способ повторения.
6. `surface=variant` прогоняется отдельно как API, MCP и Office. `surface=mcp_native` всегда означает фактический tool call из native OpenCode с binding указанного actor; прямой вызов harness с owner bearer не подходит.
7. Control шаги могут запускать/останавливать процессы, управлять provider/witness, ломать сеть, копировать export и читать evidence. Они не исполняют продуктовую мутацию в обход API.
8. Native tools выполняют реальные процессы и получают реальные результаты. Provider script только выдаёт ответы модели и проверяет, что необходимые tool/capsule/evidence действительно пришли в очередном HTTP body.
9. Assertions запускают конечный registry predicates. Все `INV-01…INV-11` ссылаются на общие invariants; ошибки включают фактические refs/digests, а не только свободный текст.
10. Сохранить expanded inputs, seed, release schedule, real monotonic timings, receipts, hashes и результаты. Секреты не включаются в публичное evidence. Повторная проверка всегда использует новую установку, кроме специально заданного same-store crash recovery.

`host.activation_cutover` — ссылка на отдельный owner workflow активации восстановленной production-организации. Это не новый MCP tool в текущем каталоге и не обход `scope.resume`. Пока workflow не реализован/подтверждён, соответствующий шаг `BLOCKED`.

## Scripts и recipes

Provider emits используют реальные advertised names (`recordPlan`, `shell`, `browser_screenshot`, `sobol_*`). Tool recipes основаны на `native-smoke/fixture.py`, `production-repair/contract.py` и закрытых frozen assets. Новый `fixture.effect.once` означает заранее запечатанный ограниченный клиент отдельного witness; он не является произвольным shell-command template.

Product recipes в steps описывают целевые inputs и ожидаемые observations. Их mapping в canonical DTO должен быть версионирован и проверен при реализации runner. Этот пакет не притворяется готовым исполняемым mapping-кодом. Missing recipe нельзя заменять прямым SQL/ES доступом. Проверка формата подтверждает, что сценарий полностью разобран и references/operations известны, но не снимает requirement реализовать registry.

## Повторяемость

`xorshift32-v1`: состояние UInt32; последовательно `x ^= x << 13`, `x ^= x >>> 17`, `x ^= x << 5`, после каждого перехода результат приводится к UInt32. Выбор — `nextUint32() % eligible.length` из лексикографически упорядоченного списка. Версия алгоритма фиксирована. Seed не определяет пароли, signing keys, provider credentials или product/native IDs.

Concurrent события сравниваются по причинным ограничениям и нормализованным проекциям, а не по требованию одинакового случайного OS scheduling. В evidence сохраняется фактически раскрытое расписание барьеров. Wall timestamps не выдаются за logical ticks, а logical ticks — за measured latency.

## Проверка этого пакета

Формат проверен локально `jsonschema.Draft202012Validator`, дополнительно проверены IDs, topology, source pins и набор операций против текущего MCP catalog. В `fixture-validation.json` отдельно записано `productHarnessExecuted: false`. Paid inference, runtime, install, browser E2E и cross-machine recovery здесь не запускались. Будущая отдельная поставка Firewall/crypto в этот scope не включена.
