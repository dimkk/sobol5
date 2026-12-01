# Приёмка Handoff 2

**HOLD** · handoff2-linux-x64 · 49 PASS · 2 FAIL · 2 NOT_RUN · 93 без квитанций · 27/77 ячеек инвариантов.

Предмет поставки `23376154a54ad339fcfb05cf6bf4a9ef4157ad59d303beedac92a63fdb064338`. Оценённый manifest `149b00bf08ef7a6eff66776b7d213190637105f8b3012c1dee35338404654da0`.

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
| UT-03 | PASS | Integer money reservations/settlement/allocation conserve totals and currencies | `05f1cacfdf36d7ac5026234ee869488e3d97d675b4d3a29684267be0a216ccb0` |
| UT-04 | Без квитанции | Cursor binds scope/filter/sort/cut/policy/schema and rejects tamper/expiry | — |
| UT-05 | PASS | Canonical intent ignores transport audit, preserves semantics, rejects requestId collision | `a85b969f98dc9b1656e8d20517a4a4519edb8403b92e9fa9e78fa88d3a1369b0` |
| UT-06 | Без квитанции | Compare separates common-prefix/incremental cost and refuses unjustified equivalence | — |
| CMP-01 | Без квитанции | Form submits typed intent with requestId/expected and renders staged receipt/error | — |
| CMP-02 | Без квитанции | Tree/graph/inspector share entity identity including inactive entities | — |
| CMP-03 | Без квитанции | Claw scene and 2D selection/fallback remain synchronized | — |
| CMP-04 | Без квитанции | History playback controls never issue mutation/inference; keyboard focus remains usable | — |
| INT-01 | PASS | Real SQLite writer commits event/projection/receipt/effect intent atomically | `88725a1c8a1fc7b44d1820f5100a5acd6fb46948dd30cf967a0340dab800c5f9` |
| INT-02 | PASS | Snapshot-tail registration/high-water latch loses no commit and applies no duplicate | `5046c9b7a3feb89ee069df3a1b68fa6ff76645e4c70e51f9961c3301c2611679` |
| INT-03 | Без квитанции | Native binding current grants/generation enforced before command and final effect | — |
| INT-04 | PASS | Real OpenCode HTTP model path reserves/sends/settles scripted calls with accurate accounting; denied/non200/malformed/mismatched reserve ACK yields zero physical provider POST; settlement failure never triggers resend | `fb3da96f793fa6dcd533684b6ea76d4be93963ff9dd82dd7c0c0a0426bb24fec` |
| INT-05 | Без квитанции | Artifact read checks current grant/digest and rejects traversal/symlink/revocation | — |
| INT-06 | Без квитанции | Migrations and historical schema adapters preserve replayable canonical state | — |
| CON-01 | PASS | All closed domain request/response schemas pass positives and reject negatives | `20a0cd59fe787a4cc391a0b7918d24a2f6fce9acb631cc42b85cc06bfabeb8e9` |
| CON-02 | Без квитанции | All36 RPC/MCP mappings exhaustive and business parity holds with audit differences explicit | — |
| CON-03 | Без квитанции | Native MCP2025/2026 wire envelopes separate from Sobol payload; unsupported interaction fails explicitly | — |
| CON-04 | Без квитанции | Resource URIs/pages/errors/coverage obey exact contract and current grant scope | — |
| CON-05 | PASS | Contract/evidence/test manifests reject stale hashes,missing IDs,skip/only and wrong artifact | `2fd037167dcc7c97a772a02ddd179f463608cfa68796b14a7fd8fd7451e41bee` |
| PROP-01 | PASS | Generated histories/checkpoints replay to identical semantic digest | `26c2682e98baf001a7f930a36f963daf56cc9e65b8ca3052104a0148db029512` |
| PROP-02 | PASS | Generated forks preserve source and remap all internal/external links correctly | `c77ab2847b40b50592132ead3811dafd9d10a9a444e7b1717a67f637d8b5de2d` |
| PROP-03 | PASS | Generated allocation/delegation/fork/resume traces conserve budget and narrow authority | `9d9e44bf078068b732c8ec57948369c7e29cab9bc6d2bcbf1c342bbf648299a4` |
| PROP-04 | PASS | Generated retries/page boundaries/acceptance provenance preserve dedup and query consistency | `744b5a9f4669c6f4da197a69e273ad6532b77a31b67ad62472cb908038580651` |
| MODEL-01 | Без квитанции | Sequential valid/invalid commands agree with independent reference transitions and all11 invariants | — |
| MODEL-02 | PASS | Concurrent command schedules permit only legal linearizations, CAS and admission fences | `8de690a32a1e3e6ab602b14b46a51959331fbb301ee4dae7febb4cf146fc6673` |
| MODEL-03 | Без квитанции | Crash/restart/replay/restore schedule preserves state and rejects stale execution authority | — |
| E2E-01 | FAIL | Exact clean install→owner bootstrap/funding→task/delegate→defect→repair→independent acceptance | `e760957b3cfcbdcc40e4e55a020d3ca08d9ad71e7ffd54b0a788c36b29b8b825` |
| E2E-02 | NOT_RUN | Working org→historical Claw replay→module fork→MCP experiment→parallel branches→owner compare/transfer | `055eb8ef472c94d2f4f0f8ec672679cd1506837ded06e654807edddc7ea52264` |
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
| FAULT-02 | PASS | Crash mid-write leaves whole rollback or complete commit, never partial state | `9e33c6ea9c57ee465c96b79230400698261665dea5291968af115fe89549e9b7` |
| FAULT-03 | PASS | Post-commit lost ACK/reconnect and duplicate delivery yield one operation/effect intent | `44e9130261d995e5664baf679860b93506c5fea2f3dd1751bd40c5ccdc7cf5f5` |
| FAULT-04 | PASS | Provider delay/hang/SSE cut/retry preserves admission and budget attempt accounting; exercise existing sobol-model-attempt real HTTP negative-ACK tests and preserve unknown settlement outcome | `7995ce5f9abd323f86a1250bb5f9f4711547735ab82ef70545207e19e4179cda` |
| FAULT-05 | Без квитанции | Worker/process death and late callback after pause/rebind are fenced | — |
| FAULT-06 | Без квитанции | External effect sent but ACK lost is unresolved/reconciled, never blindly replayed | — |
| FAULT-07 | Без квитанции | Disk full/partial checkpoint/export preserves last valid state and explicit incomplete closure | — |
| FAULT-08 | Без квитанции | Restore/activation crash preserves one execution authority and safe resumability | — |
| PERF-01 | Без квитанции | Query/page/event payload budgets and response latency hold on declared dataset | — |
| PERF-02 | Без квитанции | Historical replay/compare scales to declared event counts without active side effects | — |
| PERF-03 | Без квитанции | Live stream fanout/slow subscriber/backpressure meets latency with bounded queues | — |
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
| LIFE-01 | NOT_RUN | Install exact built artifact in clean host and complete Office/native MCP boot | `a199b120cd2c187ea0a554df50e1b84861b6f04626fb735073823584a46e05e8` |
| LIFE-02 | PASS | Supported old schema migrations/replay preserve content and incompatible schema rejected | `6970dccf25af13adfbdeff244164cf60e862c3839e181d2eed4f43ca9712b28f` |
| LIFE-03 | PASS | Upgrade retains data/artifacts and switches one execution generation safely | `c45d73866bd65b489430a4656eb753ef00ae8623d0f2c63c3b82ec170916f197` |
| LIFE-04 | PASS | Rollback uses supported schema or pre-upgrade backup; late new-generation writes fenced | `c849963b80b26924cfba10becc62d1a6522f7b15b6d137a34f97229ab9caa4fc` |
| LIFE-05 | Без квитанции | Export/checkpoint restores on different host with closure/digest and owner activation | — |
| LIFE-06 | PASS | Corrupt/partial/unsigned or wrong manifest installer and stale release verdict are rejected | `2931990a577c89952d9b6cca804e35271d060df277e4f447e99791d46129052b` |
| MUT-01 | PASS | Kill omitted/reordered replay reducer transition mutant | `48fa0170e3c0ccb45b4164ac5b4b441d7f88eabfab88e66891c276a0e151083a` |
| MUT-02 | PASS | Kill fork alias/write-to-source mutant | `ad2b219e77afe74bb41dd3cb71e670df11731bb1716f552d6d4507b081512542` |
| MUT-03 | PASS | Kill omitted internal edge remapping mutant | `a4f35121b8a274d9af864500c4c8469cf1dd171e83da84f0df24fc93aededba5` |
| MUT-04 | PASS | Kill removed idempotency lookup/reservation mutant | `db11fab22e0989731b407f8d3dd1a685d6057d70256faf963e902e8ee3bc7c93` |
| MUT-05 | PASS | Kill split transaction and removed CAS variants; record each variant separately | `3278d8e2dc10a09496801719eee8055cdc8ef2f26e8ffe17d566291f77be3357` |
| MUT-06 | PASS | Kill grant-union/self-elevation/stale-binding authorization mutant | `39c02363c49cdc7d005eb5270c7623140777055eb4cb6d729843c7d257316335` |
| MUT-07 | PASS | Kill budget reservation/source-debit/conservation check mutant | `1edee8ab53e528eca20a9fb6b2fd093f7ae4b5c7d54d9f02fc015e0b7c448423` |
| MUT-08 | PASS | Kill reducer replay invoking native external effect mutant | `f935c5977e87acdfadf420c7874b378e54282f16a4d9a78e935f2a1713a7e4c1` |
| MUT-09 | PASS | Kill pause/final-generation admission check mutant | `1e8436c9389e1f8b32571a2c10ce5bc6df54b3708c078239b498ebf941d26bb8` |
| MUT-10 | PASS | Kill producer-lineage/reviewer-signature independence check mutant | `851b79f4c2c58b6a7e9ab7ce9cbbbbf437e5480250435ef40fa5b8fdfbb58c3d` |
| MUT-11 | PASS | Kill dropped commit/branchRev-only stream or stale-read parity mutant | `aaefa81387384ffff1c784dce3e45b9fc8493406aefc497e829572dd0004d405` |
| OF-01 | PASS | Clean install/start/open Office — Работает один штатный запуск/порт; страница доступна без ручного Next/Python процесса | `62f71c5045bca16c90c4bcf150bcba2cf3d16eb1fdd95dd34ac88d57d52be735` |
| OF-02 | Без квитанции | L1→L2→nested L2→L3→back — Stable IDs, selection/camera/readPoint восстановлены; native session link открывает нужную session | — |
| OF-03 | Без квитанции | Active и inactive workers — Неактивные матрёшки остаются видимыми, execution не выводится из наличия session | — |
| OF-04 | PASS | Spatial↔graph↔table — Совпадают разрешённые entity IDs, states, selection, branch и cut | `4f3474d12f7fe980ea1ff60f1f19c674f0a8512b0cc7c7d11f5460f96a707eb2` |
| OF-05 | PASS | 10-я и 20-я комнаты — Нет layout overlap/selection collision из legacy 3×3 | `77c77d3831bf6fe74f162145273c40059be2e6ebf09d6b34be496b815c3cfb5b` |
| OF-06 | Без квитанции | Lot Map — Только подтверждённые typed activities; missing signals не дают fake reasoning/stations | — |
| OF-07 | Без квитанции | Owner attention — Зафиксированный blocker, responsible и evidence найдены без чтения тредов | — |
| OF-08 | Без квитанции | Keyboard/reduced motion/WebGL loss — Все обязательные операции доступны в 2D; animation off не меняет state | — |
| OF-09 | Без квитанции | Event arrives during pinned inspector — Selection не перескакивает; cancelled stale request не переписывает новый scope | — |
| OF-10 | Без квитанции | Viewer/read-only — Mutations не доступны и отвергаются сервером при ручном вызове | — |
| OF-11 | PASS | История до перестройки модулей — Membership соответствует выбранному cut, а не текущему дереву | `63c7da9dfda05d39545bf996d2a2ba19cd5b4cea35c09314f80ceef73dd0b91c` |
| OF-12 | PASS | Timestamp без исходных данных — HISTORY_TIME_UNAVAILABLE; ни одного выдуманного времени | `8689ca9c054416c4f01a8803f8546b1e85b939745924df7e8af96e1babee9139` |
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
| MC-01 | PASS | tools/list обеих заявленных native versions — 36 tools, exact input/output schemas; нет hidden generic mutation | `cacf62c51cc83272a7527e6aae54d3650a4bf5b558c2bfcf84da2351030e0110` |
| MC-02 | Без квитанции | Equivalent API/Office/MCP command — Одинаковая domain delta/отказ/effect intent; audit transport отдельно | — |
| MC-03 | Без квитанции | Same principal/requestId cross-transport retry — Тот же operationId, один commit effect; changed payload отвергнут | — |
| MC-04 | PASS | Lost first ACK — operation.get по requestId либо exact bootstrap retry восстанавливает единственный результат | `9da5bb202b6c671858e3462827609614322cde6e4e0e4db7bdc5073d66d5d514` |
| MC-05 | PASS | Concurrent expected revisions — Один admissible write; второй STALE_REVISION, без partial mutation | `230a7331500d24f6ed577a3913f48d46e2d7b79ab599b48f142a9db8b08e5332` |
| MC-06 | Без квитанции | Spoofed actor/role/grant/session — Closed schema и canonical resolver отклоняют; чужой токен не помогает | — |
| MC-07 | Без квитанции | Advisor/keeper/executor scopes — Positive scope проходит; чужие entities/history/counts/links не видны | — |
| MC-08 | Без квитанции | Rebind/restart/revoke — Stale provider generation отвергнута, subscription закрыта до следующей выдачи | — |
| MC-09 | FAIL | Budget double-allocation — Source/target revisions проверены, сумма funds сохраняется, reserved/unknown не освобождены | `2014dee46f7e7ba86905769eb83894338f94eb7a4314db41afa079022ebc4f3e` |
| MC-10 | PASS | Fork: полномочия/модель — Child paused/unfunded, no irreversible rights; disallowed model/config отклонены | `ed9e7530c87e4c02c385992a9b72ec5c51fe5932766bbb1cacd3cc12030e80ba` |
| MC-11 | Без квитанции | Fresh branch resume — Native prepare/bind/context path реален, новая сессия/workspace изолированы, source продолжает | — |
| MC-12 | PASS | Replay/read-only queries — Model attempts/tools/external effects=0; canonical state hash не изменён | `9535772e1e8feb46933abf3db2d9b812431cb762fcc774a06872f32a9743b963` |
| MC-13 | PASS | History time gaps — Нет fake native events/timestamps, точный HISTORY_TIME_UNAVAILABLE | `50c4e30510aeec1a79b8a89908c83efb7a1f45177bf91ffd170e35997bd83894` |
| MC-14 | PASS | Pagination/resource descriptors — Fixed cut, filters+scope binding, limits; malformed/expired/foreign cursor отказ | `b7a281f85ef978408d6945d05a21cbaa7f144f2288d96279102d95de1c981770` |
| MC-15 | Без квитанции | Mixed-scope commit stream — Count/index относятся только к authorized projection; hidden rows/counts не утекают | — |
| MC-16 | PASS | MCP→Office push — Same commitSeq виден без reload; checkpoint-only и receipt-only cases включены | `f69408e3124992ab32bc7ab168643fd1ca9868832eee76ba4f1b8b81696a5935` |
| MC-17 | PASS | Office→MCP reaction — Fresh read + supported resource notification; no forced model inference | `f35788816e636aaaa25c8ad4873ca2c338c533816b08307966ec29e2cd30fdb5` |
| MC-18 | PASS | Notification capability отсутствует — Profile NOT_QUALIFIED для push, polling не выдаётся за выполненный gate | `458dd64c773beb89d96b3e45ead487557cf521c2a67a54708459d61b28f819c4` |
| MC-19 | Без квитанции | Producer пытается принять свой/fork output — SELF_ACCEPTANCE_FORBIDDEN; separate verifier того же модуля разрешён | — |
| MC-20 | Без квитанции | Verdict на изменённые bytes/criteria — Отказ, старый verdict не окрашивает новый artifact в accepted | — |
| MC-21 | Без квитанции | Export/restore/retry/crash — Manifest/closure проверены, target execution-disabled, no duplicated external actions | — |
| MC-22 | Без квитанции | Source/target transfer — Exact source accepted ref; target CAS; no privilege/budget merge; conflict объяснён | — |
| MC-23 | Без квитанции | Wrong plan/denied tools through real runtime — OpenCode видит корректный tool error, исправляет fixture path; ядро не замокано | — |
| MC-24 | Без квитанции | Actual worker networking/token containment — Runtime достигает /mcp; producer shell/Office не получают owner/SSH/provider/control secrets | — |
| MC-25 | PASS | JSON/MCP protocol cancellation — Отмена transport не отменяет уже принятый domain intent; receipt сохраняется | `14a8b5105f3adc482931bc5d74e893162744c6e3ca92001aca59e6e5f271829c` |
| MC-26 | Без квитанции | Pure deterministic full organization — E2E-01/02/03, zero paid requests, actual outputs/receipts/witnesses | — |
| MC-27 | PASS | Numeric/schema attacks — Extra properties, invalid money/overflow, wrong branch/readPoint, long inputs отклонены | `0585d92ad17301557ade2946cff6518d22ac1bf34bc38c66ed486a6ecbc2320d` |
| MC-28 | PASS | Owner bootstrap organization.create — Fresh IDs, paused/unfunded, duplicate bootstrap request не создаёт вторую org | `8e05eb75d82730d226639eef91c4009a4aa6fbc89fe5a761421ce19969a25e99` |
| MC-29 | Без квитанции | Decision/criteria/structure commands — Typed path покрывает UI; role assignment не создаёт grant; criteria draft versioned | — |
| MC-30 | PASS | Large org/context footprint — Bounded result ≤64KiB, metadata links вместо transcript/full journal | `895d669abacc816a6fcd0b7adc373b730b43329d1ebbbfc1937e311427015e68` |
