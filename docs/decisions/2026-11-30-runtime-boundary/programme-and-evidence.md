# Восстановление программы, приёмки и незавершённых работ

Дата: 30.11.2026. Основной source audit — 279c8411c5fd767212f4037cd58cad04d28379d4; более поздняя проверенная integration — bbafb822fcbd2756d78c68d291cc17a37b8d921e. Это срез, а не обещание состояния будущего HEAD. [ADR](ADR.md) имеет статус PROPOSED.

**Действующие работы уточнены при финальной сверке:** [PR32/33, обновлённый29 и их CI](latest-work.md). Таблица ниже сохраняет исходный срез; позднее дополнение имеет приоритет для очереди ещё не слитых работ.

## Источники

- [Issue #11](https://github.com/dimkk/sobol5/issues/11) и все девять исходных комментариев до нового архитектурного дополнения.
- [Handoff 2](https://docs.google.com/document/d/1eETMbtc5eRebK8GGOf7nx5h29R_3OmaWDhThWn6t5os).
- [Архив контрактов, макетов и тестов](https://drive.google.com/file/d/11bKeMD5L9JY40EDKLUoWA_DZrPLTnc2T/view): 4 211 543 байт; SHA256 9b57a18272a35178933c03186a07af7204769f90ac942047d643ecffd47bd2cf; все 80 FILES.sha256 проверены.
- [WORKLOG](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/WORKLOG.md), [программа](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/docs/programme.md), [lock](https://github.com/dimkk/sobol5/blob/bbafb822fcbd2756d78c68d291cc17a37b8d921e/platform/greenfield/candidate.lock.json), native source, CI jobs/logs, immutable qualification receipts.

Наличие функции в WORKLOG не считается её независимой приёмкой. Исторический PASS действует на свой subject SHA/digest и заявленный scope.

## 1. Две линии работ и открытые PR

| Объект | Точное состояние |
| --- | --- |
| main | afe6b59d5e48b510d474b3236394500fd3eaf281; #19–21 уже merged |
| #23 | Open/draft; head при начале чтения 71d7392, затем 279c841, последняя проверенная точка bbafb822; не merged в main |
| #22 | Уже merged **в integration**, merge 4d1f743309933f741ba3c9d6fcd9bd333f106f7a; не создавать повторно |
| #31 | Продолжение installed acceptance; merged в integration; head 369aa3ed60aa7efa5d3bd51d8e27e718c2704207 |
| #25 | Frozen typed contracts; merged в integration; head e67eca9127b2693fe1f99ddee23ead1d66437b17 |
| #27 | Open; head e83196d6bbbc871d79867b8a65a0598a1576701c не ancestor bbafb; остался один unique commit поверх общего b341b8d |
| #30 | Open; head f45f8e7527e9b63e93f07f78b55476017ac8c1ac не ancestor bbafb; основные runtime fixes уже перенесены иначе |
| #29 | Open qualification branch; base work/h2-control-facade, а не main/integration; последнее прочитанное head 19d8f8de9a0317bb9aefd9abb06847a165ebc951 |
| Проектирование | Исходный нормативный bundle и его reviews сохранены; отдельного более нового design PR, отменявшего monorepo, до текущего поручения не обнаружено |

**#27 не следует считать полностью неинтегрированным.** Последний e83196 исправляет signedObservation: вместо первого PEM использует набор installedVerifierKeys, требует одну matching signature и добавляет multi-key/duplicate-public-key negative controls. Это оставшийся самостоятельный функциональный fix.

**#30 нельзя повторно применять целиком.** В f45 и integration279 файлы RpcInstrumentation.ts, runtimeLayer.ts, contract json.ts и provider driver.ts byte-identical. Owner-cutover validation присутствует с более поздним effect-evidence code. Есть перенесённые и переработанные patches; старый candidate.lock нельзя возвращать поверх нового. Проверять patch-equivalence и фактический diff перед продолжением.

## 2. Исходная программа A1–R1

| Пакет | Реализовано и исторически подтверждено | Остаток / граница доказательства |
| --- | --- | --- |
| A1 | Native T3→OpenCode, Chromium, локальная model boundary, отрицательный final tool guard; #1/#9 | Не означает приёмку H2 или реального production cutover |
| A2 | Frozen product, independent signed review, заранее определённый defect→repair→recheck; #20 bounded continuation в той же native session | Scripted engineering repair и самостоятельное исправление моделью — разные результаты; описанные три попытки Qwen 2B не закрыли capability claim |
| A3 | Сопоставимый protocol и проверенные transports, отдельные Fresh Sobol/Superpowers trials | Полный Bolt/OpenCode/Соболь experiment на одинаковом задании/модели не доказан; платный путь требует отдельного бюджета |
| B1/B2 | Semantic history в T3 SQLite, 11 org scenarios, historical membership/subtree, paused fork, remapped IDs, signed portable results | Новый Office/MCP/installed path должен получить собственную квалификацию |
| C1 | Git homes, identity/provenance, versioned knowledge/skills, workspace restore, model/context boundaries | Portable/native/semantic closure должна оставаться явной; hidden model state не обещается |
| D1 | Две реальные sibling sessions, parent agreement, limited delegation/budget, health failure→один child→independent review (#21) | Новые H2 entrypoints обязаны сохранить policy/identity/budget guards |
| E1 | Историческая discovery: 82 паспорта/8 pinned repositories, 164 ссылки; 84 из 106 связей подтверждены, 22 расхождения сохранены | Для действующей установки нужна отдельная полная сверка внешних обязательств |
| E2 | Закрытая репетиция Git+SQLite/WAL, replay/import, writer fence; #19 migration evidence | Реальный production cutover не разрешён без принятой сверки и решения владельца |
| L1 | Offline engineering kit, WAL restore, bounded A→B→A, независимая установка; старые Releases | Новые migrations и active-session lifecycle не покрываются автоматически |
| X1 | Синтетические отчёты/CSV/XHTML проверены независимым runner | Реальные разрешённые предметные данные и принимающий по делу остаются отдельным gate |
| R1 | Exact-subject gate, signatures, negative controls wrong/stale bytes; 75 criteria старого профиля | Рабочий gate не равен положительному verdict; H2 требует 146 criteria |

Эти сведения не сокращают исходную программу и не переписывают отрицательные модельные эксперименты как успех.

## 3. Handoff 2

| Шаг | Что есть | Текущий статус |
| --- | --- | --- |
| H2-01 | Exact import T3, tree/lock provenance, воспроизводимый source/build path | Механически выполнен; ownership form теперь оспорена и приостановлена |
| H2-02 | Frozen 36-operation registry, typed contracts, canonical facade/native writer; 166 contract tests на своих SHA | Частично: installed business parity всех операций ещё не принята |
| H2-03 | Native MCP/Office transport, bootstrap/current grants, stock OpenCode route; один physical HTTP regression | Частично: это не полный E2E-01 и не весь physical admission matrix |
| H2-04 | Fixed history cuts, receipts/feed, reconnect/stale selection, native URI subscription и revoke | Частично: требуются exact installed two-client races/latency/queue/admission checks |
| H2-05 | Office 2D/Claw3D, постоянные сущности, L1/L2/L3/forms/plans/history; Chromium, WebGL loss | Частично: полные UX/accessibility/no-WebGL/mobile flows и installed stress/soak остаются gates |
| H2-06 | Historical unfunded paused fork; explicit configure/funding/resume; compare; signed acceptance и selective transfer | Частично: полная E2E-02 на одном exact artifact не закрыта |
| H2-07 | Native test/property/mutation harness; deterministic provider; frozen 80+36+30 entries | Частично: наличие test assets не равно всем 11 invariant proofs и подписанному dossier |
| H2-08 | Linux packaging, intermediate kit, независимые receivers, export/restore/retirement controls | HOLD: final exact-installed E2E/restore/cutover/skips не закрыты |

Измерение 500 мест 43,20 FPS вместо 7,37 на одном SwiftShader profile сохраняет собственную performance scope. Это не универсальное обещание производительности всех машин.

### Все 36 операций сохраняются

15 queries: capabilities.get; organization.get; entity.get; workOrders.list; plan.get; dependencies.list; resources.get; attention.list; events.read; checkpoints.list; branches.list; compare; acceptance.get; artifact.get; operation.get.

21 mutations: organization.create; workOrder.create/update/assign/delegate; plan.set; structure.change; dependency.change; scope.pause/resume; checkpoint.create; branch.fork/configure; budget.allocate/adjust; state.export/restore; result.transfer; acceptance.request/record; decision.record.

### Обязательные пользовательские возможности

Permanent inactive identities; arbitrary nested modules/subtree; L1/L2/L3/Lot Map; shared selection между scene/tree/graph/table/inspector; полноценный 2D без WebGL; readonly historical replay без model/tool/external effects; live attention; staged receipt/error UI; owner grants/funding и запрет их mint моделью; отдельные configure/funding/resume; неизменность source branch; актуальные права при чтении старой истории; compare общего прошлого и новых затрат; перенос только принятого результата; verified content closure; unknown-effect reconciliation; persistent host retirement и отказ старому host после restart; независимая приёмка exact bytes.

### Три E2E без сокращения

- **E2E-01 / seed 4387:** clean install → Office provisioning → task/delegation → native execution → observed defect → repair → independent reviewer фактических bytes/signature.
- **E2E-02 / seed 8017:** historical Claw replay → module fork → scoped MCP experiment → model/budget authorization → parallel branches → owner pause/resume → independent acceptance → compare/selective transfer.
- **E2E-03 / seed 9001:** whole-org checkpoint → actual crash → другой clean host → paused verified restore/reconcile → durable source fence → owner activation/fresh grants → safe continuation; отрицательный restart/credential тест прежнего host.

## 4. Доказательства по точным SHA

[Независимая trace matrix](https://github.com/dimkk/sobol5/blob/279c8411c5fd767212f4037cd58cad04d28379d4/platform/greenfield/qualification/handoff2/independent/trace.json) относится к b754323900d5e867b1a3f5cb5898dbcf773c9db9: **3 observed, 45 partial, 27 open, 5 hold из 80**. Это не процент текущей готовности. Observed: UT-05, CON-01, FAULT-02; hold: E2E-01/02/03, BR-04, LIFE-01.

Current gate — 146 = 80 normative + OF36 + MC30. Положительный полный exact-current execution index не обнаружен. Первоначальные negative controls меняли observations; более поздние source mutation controls имеют отдельную scope. Нельзя задним числом объявить старую trace полным mutation PASS.

| SHA / CI | Результат |
| --- | --- |
| 4d1f743 / [46437935965](https://github.com/dimkk/sobol5/actions/runs/46437935965) | Source/worker/OpenCode/Office-control PASS; native FAIL, install step и отсутствие runtime-closure.json. Installed Office/cutover/offline/recover skipped |
| 71d7392 / [46440606687](https://github.com/dimkk/sobol5/actions/runs/46440606687) | Native FAIL на prepared requests.valid.json; Office-control FAIL на неполной SQLite fixture; installed jobs skipped |
| 279c841 / [46440863008](https://github.com/dimkk/sobol5/actions/runs/46440863008) | Source/worker/OpenCode PASS; native и Office-control FAIL; installed jobs skipped |
| bbafb822 / [46441232955](https://github.com/dimkk/sobol5/actions/runs/46441232955) | Source/worker/OpenCode/Office-control/native-business-mutations PASS; native [141926501230](https://github.com/dimkk/sobol5/actions/runs/46441232955/job/141926501230) FAIL на prepared requests.valid.json; installed E2E/offline/recover и downstream independent jobs skipped |
| bbafb822 / [46441233000](https://github.com/dimkk/sobol5/actions/runs/46441233000) | Host-fencing PASS; retired-host-types FAIL |
| 468eb516 / [46436821918](https://github.com/dimkk/sobol5/actions/runs/46436821918) | Есть runtime/OCI artifacts; независимая offline установка FAIL на unsupported @opencode/ai/providers/openai-compatible; не accepted H2 |

Дополнительные workflow на bbafb проходили, но не заменяют failed required pipeline. bbafb исправил отсутствие native table в fixture и добавил fixture sparse path в отдельный workflow; prepared Linux layout defect ещё наблюдался.

## 5. Что можно продолжать до архитектурного согласования

1. Исправлять explicit fixture-root/package и полный native migration setup тестов, не ослабляя assertions.
2. Разобрать retired-host-types по текущему source, сохранив реальные fencing checks.
3. Рассмотреть оставшийся #27 witness-key fix и его негативные проверки.
4. Продолжать независимые проверки exact bytes, diagnostics, recording failed runs.
5. Архивировать исторические artifacts с исходными hashes и статусом; не пересобирать под тем же именем.

Нельзя до согласования: сливать #23, начинать extraction/новый fork/updater/runtime, менять source ownership как fait accompli, сокращать H2, уничтожать старые branches/fixtures/receipts или автоматически приписывать прошлые PASS новому kit.

## 6. Сохранность и восстановление

Recovery branch: [recovery/h2-architecture-hold-20261130](https://github.com/dimkk/sobol5/tree/recovery/h2-architecture-hold-20261130), закреплена на bbafb822. Основные refs и locks — [recovery.json](recovery.json). Binaries и сроки хранения — [preservation.json](preservation.json).

Два старых инженерных поколения сохранены в GitHub Releases. Exact 468eb runtime/OCI отличаются от них; они остаются промежуточными Actions artifacts, истекающими 7 декабря. Постоянная копия exact этих bytes в этой работе **не подтверждена**. Среда отключилась до их переноса; small connector file copies также не считаются доказательством долговременной сохранности. Это явный открытый пункт, а не обещание, что один manifest сохранил архивы.
