# Детерминированная испытательная организация Соболя

**Проект входов и будущего harness. Исполнение не выполнено.** Срез исходников: Sobol 5 main `0ed478c56a39ec1a075a7f9b2b55e416a1404394`, PR14 `d4520384715425f2e4af4e73fb1b10225d4fd919`. Детерминированный provider заменяет только ответ внешней модели. T3, OpenCode, Соболь, SQL, Event Sourcing, workers, MCP, Office и Claw3D должны работать настоящие. Этот пакет не содержит mock backend и не доказывает готовность продуктового E2E.

## 1. Что использовать из существующего кода

Реальный маршрут уже существует: T3 orchestration → provider instance → OpenCode 2 server/session → `SessionModelRequest.prepare` → `@opencode/ai/providers/openai-compatible` → `OpenAICompatibleChat.route` → `sobolModelHttp/sendFixtureAttempt` → настоящий HTTP `POST /v1/chat/completions` → native parsing/tool loop. Перед физическим запросом выполняется `model.reserve`, при доказанном usage — `model.settle`; сервер проверяет активный binding. Это подходящий стык испытательного provider. Он не заменяет runtime. [OpenCode request preparation](https://github.com/anomalyco/opencode/blob/7badd5f1ff817201dc1f46e6fe59b90d72dea32b/packages/core/src/session/model-request.ts), [compatible provider](https://github.com/anomalyco/opencode/blob/7badd5f1ff817201dc1f46e6fe59b90d72dea32b/packages/ai/src/providers/openai-compatible.ts), [route](https://github.com/anomalyco/opencode/blob/7badd5f1ff817201dc1f46e6fe59b90d72dea32b/packages/ai/src/protocols/openai-compatible-chat.ts), [guarded HTTP patch](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/patches/opencode/0002-model-attempt.patch).

Зафиксированы upstream T3 `c16ad0ce179d46c0ae335e6547e81d1cc3522fda` и OpenCode `7badd5f1ff817201dc1f46e6fe59b90d72dea32b`; effective trees после актуальных patches — соответственно `647817c95e33edba5fffcd2d236c6d9234596cc9` и `5a5778398c1c6166a594e759b027da5b7fcb3d60`. Проверять нужно lock и effective tree вместе: один upstream SHA не описывает кандидат. [candidate.lock.json](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/candidate.lock.json).

| Исходник и символ | Реально присутствует на cutoff | Граница доказательства |
|---|---|---|
| `native-smoke/fixture.py`: `LocalModel.reply`, `plan_step`, `Handler.do_POST` | Реальный HTTP endpoint, body SHA, проверка plan ack/capsule, native tool denial, PNG в следующем model request, usage 17/5 | Короткий заранее заданный сценарий; ещё не универсальный seeded provider |
| `native-smoke/run.py`: `check`, `verify_db` | Запуск compiled/source T3/OpenCode, native auth, rootless worker, сопоставление wire/request/SQLite facts; SQL используется для чтения evidence | Default path всё ещё имеет один `SOBOL_A1_INTENT`; это не ограничивает уже добавленный отдельный parallel path |
| `native-smoke/org_parallel.py`: `Pair` | Два provider instances, отдельные workers/grants/native sessions, барьер двух физических запросов, monotonic overlap, продолжение после seal с накопленным бюджетом | Это bounded испытание двух ветвей; нет готового генератора большой организации или Office/MCP parity |
| `ops/organization/grant.py`: `issue`; T3 `readProviderIntent`, `serverEnvironment` | Immutable per-provider grant и private runtime home; parallel path удаляет global A1/token env и использует `SOBOL_ORG_GRANTS_DIR` | Нужна продуктовая регистрация/активация множества ролей, без возврата к одному общему intent |
| `native-smoke/org_branch.py`: `checkpoint`, `visible_history`, `live_seal` | Scoped fork, CLI replay, сохранённые visible transcript bytes, исключение archival prompt из нового запроса, точное sealed workspace | Native/portable coverage надо проверять на актуальном запуске, а не выводить из наличия кода |
| `production-repair/trial.py`: `RepairModel`; `graph_product.py`: `Product` | Реальный дефект shared tally, predetermined edit, отдельный grader, signed rejection/acceptance, graph-owned artifact, fork/transfer и восстановленный worker | Scripted repair проверяет feedback/execution. Он не доказывает самостоятельную диагностику модели |
| `qualification/organization/qualify.py`: `Native`, `test_crash`, `restore_stage`, `scale_profile` | Native domain CLI, настоящая SQLite-транзакция/SIGKILL, closure archive, другая машина, COW и monotonic замеры | Это domain qualification, а не полный проход через install → Office → MCP → runtime |

Источники таблицы: [native-smoke](https://github.com/dimkk/sobol5/tree/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/native-smoke), [grant.py](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/ops/organization/grant.py), [provider grants patch](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/patches/t3/0006a-provider-instance-grants.patch), [production-repair](https://github.com/dimkk/sobol5/tree/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/production-repair), [qualifier](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/qualification/organization/qualify.py).

Первичный аудит на `bcc4c4bd…` действительно видел один A1 intent и необходимость перезапуска T3 для переключения fork. На актуальном `d452038…` это описание устарело для `Pair`. Добавлен также `0006c-deliver-portable-context.patch`; исправленный source не заменяет свежий runtime receipt. Новый optional open-weight trial отдельный от детерминированного fixture: его inference/качество не следует смешивать с заранее заданными ответами. [portable context correction](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/patches/t3/0006c-deliver-portable-context.patch), [repair README](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/production-repair/README.md).

## 2. Испытательная организация и входы

`organization.fixture.v1.json` задаёт 16 объектов: организацию, советника, четыре модуля, трёх хранителей, трёх исполнителей, двух исследователей и двух независимых reviewers. Модуль «Данные» вложен в «Исследования». Есть inactive исполнитель, внутренняя вложенная зависимость, зависимость между модулями и отдельная связь приёмки. Права reviewers отделены от записи producer workspace; приватные ключи verifier не доступны ни модели, ни producer, ни T3.

Эти роли — целевая типизированная организация. Нельзя считать имя `advisor` или старый `kind=matryoshka` доказательством нужной роли. Runtime IDs создаёт продукт. Fixture хранит только aliases, затем связывает их с фактическими IDs из receipts; production randomness и auth secrets не подменяются seeded UUID.

Входы фиксируют `seed`, версии сценария/provider scripts, source pins, grants, asset digests, fault schedule и ожидаемые invariants. Топология создаётся через `organization.create` и `structure.change`, поручения и делегирование — штатными командами. Запись строк в SQL, прямой вызов reducer или загрузка готового mock snapshot запрещены. Исходный дефект в файле приложения является **испытательным входным артефактом**, запечатанным до импорта, а не правкой живого продукта в обход исполнения.

Основные seeds и идентификаторы:

| Scenario | Seed | Назначение |
|---|---:|---|
| `E2E-01` | 4387 | Чистая установка, поручение, дефект и независимая приёмка ремонта |
| `E2E-02` | 8017 | History/Claw3D replay, fork модуля, MCP-эксперимент и сравнение |
| `E2E-03` | 9001 | Полный checkpoint, crash, другая машина и безопасное продолжение |
| `GEN-ORG-01` | 4387, 8017, 9001, 4294967295 | Генерируемые последовательности и минимальные контрпримеры |

## 3. Детерминированный provider и управляемые ошибки

Provider получает настоящие POST-запросы и выдаёт нормальные streamed completion/tool-call frames. Состояние скрипта адресуется конкретными provider instance, work order, generation и session, а не общим счётчиком всех запросов. Совпадение определяется фактическим capsule, plan ack и tool results; неизвестная комбинация завершает сценарий ошибкой. Вызов отсутствующего tool не засчитывается как проверка authorization. Успешный terminal text не равен приёмке.

| Fault IDs | Контролируемое воздействие | Проверяемое поведение |
|---|---|---|
| `F-00` | Успешная последовательность | Реальный build, bytes и native results |
| `F-01`, `F-12` | Валидный, но неверный план; stale revision | Сохранённая ошибка, independent rejection, исправление новой ревизией; CAS не теряет план |
| `F-02` | Настоящий worker process с exit 17 | Ошибка возвращается из реального tool, не из подставленного результата |
| `F-03`, `F-13` | Превышение полномочий; forged review | Нет запрещённого эффекта/приёмки; причина отказа конкретна |
| `F-04`, `F-05` | Provider зависает; HTTP 503 и ограниченный retry | Настоящий deadline; отдельный attempt ID на физический повтор; бюджет не обнуляется |
| `F-06`, `F-07` | Потерян provider response либо command response после commit | Unknown попытка сохраняет резерв; command retry восстанавливает исходный receipt |
| `F-08`, `F-11` | Управляемая задержка; старый ответ после новой подписки | Независимость ветвей, generation/readPoint guards, сохранение selection |
| `F-09`, `F-10` | SIGKILL; повреждённый export или недостающий Git object | Атомарность и проверка всей closure без частичной публикации |
| `F-14` | Внешний effect применён, ответ потерян | Outcome остаётся unknown до reconciliation; повтор эффекта не считается безопасным автоматически |

Текущий `sendFixtureAttempt` буферизует SSE до конца, ограничивает физический запрос десятью секундами и сводит транспортные ошибки в общий 403. Поэтому текущий happy path не доказывает progressive streaming, typed 503 recovery или корректный retry policy. Требуется расширить существующий guarded transport с сохранением reserve/settle; обойти его прямым вызовом fixture из теста нельзя. [Фактическая реализация `localPost`, `fixtureUsage`, `sendFixtureAttempt`, `sobolModelHttp`](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/patches/opencode/0002-model-attempt.patch).

Для внешнего эффекта используется отдельный witness: настоящий изолированный сервис с durable idempotency key, digest, счётчиком физических вызовов и уникальных эффектов. Он может применить свой тестовый эффект и оборвать ответ. Он не пишет в Соболь, не выдаёт grants и не подменяет MCP/runtime. Existing `mcp_witness.py` полезен как образец прозрачного forwarding и хеша фактического PNG; это другой witness, не готовый effect service. [mcp_witness.py](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/native-smoke/mcp_witness.py).

## 4. Время и стоимость

Logical clock управляет release barriers и последовательностью fixture-ответов. Например, обе ветви должны войти в физический provider request, после чего seed определяет порядок освобождения барьеров. Это даёт повторяемую причинную последовательность без требований к случайному OS scheduling.

Реальные transport timeout, cancellation, auth expiry, subprocess termination и performance измеряются настоящим monotonic clock. Нельзя ускорить таймер теста и назвать это измеренной задержкой runtime. Для timeout-профиля provider действительно удерживает соединение дольше рабочего deadline; receipt сохраняет реальные длительности и причину.

В текущем `delegation.ts` срок grant проверяется через `SELECT unixepoch()` и SQL triggers. Одной подмены JavaScript `Date.now` недостаточно. Виртуальные domain deadlines допустимы только после общего trusted clock seam для handlers **и** SQL checks; до него такой профиль получает `BLOCKED`. Обычные E2E оставляют auth/SQL время реальным. [delegation patch](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/patches/t3/0008-scoped-delegation.patch).

Номинальный `fixture.nominal.v1` использует тестовую метку `XTS` и целые minor units: `inert` — 1 за входной token и 4 за выходной, `inert-alt` — 1 и 2. При usage 17/5 это 37 и 27 условных единиц. Это **не стоимость модели и не денежный платёж**. Provider charge всегда ноль. Root budget 100000; эксперимент получает 20000 только переносом из существующего доступного лимита. Потерянный ответ удерживает консервативный резерв; unknown не превращается в бесплатный вызов. Текущий native учёт `maxModelAttempts`/delegation units и proposed nominal money oracle различаются явно. [native model admission](https://github.com/dimkk/sobol5/blob/d4520384715425f2e4af4e73fb1b10225d4fd919/platform/greenfield/patches/t3/0002-sobol-model-admission.patch).

## 5. Три полных продуктовых сценария

### E2E-01 — от установки до принятого ремонта

На пустой установке владелец проходит native authentication, открывает настоящий Office, создаёт paused организацию и структуру. Он создаёт поручение с frozen input и критериями shared tally: каждый click добавляет один hit; два независимых браузера видят общую сумму, сохраняют разные identities и результат после Node restart.

Хранитель через свой настоящий native MCP делегирует ограниченную работу исполнителю. Product activation создаёт привязку и допускает исполнение в рамках существующего grant. Provider сначала предлагает валидный неверный план, а реальный build даёт дефектный артефакт. Отдельный reviewer на новой frozen копии воспроизводит проблему двумя браузерами и публикует signed rejection. Producer не получает права принять себя.

Feedback поступает в реальный native continuation. Следующий физический request должен содержать точные signed observations, plan revision/digest и PNG. Provider заранее заданным способом исправляет строку; запрещённая команда остаётся запрещённой. Это проверка транспорта и исполнения ремонта, не качества мышления. Второй reviewer заново проверяет неизменяемый результат, включая restart. Только его связанный с точным tuple receipt переводит результат в accepted. Office/MCP/API показывают один fixed readPoint. Существующий `RepairModel` служит исходным материалом, но полный многошаговый цикл с продуктовым созданием организации и feedback continuation ещё должен быть реализован.

### E2E-02 — история и параллельный эксперимент

Организацию доводят до running обычными командами. Создаётся поддержанный checkpoint модуля исследований; независимый модуль продолжает работу. В Office владелец выбирает прошлую точку, переключает L1/L2/L3 и Claw3D/2D, дважды воспроизводит её с разными скоростями. Проекции совпадают; provider/witness счётчики не меняются; Live продолжает существовать отдельно.

Советник реальным native MCP читает этот срез и делает fork **точного checkpoint**. Ответ намеренно теряется после commit; повтор с тем же authenticated principal/requestId/intent должен вернуть тот же receipt и одну ветвь. Fork не копирует active authority. Затем отдельными командами советник выбирает разрешённую модель/стратегию и выделяет часть существующего бюджета. `scope.resume` сначала готовит свежий native binding под заранее разрешённым envelope, затем снимает fence.

Два реальных запроса должны перекрываться по monotonic intervals. Pause из Office отражается в MCP и запрещает новые admissions; уже допущенная работа остаётся учтённой. После явного resume сохраняется накопленный бюджет. Результаты независимо принимаются, сравнение закрепляет два readPoint и отделяет общий расход от incremental. Советник предлагает вариант; только владелец переносит выбранный принятый артефакт, без слияния полномочий и всего состояния ветвей.

### E2E-03 — авария и другая машина

Внешний witness действительно применяет разрешённый тестовый эффект, но теряет ответ. В Соболе остаётся unknown outcome. Владелец останавливает новые admissions всей организации, дожидается согласованного учёта in-flight и создаёт host-sealed checkpoint: graph/history, plans, decisions, inputs/criteria, signed reviews, точные workspace trees, артефакты, transitive Git closure, обязательства и portable context. Native fidelity указывается отдельно; неподдержанная точная native-сессия не объявляется восстановленной.

После запечатанного export выполняется настоящий SIGKILL. Отдельный вариант прерывает реальный transaction до commit и проверяет атомарность. На второй независимый host передаются только bundle, manifest и отдельно доверенный digest. SQLite, source Git directory, runtime home, grants и приватные ключи не передаются. Повреждённый bundle и bundle с пропущенным transitive объектом отклоняются без частичного target.

Новая установка восстанавливает semantic identity, origin и ссылки, выдаёт новые instance IDs и остаётся paused/unfunded. Replay не вызывает эффектов. Независимая проверка восстанавливает local trust к историческим verdicts. Unknown effect сверяется с witness и не повторяется. Полноценная production activation требует отдельного owner cutover, доказанного source fence, нового activation generation и свежих grants; это не обычное экспериментальное resume. После него реальный native turn работает на восстановленных bytes/capsule, а поздний ответ старого generation отвергается. Same-host round trip остаётся диагностикой, не `E2E-03 PASS`.

## 6. Один смысл через API, MCP и Office

Каждый сценарий запускается в трёх свежих мирах с эквивалентными effective grants. `surface=variant` меняет способ owner-действия; автономные advisor/keeper действия всегда проходят настоящий OpenCode → MCP. Harness не выдаёт owner token за credential советника.

Сравниваются нормализованные domain projections, связи origin, digests, ресурсы, rejection reasons, lifecycle receipts и относительный причинный порядок commits. Runtime IDs связываются явной биекцией по событиям создания; нельзя просто удалить все IDs и скрыть collision. Порты, абсолютные пути и реальные timestamps нормализуются отдельно. Channel, principal binding, transport session/trace и дополнительные read audit Office закономерно отличаются и сохраняются в evidence. Для проверки cross-transport retry используется одна установка и один principal; три независимых мира не доказывают эту идемпотентность.

## 7. Generated sequences, shrinking и критерий готовности

`GEN-ORG-01` использует фиксированный `xorshift32-v1`, упорядоченный набор допустимых действий, максимум 40 команд, 32 узла, четыре concurrent turns и 24 attempts на поручение. Генератор строит позитивные шаги из наблюдаемых preconditions и отдельно отмечает ожидаемые negative действия. Маленький immutable oracle — только независимая проверка смысла; он не обслуживает запросы продукта.

После каждого значимого шага проверяются `INV-01…INV-11`: replay equality; неизменность источника; remap links; idempotency; atomic crash; права только сужаются; budget conservation; replay без effects; pause без новых admissions; независимая приёмка; согласованность Office/MCP/native. Конкретные IDs совпадают с общей тестовой архитектурой пакета.

Shrinker удаляет независимый suffix/шаг, уменьшает лишнее поддерево, payload и число faults. Он обязан сохранить failing invariant, error signature и предпосылки: две стороны race, отдельного reviewer, две машины, нужный grant и реальный transport boundary. Каждый кандидат воспроизводится на новой установке; SQL для сокращения сценария не редактируется. Результат содержит исходный seed, раскрытую и минимальную последовательность, расписание барьеров, версии source/scripts, identity map, canonical receipts, projections, wire hashes, witness ledger, signed evidence и реальные длительности.

Пакет проверен только как **JSON-дизайн**: синтаксис, схемы, ссылки, уникальные scenario/step IDs, topology и закрытый список операций. Runtime/installation/provider/Office/restore сценарии не запускались. Gates `G-01…G-06` явно определяют недостающую реализацию; отсутствие capability должно давать `BLOCKED`, а не автоматический fallback на mock. Текущая работа не реализует отдельную будущую поставку Firewall/crypto: использует существующие native auth/grants/signatures и оставляет совместимые contracts/hooks для следующего архитектурного пакета.
