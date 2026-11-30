# ADR: T3 и OpenCode как версионированные зависимости Соболя 5

**Статус: PROPOSED — решение ожидает согласования владельцем. Реализация миграции не начата.**

Дата: 30 ноября 2026. Программа: [issue #11](https://github.com/dimkk/sobol5/issues/11). Интеграция: [PR #23](https://github.com/dimkk/sobol5/pull/23). Новый запрет на слияние: [поручение в #11](https://github.com/dimkk/sobol5/issues/11#issuecomment-7281680020), [отметка в #23](https://github.com/dimkk/sobol5/pull/23#issuecomment-7281681903).

Этот документ — независимый аудит и конкретное предложение для решения владельца. Он не объявляет существующий продукт принятым, не утверждает наличие ещё не созданного extension API и не разрешает миграцию самостоятельно.

## 1. Предлагаемое решение

Соболь владеет предметной логикой, контрактами, политиками, приёмкой и Office. T3 остаётся внешней версионированной зависимостью и владеет общим provider inventory/lifecycle. Цикл модели, инструменты и native session принадлежат выбранному штатному provider runtime. OpenCode сохраняется как закреплённый внешний execution provider; Соболь не создаёт параллельного agent loop и не связывает предметное ядро с конкретным provider. Один устанавливаемый комплект собирается из нескольких закреплённых исходных компонентов.

Предлагается **вариант 2: закреплённый upstream T3 + минимальная проверяемая очередь патчей интерфейсов расширения + собственные пакеты Соболя**. Патчи не должны содержать организационные правила Соболя: они только открывают строго ограниченные точки подключения к native transaction, admission, outbox, lifecycle, migrations и authenticated transport. На этапе выделения кода сначала сохраняется текущая дельта без изменения поведения; сокращение и обобщение патчей — последующие отдельные шаги с регрессионной проверкой.

Вариант 1 — неизменённый T3 — остаётся предпочтительной конечной формой. На проверенном upstream commit не найден интерфейс, позволяющий стороннему модулю атомарно участвовать во всех необходимых native write/admission paths. Поэтому обещать выполнение всего Handoff 2 только через внешний MCP/RPC сейчас нельзя. Проверка существующих interfaces выполняется прежде каждого предлагаемого патча.

Вариант 3 — отдельный тонкий downstream — резервный способ сопровождения той же небольшой дельты, если очередь патчей станет непрактичной. Его создание требует отдельного решения. Форк не получает предметное ядро Соболя, маркетинговые доработки, собственный agent loop или собственный универсальный updater.

**До решения владельца PR #23 остаётся несогласованным для main.** Существующая integration сохраняется как источник кода и доказательств; её не удаляют, не переписывают и не превращают в новую исходную программу.

## 2. Что проверено и что изменилось в постановке

Основной source audit выполнен на `279c8411c5fd767212f4037cd58cad04d28379d4`, product tree `f859a83b8663fd3871e18135bb3f66a51278e8a9`. Проверенная более поздняя точка — `bbafb822fcbd2756d78c68d291cc17a37b8d921e`, product tree `ea223c2649979b6127972d14a98e9ab84548e2be`. Между ними менялись workflow, tree pin и тестовая fixture; проверенное runtime поведение не менялось. main — `afe6b59d5e48b510d474b3236394500fd3eaf281`.

[Handoff 2](https://docs.google.com/document/d/1eETMbtc5eRebK8GGOf7nx5h29R_3OmaWDhThWn6t5os) и APPLICATION_ARCHITECTURE действительно предписывали T3-derived product monorepo и AE1 mechanical import. Это объясняет реализацию, но **не доказывает отдельного человеческого согласования владельцем**. Комментарий под GitHub identity владельца также не доказывает происхождения согласования: connector публикует от связанной identity.

Новое поручение заменяет именно Handoff 2 §3 «Один репозиторий и build», положения APPLICATION_ARCHITECTURE об ownership/canonical source path и AE1 в части поглощения исходников T3. Остальные требования сохраняются. Исторические документы не редактируются задним числом. Новое поручение владельца имеет приоритет по source ownership; эта ADR фиксирует ограничение и предлагает способ исполнения, ожидающий согласования.

Архив Handoff 2: SHA256 `9b57a18272a35178933c03186a07af7204769f90ac942047d643ecffd47bd2cf`. Проверены все 80 записей FILES.sha256. [Инвентаризация программы](programme-and-evidence.md) отделяет реализацию, исторические инженерные PASS и текущую приёмку.

## 3. Главные результаты аудита

### 3.1. Масштаб импорта не равен необходимой доработке T3

Сравнение Git tree product с upstream `pingdotgg/t3code@c16ad0ce179d46c0ae335e6547e81d1cc3522fda`:

| Категория | Записей |
| --- | ---: |
| Upstream tree | 33 846 |
| Product tree | 34 034 |
| Побайтно совпадающие с upstream | 33 811 |
| Изменённые существовавшие upstream файлы | 35 |
| Добавленные файлы Соболя | 188 |
| Удалённые upstream записи | 0 |

Дельта 35 existing files составляет **608 добавленных и 27 удалённых строк** на audit SHA, включая три изменённых теста. Это вся дельта относительно upstream, включая доработки, существовавшие до #23; это не diff только PR #23 и не оценка будущего минимального patchset. 188 additions — 66 805 строк вместе с generated contracts/schema и тестами.

В product перенесены 24 504 записи справочных `.repos` (21 119 alchemy-effect и 3 385 effect), 106 записей marketing, 207 infra и 1 984 mobile. Это не установленный node_modules: найденные девять upstream fixture files с таким компонентом пути — тестовые данные. В дереве также есть symlinks/gitlinks; число записей не следует называть числом TS-модулей.

На bbafb GitHub показывает PR #23 с 34 194 changed files, +7 372 133/-15 858 строк. Эти числа характеризуют способ переноса дерева. **Необходимость владеть миллионами строк T3 не подтверждена.** Для перехода надо сохранить свои 188 additions и разобрать 35 host modifications, а не заново разрабатывать приложение.

### 3.2. Подтверждена сильная связанность с private internals

T3 EventSink прямо импортирует несколько модулей Соболя; собственные модули обращаются к private orchestrator/provider/SQL services и native projections. Office и контракты встроены в upstream namespaces. Это техническая связанность, которая требует адаптера и проверяемых extension seams. Она не доказывает необходимость хранить весь upstream внутри репозитория Соболя.

23 собственные миграции занимают глобальные числовые IDs 121–150. Проверенный upstream main дошёл до 120. **Коллизия пока не наблюдалась**, но следующая upstream migration может её создать. Уже применённые IDs нельзя просто перенумеровать. Нужны отдельный namespace и проверяемый переход существующей migration ledger без повторного выполнения. В текущем Migrations.ts уже есть assertV2MigrationsCanRun/skippedV2Migrations: несовпадение id/name вызывает BadState. Поэтому текущий тихий пропуск миграций не утверждается. Риск — коллизия и заблокированное обновление; при extraction нельзя потерять существующий fail-fast guard.

В восьми из 35 модифицированных paths upstream main уже отличается от базового pin. Это измеренный drift, а не восемь доказанных merge conflicts. См. [полную матрицу файлов и патчей](runtime-change-register.md).

### 3.3. Второй agent loop в проверенном пути не обнаружен

[OfficeActivationWorker](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/sobol/officeActivationWorker.ts) вызывает native ThreadLaunchService и OrchestratorV2.dispatch. [officeRuntime](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/sobol/officeRuntime.ts) и [EventSink](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/orchestration-v2/EventSink.ts) связывают предметные переходы с существующим EffectOutboxV2 в общей транзакции; задания исполняет native EffectWorker. officeNativeEffects наблюдает уже полученные tool events и записывает evidence — его нельзя считать final pre-effect guard. Это orchestration domain intents, а не собственный цикл модели.

В миграции сохраняются native command receipts, effect lanes, retries, provider sessions, interrupts и recovery. Ни sidecar orchestrator, ни второй polling worker, ни новый job scheduler для тех же native effects не добавляются. Отсутствие второго loop установлено для проверенных основных путей; это не формальная верификация каждого возможного кода репозитория.

### 3.4. Единая SQLite не означает одну таблицу событий

Организационные факты Соболя, T3 execution projections/events, OpenCode conversation store и Git versions имеют разные предметы владения. Наличие нескольких таблиц не означает конкурирующих источников истины. Опасность возникает, когда два writer независимо решают один и тот же факт, например состояние поручения, право исполнения или выделение бюджета.

У T3 есть native EventSink, receipts и outbox с общей транзакцией. Однако [upstream architecture](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/docs/internals/01_architecture.md) прямо описывает ограниченное окно event log; из него нельзя восстановить все projections с начала истории. Поэтому долговременная семантическая история организации — оправданное расширение Соболя. Её нельзя заменить обычным просмотром нативного журнала.

### 3.5. Текущая H2 поставка не принята

PR #22 уже merged в integration как `4d1f743...`; #31 продолжает ту же линию. Новые CI на bbafb проходят source/worker/OpenCode/Office-control, но Linux native job падает на отсутствующей `requests.valid.json` в prepared source tree; installed E2E skipped. Отдельная cutover проверка проходит host fencing и падает на retired-host-types. Итог остаётся HOLD.

Предыдущее `no such table orchestration_events` было вызвано неполной fixture, а не доказанным дефектом installed SQLite; bbafb эту fixture исправляет. Эти два конкретных дефекта можно исправлять до решения об архитектуре — без изменения ownership T3 и без ослабления assertions.

### 3.6. Stock OpenCode и guarded engineering profile нельзя считать эквивалентными без проверки

[Lock](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/platform/greenfield/candidate.lock.json) уже разделяет OpenCode upstream pin `7badd5f1ff817201dc1f46e6fe59b90d72dea32b`, stock product tree `0106f6a56ceeb8774a06bf78d33b85a0592cfedd` и инженерную очередь из 17 патчей с patched tree `e55eeecc4bcb39cbe3c24ba0c4808e89063d2134`.

Stock Office path резервирует envelope при запуске и сводит native turn usage после terminal state. Это не самостоятельное доказательство hard ceiling каждого физического запроса, retry или subagent. [settleOfficeNativeUsage](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/apps/server/src/sobol/officeNativeAdmission.ts) сохраняет reservation и usage_problem при невозможности settlement, но постфактум обнаружение перерасхода не предотвращает уже произошедший расход.

На native OpenCode plugin surface есть tool/session/idle/HTTP/MCP hooks. Они позволяют вынести большую часть инженерных удобств из ядра. Два свойства требуют отдельной проверки: mandatory fail-closed admission после последнего преобразования tool arguments и deny-capable gate перед каждым физическим model request. Их нельзя заменять рекомендацией в prompt, необязательным plugin callback или агрегатным отчётом usage.

## 4. Сравнение вариантов

| Критерий | 1. Stock T3 | 2. Upstream + минимальные патчи | 3. Тонкий downstream |
| --- | --- | --- | --- |
| Владение upstream продуктом | Нет | Нет; владеем зарегистрированной дельтой | Только downstream delta, не всей upstream функциональностью |
| Текущий объём H2 | Через проверенные interfaces пока не доказан | Достижим при сохранении existing transactions/guards и выделении seams | Достижим на тех же условиях |
| Общая транзакция domain + admission + native intent | Нужен доступный extension hook; remote RPC нескольких команд его не заменяет | Узкий typed hook в native writer | Тот же hook в downstream |
| Обновления | Минимальная стоимость при полной совместимости API | Детерминированное применение patchset + contract matrix | Регулярный rebase/cherry-pick upstream + та же contract matrix |
| Риск расхождения | Не исчезает при изменении API, но нет source delta | Контролируется patch register и upstream candidates | Выше организационный риск самостоятельной продуктовой ветви |
| Сохранение уже написанного | Возможно через полноценные extension surfaces | Максимальное: механическое выделение modules/adapters | Такое же; форк сам по себе не улучшает модульность |
| Решение сейчас | Предпочтительная цель, не обещанный готовый путь | **Предлагается владельцу** | Резерв; сейчас не создавать |

У варианта 2 нет второй альтернативной реализации. В репозитории Соболя один canonical source каждого собственного модуля. Сборка берёт точный T3 commit, проверенную очередь patches и версии собственных packages, создаёт временное композиционное дерево, собирает immutable runtime и кладёт его в один offline-installable комплект.

Временное дерево сборки не коммитится и не становится местом дальнейших правок. Успешный обычный build не обновляет pin, patchset, lock или fixtures автоматически.

## 5. Границы владения

| Область | Владелец исходников/фактов | Интеграция |
| --- | --- | --- |
| Организации, матрёшки, поручения, планы, оргграф, бюджет/делегация, policies, acceptance | Соболь | Собственные packages и таблицы в существующей SQLite через T3 writer |
| Семантическая история, lineage, namespace fork, checkpoints scope, accepted result transfer | Соболь | Domain ledger; native execution IDs только как references |
| Execution commands, runs, provider sessions, native receipts/outbox/recovery | T3 | Adapter к native services, без параллельного scheduler |
| Conversation messages, model/tool loop, provider retries/compaction | Выбранный native provider runtime, включая OpenCode | Native API/plugins; минимальный mandatory gate лишь если существующий API не обеспечивает контракт |
| Артефакты, знания, skills, workspace content | Git/content-addressed store | Exact OID/digest, immutable accepted versions |
| Office 2D/Claw3D, UX/selection/history/attention | Соболь | Native authenticated transport/connection lifecycle, отдельный UI package |
| Wire contracts и frozen 36-operation registry | Соболь | Один источник schema/types/fixtures; generated outputs сверяются |
| Базовые provider adapters, native tooling и MCP management | T3/OpenCode | Reuse; Sobol scopes уточняют authority конкретного поручения |
| Upstream marketing/infra/mobile и неиспользуемые targets | Upstream | Не входят в собственный source tree, patch ownership или release gates Соболя |

Форма packages — проектное предложение, не уже существующий SDK: `sobol-domain`, `sobol-contracts`, `sobol-policy`, `sobol-acceptance`, `sobol-office`, `sobol-t3-adapter`, `sobol-qualification`. Возможен monorepo **только этих собственных компонентов**.

Domain packages не импортируют `apps/server/src`, provider-specific strings или private T3 migrations. Такие зависимости локализуются в одном versioned adapter. Модель описывается capabilities и limits; Qwen repair experiments и специальные local profiles остаются явно инженерными fixtures, не предметными правилами.

### Правило единственного источника истины

Для каждого факта документируется один writer. Domain revision/authority/budget/acceptance — Соболь внутри native writer transaction; execution lifecycle и общий provider catalog — T3; transcript — выбранный native provider; content — Git. Cross-domain links имеют generation/epoch/IDs. Office state — проекция и UI selection, не самостоятельная БД. Notifications доставляют информацию о commit; после пропуска подписчик перечитывает durable state.

Транзакционная граница для управляющей операции: auth/current grant → expected revision/CAS → idempotency key + canonical input → domain decision/events/projection → native outbox intent → receipt/commit sequence. Всё, что должно быть атомарным, коммитится на одном SqlClient/connection в одном T3 процессе. Внутри writer transaction нет сетевых или файловых I/O. Действия, изменяющие внешнее состояние, запускаются после commit штатным effect worker. Read-only preflight и проверка immutable Git/content-addressed objects могут выполняться вне транзакции до неё; результаты связываются с digest/revision/generation, а authority, CAS, binding и изменяемые preconditions повторно проверяются внутри транзакции.

Transaction/admission hooks — доверенные модули установленного комплекта, закреплённые digest и проверенные при bootstrap. Это не API для загрузки произвольного кода моделью или недоверенным MCP-клиентом. Клиент не выбирает writer, SQL, principal или hook; native auth остаётся источником identity. Missing/incompatible required module закрывает admission.

Повтор с тем же key и тем же input возвращает тот же outcome. Иной input с тем же key отклоняется. Unknown external effect не становится «не было эффекта» при replay, fork, retry или rollback. Нет сетевого dual write Соболь-БД → T3-БД.

## 6. Какие изменения T3 действительно нужны

Полная inventory 35 файлов находится в отдельном [реестре](runtime-change-register.md). Ниже обязательные семантические точки, а не обещание конкретного количества будущих patches.

| Точка | Зачем нужна | Почему существующего внешнего interface пока недостаточно | Upstream-кандидат |
| --- | --- | --- | --- |
| Transaction participant / domain admission | Атомарно связать current scope, budget reservation, native run/session, semantic факт и outbox | MCP/RPC вызывается вне внутренней транзакции; observer после commit оставляет race | Generic transactional command/admission participant без Sobol types |
| Effect registration/lifecycle | Выполнить уже committed domain intent через native lane, retries, crash recovery | External polling создаёт второй worker и иные правила повторов | Typed effect handler registry, existing worker остаётся владельцем |
| Retention/pinning | Сохранить нужную историю, lineage и data closure при compaction | Native log bounded; внешняя копия сообщений не фиксирует атомарную boundary | Generic retained-record/pinned-revision policy с проверкой GC |
| Migrations namespace | Не столкнуться с будущими native IDs; общая согласованная schema startup | Existing manually edited list глобальный | Extension migration namespace/checksum/dependency ordering |
| Trusted session context / final admission | Scope конкретных org/branch/order/thread/session/epoch до запуска и при изменении полномочий | Client-supplied context и разовая проверка при подключении недостаточны | Typed trusted context + fail-closed hook at actual dispatch |
| Authenticated RPC/MCP extension registration | Один фасад, native auth/connection/notifications и scoped 36 methods | На pin routing/types вручную зашиты в upstream файлы | Generic namespaced authenticated registry/context propagation |
| Durability/configuration seam | Сохранить согласованный режим SQLite и crash guarantees | Произвольный флаг без подтверждённой durability модели не заменяет контракт | Проверенная опция durability/extension requirements |

При approved feasibility pass для каждой строки фиксируются: exact existing API и caller order, минимальный failing contract test, невозможность удовлетворить тест без изменения host на конкретном pin, минимальная proposed patch, reviewer, upstream issue/PR, removal condition. Если native interface проходит тест — patch не добавляется.

UI links/routes, barrel exports, генерация route tree, names of own contracts, собственные handlers и бизнес-правила **не являются достаточной причиной расширять ядро**. Они остаются пакетом Соболя и composition configuration. Upstream не должен узнавать, что такое матрёшка, критерии приёмки Соболя или его бюджетные правила.

## 7. Граница OpenCode

Stock OpenCode сохраняется по точному SHA и binary digest. Общий каталог providers/models Соболь получает через T3 ProviderRegistry/nativeSelectionCatalog. В профиле OpenCode используются его штатные sessions, tools, permissions, MCP, retries/compaction и transcript; другие поддерживаемые native providers остаются за тем же capability-based adapter contract. Рабочие инструменты не урезаются ради того, чтобы тестовый engineering profile был легче контролировать.

17 historical patches классифицируются в [реестре](runtime-change-register.md): guard/model-attempt seam; custom tool/browser/plan; local model fixtures; provenance/idle/acceptance; bound MCP. Отдельное наличие patch в lock не означает его участие в stock product path.

Для production обязательна квалификация final tool arguments и всех effect-producing paths: native tool, custom/plugin tool, MCP tool, shell/PTY, subagent/delegation и provider retry/auxiliary calls. Scope проверяется при исполнении, а не только при выдаче токена; pause/revoke/source retirement должны остановить новые допуски. Retried физический запрос получает собственный reservation/attempt identity. Unknown charge остаётся reserved/reconcile.

Если native hooks гарантируют эти свойства — переносим policy в plugin без core patch. Если hooks optional/unloadable, допускают позднее преобразование аргументов или не могут отказать перед физическим request, минимальный обязательный core hook сохраняется и предлагается upstream. Нельзя объявить этот контракт закрытым на основании одного успешного детерминированного запроса.

## 8. Обновление T3/OpenCode и откат

Это **проект процесса**, а не созданная automation или разрешение автоматического production update.

1. Ежедневное обнаружение новых upstream releases/commits и security updates создаёт запись кандидата. Плановое окно квалификации — раз в неделю; срочные исправления оцениваются отдельно. Pins production не меняются от факта обнаружения.
2. Update PR фиксирует upstream SHA, dependency lock, patch hashes, adapter/domain/contracts versions, schema/launcher/protocol versions, OpenCode stock/guarded profile, toolchain и runtime/OCI digests. Branch head или floating tag не является release identity.
3. Чистая сборка проверяет base-tree identity, применение patches без fuzz, generated schema/routes, absence of private imports outside adapter и diff allowlist. Несовместимость stops candidate; автоматическое удаление failing assertions/guards запрещено.
4. Контрактная матрица выполняется на текущем и кандидатном runtime: auth/scope revocation/CAS/idempotency; rollback all-or-none; duplicate/late/missing acknowledgements; retained history/GC; snapshot-tail/reconnect/read-your-writes; pause/resume; fork four scopes and ID remap; new model/funding/grants; unknown external effects; same-artifact acceptance/transfer; native MCP/tool parity; physical budget retry paths. Отдельный regression gate проверяет обычный T3 thread без Sobol metadata, обычный OpenCode instance без engineering variables и другой поддерживаемый native provider: сохраняются штатные tools/MCP, auth и lifecycle; Sobol policy не навязывается чужим unmanaged sessions.
5. Прогоняет native migrations на копии реальной схемы, old→new, interrupted migration, crash before/after commit, старый client/launcher against new runtime. Numbers alone не доказывают schema compatibility; migrations имеют checksums и exact provenance. Отдельный обязательный тест: старая БД содержит Sobol migrations121–150, а candidate upstream вводит собственные121/122. Обе новые native migrations должны выполниться ровно один раз, исторические Sobol migrations — не повторяться. Native migrator использует MAX(recorded migration_id); active cursor не должен определяться чужим namespace. Разрешён проверяемый перенос активных migration metadata с immutable adoption mapping исходных ID/checksum/provenance, без переписывания domain events.
6. Квалифицирует неизменённые Handoff E2E-01/02/03 (4387/8017/9001), 11 invariants и 146 gate entries. Required skip — HOLD. Независимый runner получает собранные bytes, не пересобирает subject; signed receipt связывает source+artifact+tests+limitations.
7. Только после gate публикуется выбранный immutable kit, сохраняется предыдущий. Offline install содержит runtime, OpenCode, Office assets, selected worker image, contracts/manifest/SBOM/restore tools. Он не требует online package resolution.
8. Установку и trial использует **native T3 launcher**: pending record, stop old writer, consistent SQLite snapshot, migration/preflight, prepared, durable commit, activation. Соболь добавляет свою compatibility evidence и lifecycle participation, а не переписывает updater.

[Native update design](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/product/docs/internals/07_server-updates.md) уже определяет snapshot SQLite main/WAL/SHM, activation gate и rollback неуспешного trial. Но эта snapshot **не охватывает** OpenCode storage, Git/workspaces и attachments. Перед поддержанным cross-component checkpoint требуется quiescence, подтверждённая closure и закреплённые content hashes; незавершённые effects требуют reconciliation.

**Откат до activation commit:** остановить failed trial, восстановить согласованный snapshot и exact previous runtime. **После принятия новых команд:** не восстанавливать старую БД молча — это потеряет committed facts и может повторить внешние действия. Нужен backward-compatible binary rollback на текущих данных либо explicit repair/reconciliation/forward fix. Source host retirement и monotonic fence не откатываются обычным database backup; stale restored source обязан остаться неавторизованным. Для всех сценариев доказывается один активный writer/host, а не только успешный старт процесса.

Историческая A→B→A квитанция проверяла три owner decisions при нулевых active bindings/attempts/reservations. Она сохраняется, но не доказывает новый rollback активной организации.

## 9. План перехода с сохранением кода

Каждый этап — отдельный reviewable increment. До начала этапа 1 требуется согласование этого ADR. Сроки оцениваются после approved feasibility contracts; оценка по числу импортированных строк была бы недостоверной.

| Этап | Работа | Критерий выхода / обратимость |
| --- | --- | --- |
| 0. Recovery и hold — сейчас | Зафиксировать exact refs/locks, историю, открытые PR и immutable evidence; не трогать implementation | Есть recovery ref, документы, machine-readable snapshot; #23 не merged |
| 1. Доказать extension boundaries | 35-file/17-patch ledger; native API attempt по каждому seam; tests для missing guarantees | Owner-reviewed delta register; не создаётся второй runtime |
| 2. Выделить собственные packages | Переместить domain/contracts/Office/qualification без смены алгоритмов; adapter содержит private imports | Один canonical source; behavior/tree manifest parity; старый integration сохраняется |
| 3. External composition | Точный upstream + зафиксированная исходная delta + own packages собираются вне git source tree | Same contracts and behaviors; сравнение generated assets, schema и independent receipts |
| 4. Сократить и обобщить delta | По одной группе убрать convenience patches, вынести generic hooks, предложить upstream | До/после по одной семантике; каждый removed patch покрыт native-interface evidence |
| 5. Upgrade/restore qualification | Namespaced migration transition, включая old Sobol150 → new upstream121/122 без silent skip; actual old→new/failed-trial, native-provider storage closure, host fence | Все invariants, негативные controls и E2E на exact composed kit |
| 6. Независимая приёмка | Другой исполнитель/runner проверяет artifact, auth/budgets/fork/Office/MCP/offline/cutover | Signed verdict с digest и без required skips |
| 7. Сверка с планом и решение | Mapping каждого original requirement и каждого removed/retained patch к результату | Владелец видит scope/evidence/deviations; merge/release решение отдельно |

Механическое выделение не требует переносить данные установленной организации и не разрешает переписать events/IDs. Schema changes оформляются отдельно. Исторические fixtures, эксперименты Qwen, negative controls, signed receipts, original patch ancestry и failed runs сохраняются со своими SHA.

Старые patches T3 из main/#21 используются как provenance, а не накладываются поверх product вторично. #30 нельзя сливать вслепую: большая часть его runtime content уже перенесена. У #27 остаётся отдельно установленный unique witness-key fix; это допустимый функциональный трек до архитектурного решения.

## 10. Что согласовывает владелец

Предлагается согласовать:

1. Вариант 2 и границы владения выше; stock dependency остаётся целью.
2. Исследование и реализацию только минимально доказанных generic seams, с сохранением shared transaction/native runtime/guards.
3. Поэтапную миграцию без сокращения Handoff 2 и без переписывания истории.
4. Обязательную независимую квалификацию exact kit и итоговую сверку плана.
5. Отдельное решение для thin downstream, если оно понадобится.

**Не утверждено этим документом:** merge #23, реализация архитектурной миграции, production cutover, платный inference, новый Firewall/криптохранилище или замена полного H2 на демонстрацию. Уже разрешённые диагностика/приёмка/функциональные исправления продолжаются с сохранением evidence.

## 11. Ограничения самого аудита

Это source/architecture/evidence audit, не новая end-to-end квалификация продукта. Ветки меняются параллельно; выводы имеют exact SHA. В ходе работы среда выполнения стала недоступна; GitHub-чтение/документационная фиксация продолжены через connector. Новые большие бинарные архивы не пересобирались и не переносились. Recovery manifest честно отмечает промежуточные Actions artifacts, для которых постоянная копия ещё не подтверждена. Ссылки и hashes сами по себе не заменяют сохранённые bytes.

Полный restore entrypoint: [README](README.md), [recovery.json](recovery.json), [preservation.json](preservation.json), [программа и доказательства](programme-and-evidence.md), [реестр изменений](runtime-change-register.md).
