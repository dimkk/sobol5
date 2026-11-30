# OFFICE_ACCEPTANCE

## Статус и область

Это нормативная программа независимой приёмки будущего собранного Office. Все runtime/browser/security/performance строки ниже имеют исходный статус **NOT_RUN**. Проверенные wireframe screenshots и schema vectors относятся только к проектным артефактам; они не повышают product status.

Исполнитель приёмки отличается от автора candidate. Он получает release artifact, manifest и сценарии, устанавливает приложение в чистую среду и проверяет через публичные interfaces. Author helper не может подменить T3/SQL/MCP/runtime тестовой реализацией. Разрешён deterministic provider только на внешней model boundary.

## 1. Фикстуры и evidence

Обязательны nested organization с advisor, несколькими guardians, исполнителями, исследователями и независимыми reviewers; active/idle/paused/blocked/unknown states; внешняя dependency; успешный и проваленный verdict; missing native events; обе fork modes; 10+ модулей и 500-instance display dataset.

Evidence каждого теста: case ID, exact release/source/config hashes, seed, provider mode, fixture hash, public command inputs, normalized events/receipts, independent artifact digests, external-effect witness и result. Для browser cases — Playwright trace, relevant screenshots/console/network log; для faults — crash cut и восстановленное состояние. Секреты редактируются перед публикацией, без удаления признаков результата.

## 2. Browser и UX

| ID | Сценарий | Наблюдаемый критерий |
|---|---|---|
| OF-01 | Clean install/start/open Office | Работает один штатный запуск/порт; страница доступна без ручного Next/Python процесса |
| OF-02 | L1→L2→nested L2→L3→back | Stable IDs, selection/camera/readPoint восстановлены; native session link открывает нужную session |
| OF-03 | Active и inactive workers | Неактивные матрёшки остаются видимыми, execution не выводится из наличия session |
| OF-04 | Spatial↔graph↔table | Совпадают разрешённые entity IDs, states, selection, branch и cut |
| OF-05 | 10-я и 20-я комнаты | Нет layout overlap/selection collision из legacy 3×3 |
| OF-06 | Lot Map | Только подтверждённые typed activities; missing signals не дают fake reasoning/stations |
| OF-07 | Owner attention | Зафиксированный blocker, responsible и evidence найдены без чтения тредов |
| OF-08 | Keyboard/reduced motion/WebGL loss | Все обязательные операции доступны в 2D; animation off не меняет state |
| OF-09 | Event arrives during pinned inspector | Selection не перескакивает; cancelled stale request не переписывает новый scope |
| OF-10 | Viewer/read-only | Mutations не доступны и отвергаются сервером при ручном вызове |

## 3. История, ветви и управление

| ID | Сценарий | Наблюдаемый критерий |
|---|---|---|
| OF-11 | История до перестройки модулей | Membership соответствует выбранному cut, а не текущему дереву |
| OF-12 | Timestamp без исходных данных | HISTORY_TIME_UNAVAILABLE; ни одного выдуманного времени |
| OF-13 | Replay 0.5×…10× и pause playback | Меняется только read cursor/visual clock; external/model calls=0 |
| OF-14 | История при живой production | Production продолжает работу; Live attention имеет отдельную явную метку/cut |
| OF-15 | Fork исторической точки | Использован показанный checkpoint/cut, source hash неизменён; silent head fallback отсутствует |
| OF-16 | Native/portable/incomplete | Mode и missing closure отображены; invalid native continuation отклонён |
| OF-17 | Fork→configure→funding | Отдельные receipts; partial failure оставляет видимую paused child без вымышленных средств |
| OF-18 | Выбор ветви | Не создаёт runtime/lease/tool invocation |
| OF-19 | Resume новой experiment branch | Fresh narrowed grant/binding/workspace готовы до unfence; retry не дублирует worker |
| OF-20 | Pause во время эффекта | Новые admissions=0, in-flight явно draining/unknown; settlement учитывается |
| OF-21 | Compare двух cuts | Origin matching; ambiguous distinct; common/incremental cost и completeness |
| OF-22 | Accepted artifact transfer | Exact bytes/provenance/criteria проверены, source неизменён, grants/budget не переносятся |
| OF-23 | Task/criteria/structure/decision edit | Все формы вызывают typed commands, stale revision виден; direct SQL/raw put отсутствует |
| OF-24 | ACK потерян / отказ операции | operation lookup/retry тем же requestId, конкретный code/next action, без вечного spinner |

## 4. Поток, безопасность и невмешательство

| ID | Сценарий | Наблюдаемый критерий |
|---|---|---|
| OF-25 | Snapshot S→subscribe H race | Latch commit H+1 доставлен; registration-before-H/barrier проверен |
| OF-26 | Duplicate/reorder/slow client | Атомарные commit groups; bounded queue; overflow=resnapshot, writer не ждёт UI |
| OF-27 | Disconnect/restart/epoch/schema change | Recovery по last applied cursor или явный snapshot; mutations не replay автоматически |
| OF-28 | Checkpoint/fork/receipt без branch rev change | Обновление видно благодаря durable commitSeq |
| OF-29 | Revoke/move entity/filter change | Нет leak через history/counts/errors/old cursor; connected cache очищен |
| OF-30 | Evidence URL/range после revoke | Same-server current-grant check; downloaded bytes не обещаются отозванными |
| OF-31 | Secret/XSS/path sentinels | Forbidden fields отсутствуют в DTO/log/cache; HTML/unsafe URL не исполняются |
| OF-32 | Закрыть Office / 1→5 browsers / замедлить FPS | Canonical outputs/effects/inference attempt count совпадают с headless control |
| OF-33 | MCP mutation→Office | Один подтверждённый commit виден scene/table/attention/receipt без refresh |
| OF-34 | Office mutation→MCP | Fresh query видит commit, supported subscription уведомлена; no inference per notification |
| OF-35 | Same op через два interfaces | Domain parity при эквивалентных grants; audit actor/channel честно различается |
| OF-36 | Update/recovery package | Office assets/schema/native backend версии согласованы; rollback не использует несовместимую БД |

## 5. Предварительные численные gates

Эти значения — цели испытаний, не полученные показатели. Reference hardware manifest обязателен: CPU/RAM/GPU/OS/browser/DPR/network, build mode и seed. Display dataset не доказывает 500 параллельных inference sessions.

| Измерение | Начальный gate |
|---|---|
| Local commit→visible | p95 ≤1 s, p50/p99 публикуются; trace clock calibration явно указана |
| Recovery после доступного connection | p95 ≤5 s при готовом snapshot reference fixture |
| Owner input response | p95 ≤150 ms для 2D/выбранного scope |
| Animation | Target 30 fps visible mode; reduced-motion/background не анимируется |
| Assembled initial dataset | ≤512 KiB суммарно, каждый transport response/frame ≤64 KiB; detail/artifacts paged, actual bytes публикуются |
| MCP response | ≤64 KiB; page defaults/caps соблюдены |
| Browser JS heap при500 nodes | ≤350 MiB steady; рост ≤30 MiB между15-й и120-й минутами |
| Server observation overhead | Median fixture wall-time increase ≤5% против headless; CPU/RSS/SQLite latency отдельно |
| History query | p95 ≤2 s для scoped10k retained events;100k/1M report scaling и cache/index decision |
| Backpressure | 50 events/s steady,500/s burst10s,5 clients; writer lag и drops/resnapshot посчитаны |

Memory/GPU figures снимаются отдельно для native T3 baseline и Office delta. Если gate не достигнут, результат FAIL/NOT_PROVEN, затем LOD/index/page correction. Нельзя убрать Claw3D из final acceptance ради выполнения RAM gate.

## 6. Приёмка удобства

Независимые участники выполняют10 заданий: найти blocker/owner, active worker/task, waiting decision, accepted evidence, unknown cost, historical reorg, fork source, paused experiment и transfer result. Цель: ≥90% правильных ответов, median≤10 s для обзорных задач. Не превращать скорость в доказательство истинности: correctness сверяется с canonical fixture.

## 7. Условия полного PASS

Пройдены OF-01…36, обязательные MCP cases и E2E-01…03 на **собранном дистрибутиве**; нет открытых P0/P1; traceability complete; independent receipt указывает artifact hashes. Skipped/unsupported обязательная функция блокирует release. Paid model qualification отделена и не нужна для основной deterministic инженерной квалификации.

Продуктовый Claw3D визуальный PASS требует реальных screenshots подключённого candidate. Рисованные wireframes и их61QA checks остаются отдельным Design QA.
