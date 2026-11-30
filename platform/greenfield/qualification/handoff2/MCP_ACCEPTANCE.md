# MCP_ACCEPTANCE

## Предмет проверки

Нативный T3 /mcp с Sobol toolkit и тем же backend, который обслуживает Office. Начальный статус всех product cases — NOT_RUN. Schema/fixture validation в contracts подтверждает только проектные wire shapes и intent normalization.

## Каталог обязательных проверок

| ID | Условие/действие | Required evidence |
|---|---|---|
| MC-01 | tools/list обеих заявленных native versions | 36 tools, exact input/output schemas; нет hidden generic mutation |
| MC-02 | Equivalent API/Office/MCP command | Одинаковая domain delta/отказ/effect intent; audit transport отдельно |
| MC-03 | Same principal/requestId cross-transport retry | Тот же operationId, один commit effect; changed payload отвергнут |
| MC-04 | Lost first ACK | operation.get по requestId либо exact bootstrap retry восстанавливает единственный результат |
| MC-05 | Concurrent expected revisions | Один admissible write; второй STALE_REVISION, без partial mutation |
| MC-06 | Spoofed actor/role/grant/session | Closed schema и canonical resolver отклоняют; чужой токен не помогает |
| MC-07 | Advisor/keeper/executor scopes | Positive scope проходит; чужие entities/history/counts/links не видны |
| MC-08 | Rebind/restart/revoke | Stale provider generation отвергнута, subscription закрыта до следующей выдачи |
| MC-09 | Budget double-allocation | Source/target revisions проверены, сумма funds сохраняется, reserved/unknown не освобождены |
| MC-10 | Fork: полномочия/модель | Child paused/unfunded, no irreversible rights; disallowed model/config отклонены |
| MC-11 | Fresh branch resume | Native prepare/bind/context path реален, новая сессия/workspace изолированы, source продолжает |
| MC-12 | Replay/read-only queries | Model attempts/tools/external effects=0; canonical state hash не изменён |
| MC-13 | History time gaps | Нет fake native events/timestamps, точный HISTORY_TIME_UNAVAILABLE |
| MC-14 | Pagination/resource descriptors | Fixed cut, filters+scope binding, limits; malformed/expired/foreign cursor отказ |
| MC-15 | Mixed-scope commit stream | Count/index относятся только к authorized projection; hidden rows/counts не утекают |
| MC-16 | MCP→Office push | Same commitSeq виден без reload; checkpoint-only и receipt-only cases включены |
| MC-17 | Office→MCP reaction | Fresh read + supported resource notification; no forced model inference |
| MC-18 | Notification capability отсутствует | Profile NOT_QUALIFIED для push, polling не выдаётся за выполненный gate |
| MC-19 | Producer пытается принять свой/fork output | SELF_ACCEPTANCE_FORBIDDEN; separate verifier того же модуля разрешён |
| MC-20 | Verdict на изменённые bytes/criteria | Отказ, старый verdict не окрашивает новый artifact в accepted |
| MC-21 | Export/restore/retry/crash | Manifest/closure проверены, target execution-disabled, no duplicated external actions |
| MC-22 | Source/target transfer | Exact source accepted ref; target CAS; no privilege/budget merge; conflict объяснён |
| MC-23 | Wrong plan/denied tools through real runtime | OpenCode видит корректный tool error, исправляет fixture path; ядро не замокано |
| MC-24 | Actual worker networking/token containment | Runtime достигает /mcp; producer shell/Office не получают owner/SSH/provider/control secrets |
| MC-25 | JSON/MCP protocol cancellation | Отмена transport не отменяет уже принятый domain intent; receipt сохраняется |
| MC-26 | Pure deterministic full organization | E2E-01/02/03, zero paid requests, actual outputs/receipts/witnesses |
| MC-27 | Numeric/schema attacks | Extra properties, invalid money/overflow, wrong branch/readPoint, long inputs отклонены |
| MC-28 | Owner bootstrap organization.create | Fresh IDs, paused/unfunded, duplicate bootstrap request не создаёт вторую org |
| MC-29 | Decision/criteria/structure commands | Typed path покрывает UI; role assignment не создаёт grant; criteria draft versioned |
| MC-30 | Large org/context footprint | Bounded result ≤64KiB, metadata links вместо transcript/full journal |

## Метод сравнения семантики

Для каждого mutation создаются одинаковые исходные snapshots и effective authority. Один input идёт через native API, второй через MCP, третий через browser form. Сравниваются canonical normalized state, events, effect intents, receipts и error code. Generated IDs сопоставляются по origin bijection; actor/channel/request/time остаются в evidence, но не считаются различием бизнес-результата.

Exact retries проверяются отдельно под тем же principal. Human owner и advisor по умолчанию разные principals: одинаковый requestId не должен позволять присвоить чужой receipt. Разные grants намеренно дают разные отказы.

## Fault matrix

Обязательные cut points: до writer transaction; после event append до projection; после projection до receipt; перед commit; после commit до response; после commit до publication; после native child creation до binding receipt; после effect execution до outcome; после budget reserve до settle. Для каждого cut — process kill, restart из того же artifact, read canonical state/receipt и witness counts.

Вся транзакция либо видна, либо отсутствует. Внешний неизвестный outcome остаётся unknown и fenced, а не повторяется с новым ID. Client deadline не определяет canonical status.

## Независимость

Тестовый provider подменяет только внешнюю model boundary. Real T3 process, OpenCode, workers, MCP transport, SQLite, artifact storage и Office работают из собранного candidate. Unit mocks допустимы в своих suites, но не заменяют этот gate.

Verifier публикует positive/negative controls, failing seeds/minimal traces, denied cases и intentional defect detection. Удаление assertion, test skip, fake success adapter или скрытый alternative runtime делает qualification INVALID, даже если CI зелёный.
