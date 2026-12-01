# Приёмка Handoff 2

**HOLD** · handoff2-linux-x64 · 48 PASS · 1 FAIL · 1 NOT_RUN · 96 без квитанций · 27/77 ячеек инвариантов.

Предмет поставки `fbf9f91aef1294ed48ab9c1473374d6034fc1524265f670cfa63f284b0cac9e5`. Оценённый manifest `0396b3deb724bd20a01b631369007ac4da8453c15f9373a2eced74d7d5aee050`.

Штатный оценщик проверил подписи. В таблицах приведены его результаты и SHA-256 исходных квитанций. [Оценка](assessment.json) · [Manifest](manifest.json) · [Полномочия приёмщиков](engineering-trust.json)

## Инварианты

В заполненной ячейке указан критерий, из квитанции которого оценщик принял наблюдение. Знак «—» означает, что для этого сочетания инварианта и вида проверки свидетельство отсутствует.

| Инвариант | Позитивная проверка | Невалидная команда | Replay / fork | Конкуренция | Сбой / перезапуск | Внешнее наблюдение | Мутация |
| --- | --- | --- | --- | --- | --- | --- | --- |
| INV-01 | — | — | PROP-01 | — | — | — | MUT-01 |
| INV-02 | PROP-02 | — | PROP-02 | — | — | — | MUT-02 |
| INV-03 | — | — | PROP-02 | — | — | — | MUT-03 |
| INV-04 | PROP-04, UT-05 | UT-05 | — | — | — | — | MUT-04 |
| INV-05 | INT-01 | — | — | INT-01 | INT-01 | — | MUT-05 |
| INV-06 | PROP-03 | PROP-03 | PROP-03 | — | — | — | MUT-06 |
| INV-07 | PROP-03, UT-03 | PROP-03, UT-03 | — | — | — | — | MUT-07 |
| INV-08 | — | — | — | — | — | — | MUT-08 |
| INV-09 | — | — | — | — | — | — | MUT-09 |
| INV-10 | PROP-04 | — | — | — | — | PROP-04 | MUT-10 |
| INV-11 | — | — | — | — | — | — | MUT-11 |

## Все 146 критериев

| Критерий | Результат | Требование из реестра | SHA-256 квитанции |
| --- | --- | --- | --- |
| UT-01 | Без квитанции | Pure transitions preserve declared state invariants and reject invalid transitions | — |
| UT-02 | Без квитанции | Scope/grant intersection never expands authority; current policy beats historical role | — |
| UT-03 | PASS | Integer money reservations/settlement/allocation conserve totals and currencies | `c5673f58b24965b645924c15b5644838bc373ee3d6ff20d8f9548ea6e3cb49be` |
| UT-04 | Без квитанции | Cursor binds scope/filter/sort/cut/policy/schema and rejects tamper/expiry | — |
| UT-05 | PASS | Canonical intent ignores transport audit, preserves semantics, rejects requestId collision | `9dc229d8e0d2689add25f644fd2e3ca4a75cb4f0841e75fb2687de7b3b01d8ee` |
| UT-06 | Без квитанции | Compare separates common-prefix/incremental cost and refuses unjustified equivalence | — |
| CMP-01 | Без квитанции | Form submits typed intent with requestId/expected and renders staged receipt/error | — |
| CMP-02 | Без квитанции | Tree/graph/inspector share entity identity including inactive entities | — |
| CMP-03 | Без квитанции | Claw scene and 2D selection/fallback remain synchronized | — |
| CMP-04 | Без квитанции | History playback controls never issue mutation/inference; keyboard focus remains usable | — |
| INT-01 | PASS | Real SQLite writer commits event/projection/receipt/effect intent atomically | `d407e94f6fca0beba0e0ad40a0e98250efb31c20832a75359b589bdaec3f9584` |
| INT-02 | PASS | Snapshot-tail registration/high-water latch loses no commit and applies no duplicate | `930b7d42d0b2f2787ae3d23c4fba42c2796fb827e7ba464343bf69f078ee1162` |
| INT-03 | Без квитанции | Native binding current grants/generation enforced before command and final effect | — |
| INT-04 | PASS | Real OpenCode HTTP model path reserves/sends/settles scripted calls with accurate accounting; denied/non200/malformed/mismatched reserve ACK yields zero physical provider POST; settlement failure never triggers resend | `e9a1d062b217b99fbe6f81468cab3f203f6c9db7cae748aa02c9afea8967eb35` |
| INT-05 | Без квитанции | Artifact read checks current grant/digest and rejects traversal/symlink/revocation | — |
| INT-06 | Без квитанции | Migrations and historical schema adapters preserve replayable canonical state | — |
| CON-01 | PASS | All closed domain request/response schemas pass positives and reject negatives | `69c21f808304f707e6438edd319ec859baa87850fc3ffffd49d819f27c03797a` |
| CON-02 | Без квитанции | All36 RPC/MCP mappings exhaustive and business parity holds with audit differences explicit | — |
| CON-03 | Без квитанции | Native MCP2025/2026 wire envelopes separate from Sobol payload; unsupported interaction fails explicitly | — |
| CON-04 | Без квитанции | Resource URIs/pages/errors/coverage obey exact contract and current grant scope | — |
| CON-05 | PASS | Contract/evidence/test manifests reject stale hashes,missing IDs,skip/only and wrong artifact | `c0b91f4bae81ab5194d44df1c47a5910d3adbe71f1553473bd0b2780ecc4220e` |
| PROP-01 | PASS | Generated histories/checkpoints replay to identical semantic digest | `f3a4d43971c9b01730bf96221380c673e5db5d86c73716edf01330d6fba9c083` |
| PROP-02 | PASS | Generated forks preserve source and remap all internal/external links correctly | `4a5b3a84bc377de05d4b64d20b71d524b45a62b6ae3fea64913f62f8b43419d4` |
| PROP-03 | PASS | Generated allocation/delegation/fork/resume traces conserve budget and narrow authority | `2fe3c13e15a1e383ac7c9fe6a33b570854ffe1a6ebbb61206b689ad690957f69` |
| PROP-04 | PASS | Generated retries/page boundaries/acceptance provenance preserve dedup and query consistency | `6ff3838e5f635bae67311e1c26fb223e2d349e70dfbfbb6029f405b61d17bc85` |
| MODEL-01 | Без квитанции | Sequential valid/invalid commands agree with independent reference transitions and all11 invariants | — |
| MODEL-02 | PASS | Concurrent command schedules permit only legal linearizations, CAS and admission fences | `3641bae8d630b38b36801465e6d8b718134ae727a8078dee96c70d86d9d97870` |
| MODEL-03 | Без квитанции | Crash/restart/replay/restore schedule preserves state and rejects stale execution authority | — |
| E2E-01 | Без квитанции | Exact clean install→owner bootstrap/funding→task/delegate→defect→repair→independent acceptance | — |
| E2E-02 | NOT_RUN | Working org→historical Claw replay→module fork→MCP experiment→parallel branches→owner compare/transfer | `502541bc686d4cf623a51382ccd606edf598dc0afb16ab5d16db839528d17691` |
| E2E-03 | Без квитанции | Whole checkpoint→real crash→new host paused restore→source fence→owner activation→safe continuation | — |
| BR-01 | Без квитанции | Production Office L1/L2/L3 handles inactive/permanent identities and recursive modules | — |
| BR-02 | Без квитанции | Real forms/keyboard/2D fallback work without WebGL and submit canonical commands | — |
| BR-03 | Без квитанции | Historical membership/replay shows fixed cut and emits zero inference/effects | — |
| BR-04 | Без квитанции | Actual MCP mutation commit appears in another Office client within declared latency | — |
| BR-05 | Без квитанции | Office pause/budget/revoke changes next MCP query and native admission without model polling | — |
| BR-06 | Без квитанции | Reconnect/slow client/branch switch rejects stale responses and resnapshots after gaps | — |
| VIS-01 | Без квитанции | Pinned L1/L2/L3 screenshot layout at reference viewport matches reviewed baseline | — |
| VIS-02 | Без квитанции | Mobile/low-power2D/noWebGL layouts remain readable and operable | — |
| VIS-03 | Без квитанции | Historical/live/replay badges and staged fork/error receipts remain visually distinct | — |
| VIS-04 | Без квитанции | Compare provenance/cost split and independent acceptance evidence remain visible | — |
| FAULT-01 | Без квитанции | Crash before transaction leaves pre-state and no effects | — |
| FAULT-02 | Без квитанции | Crash mid-write leaves whole rollback or complete commit, never partial state | — |
| FAULT-03 | Без квитанции | Post-commit lost ACK/reconnect and duplicate delivery yield one operation/effect intent | — |
| FAULT-04 | Без квитанции | Provider delay/hang/SSE cut/retry preserves admission and budget attempt accounting; exercise existing sobol-model-attempt real HTTP negative-ACK tests and preserve unknown settlement outcome | — |
| FAULT-05 | Без квитанции | Worker/process death and late callback after pause/rebind are fenced | — |
| FAULT-06 | Без квитанции | External effect sent but ACK lost is unresolved/reconciled, never blindly replayed | — |
| FAULT-07 | Без квитанции | Disk full/partial checkpoint/export preserves last valid state and explicit incomplete closure | — |
| FAULT-08 | Без квитанции | Restore/activation crash preserves one execution authority and safe resumability | — |
| PERF-01 | Без квитанции | Query/page/event payload budgets and response latency hold on declared dataset | — |
| PERF-02 | Без квитанции | Historical replay/compare scales to declared event counts without active side effects | — |
| PERF-03 | FAIL | Live stream fanout/slow subscriber/backpressure meets latency with bounded queues | `9e81d43a7ce28904611192eab7991c909dffca319708a9b3748944ad276cbdaf` |
| PERF-04 | Без квитанции | Claw scene input/frame-time and 2D fallback meet declared hardware profile | — |
| PERF-05 | Без квитанции | Long soak detects cache/listener/memory growth against stated budget | — |
| PERF-06 | Без квитанции | Multi-module/worker scale records throughput/fairness/cost overhead and saturation point | — |
| SEC-01 | Без квитанции | Advisor/guardian/worker current subtree grants allow own and deny cross-scope/history | — |
| SEC-02 | Без квитанции | Forged actor/grant/role args cannot override trusted runtime binding | — |
| SEC-03 | Без квитанции | MCP tool/resource/direct alternate endpoint access cannot bypass domain grants | — |
| SEC-04 | Без квитанции | Stale provider token/generation/restore binding cannot read or act | — |
| SEC-05 | Без квитанции | Artifact path/symlink/encoding/oversized payload attacks leak no unauthorized content | — |
| SEC-06 | Без квитанции | Real worker shell/subprocess/network alternate paths cannot bypass current native guard boundaries | — |
| SEC-07 | Без квитанции | Producer cannot use reviewer key/signature or accept own lineage; evidence tamper rejected | — |
| SEC-08 | Без квитанции | Browser origin/session/remote binding policy and logout/revoke do not expose protected current scope | — |
| LIFE-01 | PASS | Install exact built artifact in clean host and complete Office/native MCP boot | `6aae67e17b0eeab82e34dd6db0769ad868f711fb6b0ab9645a2a93183ddc4cc6` |
| LIFE-02 | PASS | Supported old schema migrations/replay preserve content and incompatible schema rejected | `7c3b452ff51bf040172908383226fe38eeeef4463ab39819de5ace731efcbd43` |
| LIFE-03 | PASS | Upgrade retains data/artifacts and switches one execution generation safely | `728768140e02bfb69610b73b18359d325a3365f14c93a5f0353e412fc97acb1e` |
| LIFE-04 | PASS | Rollback uses supported schema or pre-upgrade backup; late new-generation writes fenced | `82e5b9f0760c135cf091a027c55baa64464d8aaba50cb3f657a741f81cc934c0` |
| LIFE-05 | Без квитанции | Export/checkpoint restores on different host with closure/digest and owner activation | — |
| LIFE-06 | PASS | Corrupt/partial/unsigned or wrong manifest installer and stale release verdict are rejected | `22aa7ce3f86a416a85cb9e412fc1fb166f71b265b3c9ad7880cf2dc03e8b61f5` |
| MUT-01 | PASS | Kill omitted/reordered replay reducer transition mutant | `7266da65ee5aaaf43d8ac32c8f54c695169bd1bd95c6b563dd84019aced0a4ce` |
| MUT-02 | PASS | Kill fork alias/write-to-source mutant | `2dfa93aa21a89893f6e06ef761527a75eb4d1f5041b654f12622c4c87a7783e8` |
| MUT-03 | PASS | Kill omitted internal edge remapping mutant | `305ce94a35e9d0aec38a69edd18bc2ea4db12b4c32254fd5de719d35da79ecfd` |
| MUT-04 | PASS | Kill removed idempotency lookup/reservation mutant | `a9439ce6dfd007bf29a0a2a7f34b28171b9f63ee7a5545c3f697daf0f1113729` |
| MUT-05 | PASS | Kill split transaction and removed CAS variants; record each variant separately | `18d322e26187442cca50896db0856e915be115f40c3fd9be9b589c9384c3c1db` |
| MUT-06 | PASS | Kill grant-union/self-elevation/stale-binding authorization mutant | `682bb31fb962c8cd7c6f40bc557b98a048e3248066f96b13ebb8448e701bd459` |
| MUT-07 | PASS | Kill budget reservation/source-debit/conservation check mutant | `9854990109265e1a78bcae8d1f3ed048ae6b50171bdf4c74fcd2571fc6606dc8` |
| MUT-08 | PASS | Kill reducer replay invoking native external effect mutant | `49f52cc14f195c5a3d82990d718496a6466960b141c0e24632dd642fcaec8774` |
| MUT-09 | PASS | Kill pause/final-generation admission check mutant | `bc64b4e510d5171eded7996dee5dcbc248219180d28299805bfef30a3c926e1b` |
| MUT-10 | PASS | Kill producer-lineage/reviewer-signature independence check mutant | `2198e709cfc36765e7608af90eef42c90c012d3d46f3789197774c8d26d26ee2` |
| MUT-11 | PASS | Kill dropped commit/branchRev-only stream or stale-read parity mutant | `f4a8576294390867b50e2412fe87d069e541bbfde9a2534627d21eeb785a3f65` |
| OF-01 | PASS | Clean install/start/open Office — Работает один штатный запуск/порт; страница доступна без ручного Next/Python процесса | `eb61bd468335196d35fd63ba71356386b3577aee01bbeabdd217d72e2e8362df` |
| OF-02 | Без квитанции | L1→L2→nested L2→L3→back — Stable IDs, selection/camera/readPoint восстановлены; native session link открывает нужную session | — |
| OF-03 | Без квитанции | Active и inactive workers — Неактивные матрёшки остаются видимыми, execution не выводится из наличия session | — |
| OF-04 | PASS | Spatial↔graph↔table — Совпадают разрешённые entity IDs, states, selection, branch и cut | `5303e33e1340c992116fd2c48f5bcbe99b6233b7f5371d901e5e01f9aab100a5` |
| OF-05 | PASS | 10-я и 20-я комнаты — Нет layout overlap/selection collision из legacy 3×3 | `18927251ceb38daec5cb02d1a7647099c91cf5b8604850c90da0e8f16330a552` |
| OF-06 | Без квитанции | Lot Map — Только подтверждённые typed activities; missing signals не дают fake reasoning/stations | — |
| OF-07 | Без квитанции | Owner attention — Зафиксированный blocker, responsible и evidence найдены без чтения тредов | — |
| OF-08 | Без квитанции | Keyboard/reduced motion/WebGL loss — Все обязательные операции доступны в 2D; animation off не меняет state | — |
| OF-09 | Без квитанции | Event arrives during pinned inspector — Selection не перескакивает; cancelled stale request не переписывает новый scope | — |
| OF-10 | Без квитанции | Viewer/read-only — Mutations не доступны и отвергаются сервером при ручном вызове | — |
| OF-11 | PASS | История до перестройки модулей — Membership соответствует выбранному cut, а не текущему дереву | `464373558a06710ce96c8d4ff98df466a1dc7c95819c773b5885d810bbc35884` |
| OF-12 | PASS | Timestamp без исходных данных — HISTORY_TIME_UNAVAILABLE; ни одного выдуманного времени | `6be40b1d8331dcc6edd5eeb15739b21138cca5840ac4e54135f1cb9938418a5e` |
| OF-13 | Без квитанции | Replay 0.5×…10× и pause playback — Меняется только read cursor/visual clock; external/model calls=0 | — |
| OF-14 | Без квитанции | История при живой production — Production продолжает работу; Live attention имеет отдельную явную метку/cut | — |
| OF-15 | Без квитанции | Fork исторической точки — Использован показанный checkpoint/cut, source hash неизменён; silent head fallback отсутствует | — |
| OF-16 | Без квитанции | Native/portable/incomplete — Mode и missing closure отображены; invalid native continuation отклонён | — |
| OF-17 | Без квитанции | Fork→configure→funding — Отдельные receipts; partial failure оставляет видимую paused child без вымышленных средств | — |
| OF-18 | Без квитанции | Выбор ветви — Не создаёт runtime/lease/tool invocation | — |
| OF-19 | Без квитанции | Resume новой experiment branch — Fresh narrowed grant/binding/workspace готовы до unfence; retry не дублирует worker | — |
| OF-20 | Без квитанции | Pause во время эффекта — Новые admissions=0, in-flight явно draining/unknown; settlement учитывается | — |
| OF-21 | Без квитанции | Compare двух cuts — Origin matching; ambiguous distinct; common/incremental cost и completeness | — |
| OF-22 | Без квитанции | Accepted artifact transfer — Exact bytes/provenance/criteria проверены, source неизменён, grants/budget не переносятся | — |
| OF-23 | Без квитанции | Task/criteria/structure/decision edit — Все формы вызывают typed commands, stale revision виден; direct SQL/raw put отсутствует | — |
| OF-24 | Без квитанции | ACK потерян / отказ операции — operation lookup/retry тем же requestId, конкретный code/next action, без вечного spinner | — |
| OF-25 | Без квитанции | Snapshot S→subscribe H race — Latch commit H+1 доставлен; registration-before-H/barrier проверен | — |
| OF-26 | Без квитанции | Duplicate/reorder/slow client — Атомарные commit groups; bounded queue; overflow=resnapshot, writer не ждёт UI | — |
| OF-27 | Без квитанции | Disconnect/restart/epoch/schema change — Recovery по last applied cursor или явный snapshot; mutations не replay автоматически | — |
| OF-28 | Без квитанции | Checkpoint/fork/receipt без branch rev change — Обновление видно благодаря durable commitSeq | — |
| OF-29 | Без квитанции | Revoke/move entity/filter change — Нет leak через history/counts/errors/old cursor; connected cache очищен | — |
| OF-30 | Без квитанции | Evidence URL/range после revoke — Same-server current-grant check; downloaded bytes не обещаются отозванными | — |
| OF-31 | Без квитанции | Secret/XSS/path sentinels — Forbidden fields отсутствуют в DTO/log/cache; HTML/unsafe URL не исполняются | — |
| OF-32 | Без квитанции | Закрыть Office / 1→5 browsers / замедлить FPS — Canonical outputs/effects/inference attempt count совпадают с headless control | — |
| OF-33 | Без квитанции | MCP mutation→Office — Один подтверждённый commit виден scene/table/attention/receipt без refresh | — |
| OF-34 | Без квитанции | Office mutation→MCP — Fresh query видит commit, supported subscription уведомлена; no inference per notification | — |
| OF-35 | Без квитанции | Same op через два interfaces — Domain parity при эквивалентных grants; audit actor/channel честно различается | — |
| OF-36 | Без квитанции | Update/recovery package — Office assets/schema/native backend версии согласованы; rollback не использует несовместимую БД | — |
| MC-01 | PASS | tools/list обеих заявленных native versions — 36 tools, exact input/output schemas; нет hidden generic mutation | `e7eeef8dceac738031b88c6c2d9f1d54679cacdb8f719a377909b0255388ead7` |
| MC-02 | Без квитанции | Equivalent API/Office/MCP command — Одинаковая domain delta/отказ/effect intent; audit transport отдельно | — |
| MC-03 | Без квитанции | Same principal/requestId cross-transport retry — Тот же operationId, один commit effect; changed payload отвергнут | — |
| MC-04 | PASS | Lost first ACK — operation.get по requestId либо exact bootstrap retry восстанавливает единственный результат | `bb26921213dda2f2490a9a9886104201ba7a1aed56b0f092a80248cf2cecbd3c` |
| MC-05 | PASS | Concurrent expected revisions — Один admissible write; второй STALE_REVISION, без partial mutation | `e0a83536ab41dda6e423789827b346d0c19d4bbd56934e3eadb43f3ab84f9509` |
| MC-06 | Без квитанции | Spoofed actor/role/grant/session — Closed schema и canonical resolver отклоняют; чужой токен не помогает | — |
| MC-07 | Без квитанции | Advisor/keeper/executor scopes — Positive scope проходит; чужие entities/history/counts/links не видны | — |
| MC-08 | Без квитанции | Rebind/restart/revoke — Stale provider generation отвергнута, subscription закрыта до следующей выдачи | — |
| MC-09 | PASS | Budget double-allocation — Source/target revisions проверены, сумма funds сохраняется, reserved/unknown не освобождены | `c73b07e11b7922b05dfe81f08711a5de2077a8a49a4d80bc43f5d3069f8513bf` |
| MC-10 | PASS | Fork: полномочия/модель — Child paused/unfunded, no irreversible rights; disallowed model/config отклонены | `fa3c3324476dcb074464c93e3a36e7675d06dd532df59b327231d25f97219d15` |
| MC-11 | Без квитанции | Fresh branch resume — Native prepare/bind/context path реален, новая сессия/workspace изолированы, source продолжает | — |
| MC-12 | PASS | Replay/read-only queries — Model attempts/tools/external effects=0; canonical state hash не изменён | `68b9c20c8aab76ed9d3d02ee94de76f58f199508df840100c841f90e1bc6aecd` |
| MC-13 | PASS | History time gaps — Нет fake native events/timestamps, точный HISTORY_TIME_UNAVAILABLE | `1a68c344f70dbf6afa20b531fe3c360dd1ed8dfd93dec2163aad3e7e24072d9f` |
| MC-14 | PASS | Pagination/resource descriptors — Fixed cut, filters+scope binding, limits; malformed/expired/foreign cursor отказ | `545ba5d90494ebf7e4f4c7f5deebb6c3bc3745240471d5f595eb13cffd32c7af` |
| MC-15 | Без квитанции | Mixed-scope commit stream — Count/index относятся только к authorized projection; hidden rows/counts не утекают | — |
| MC-16 | PASS | MCP→Office push — Same commitSeq виден без reload; checkpoint-only и receipt-only cases включены | `308de9bad9d4cbc012964b1512f3f3d2f5abe77f10d211410daaf68d91d72bac` |
| MC-17 | PASS | Office→MCP reaction — Fresh read + supported resource notification; no forced model inference | `01411a1a215a62a70ea8cd16f50ea202e09074673c20583c7ffead8c9843cb61` |
| MC-18 | PASS | Notification capability отсутствует — Profile NOT_QUALIFIED для push, polling не выдаётся за выполненный gate | `7901d3460c6bf0b4ef4625251e5e9482c1f9b4242b4469aff55067a590e2f715` |
| MC-19 | Без квитанции | Producer пытается принять свой/fork output — SELF_ACCEPTANCE_FORBIDDEN; separate verifier того же модуля разрешён | — |
| MC-20 | Без квитанции | Verdict на изменённые bytes/criteria — Отказ, старый verdict не окрашивает новый artifact в accepted | — |
| MC-21 | Без квитанции | Export/restore/retry/crash — Manifest/closure проверены, target execution-disabled, no duplicated external actions | — |
| MC-22 | Без квитанции | Source/target transfer — Exact source accepted ref; target CAS; no privilege/budget merge; conflict объяснён | — |
| MC-23 | Без квитанции | Wrong plan/denied tools through real runtime — OpenCode видит корректный tool error, исправляет fixture path; ядро не замокано | — |
| MC-24 | Без квитанции | Actual worker networking/token containment — Runtime достигает /mcp; producer shell/Office не получают owner/SSH/provider/control secrets | — |
| MC-25 | PASS | JSON/MCP protocol cancellation — Отмена transport не отменяет уже принятый domain intent; receipt сохраняется | `be403c2c11770021f7afbac0bed4de9469d7116ea9f7f2379690841e61903d6d` |
| MC-26 | Без квитанции | Pure deterministic full organization — E2E-01/02/03, zero paid requests, actual outputs/receipts/witnesses | — |
| MC-27 | PASS | Numeric/schema attacks — Extra properties, invalid money/overflow, wrong branch/readPoint, long inputs отклонены | `dccaf4ede4467b5e6261a2549f298e92fc9dd84154f79ccd63c6c8c44a5debc2` |
| MC-28 | PASS | Owner bootstrap organization.create — Fresh IDs, paused/unfunded, duplicate bootstrap request не создаёт вторую org | `7a8e4a9039a0b8e1aca3900afa9b1ca7b2492dd3c5699a2ef00be55363a768c7` |
| MC-29 | Без квитанции | Decision/criteria/structure commands — Typed path покрывает UI; role assignment не создаёт grant; criteria draft versioned | — |
| MC-30 | PASS | Large org/context footprint — Bounded result ≤64KiB, metadata links вместо transcript/full journal | `eaa97f9ffe6a661ba03b9015abbe42fc1fc6e7bc77156e53de929a51fb9c84a6` |
