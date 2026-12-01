# Приёмка Handoff 2

**HOLD** · handoff2-linux-x64 · 50 PASS · 1 FAIL · 1 NOT_RUN · 94 без квитанций · 30/77 ячеек инвариантов.

Предмет поставки `23769b84692de34ec5749617a25ef475cb8ce17e902efb39f7bc4d85a0039e22`. Оценённый manifest `265e89074b0d451fc81a495bcbbed696843784f08f682b09a1733b6b5f339468`.

Штатный оценщик проверил подписи. В таблицах приведены его результаты и SHA-256 исходных квитанций. [Оценка](assessment.json) · [Manifest](manifest.json) · [Полномочия приёмщиков](engineering-trust.json)

## Инварианты

В заполненной ячейке указан критерий, из квитанции которого оценщик принял наблюдение. Знак «—» означает, что для этого сочетания инварианта и вида проверки свидетельство отсутствует.

| Инвариант | Позитивная проверка | Невалидная команда | Replay / fork | Конкуренция | Сбой / перезапуск | Внешнее наблюдение | Мутация |
| --- | --- | --- | --- | --- | --- | --- | --- |
| INV-01 | UT-01 | UT-01 | PROP-01, UT-01 | — | — | — | MUT-01 |
| INV-02 | PROP-02 | — | PROP-02 | — | — | — | MUT-02 |
| INV-03 | — | — | PROP-02 | — | — | — | MUT-03 |
| INV-04 | PROP-04, UT-05 | UT-05 | — | — | — | — | MUT-04 |
| INV-05 | INT-01, UT-01 | UT-01 | — | INT-01 | INT-01 | — | MUT-05 |
| INV-06 | PROP-03 | PROP-03 | PROP-03 | — | — | — | MUT-06 |
| INV-07 | PROP-03, UT-03 | PROP-03, UT-03 | — | — | — | — | MUT-07 |
| INV-08 | — | — | — | — | — | — | MUT-08 |
| INV-09 | — | — | — | — | — | — | MUT-09 |
| INV-10 | PROP-04 | — | — | — | — | PROP-04 | MUT-10 |
| INV-11 | — | — | — | — | — | — | MUT-11 |

## Все 146 критериев

| Критерий | Результат | Требование из реестра | SHA-256 квитанции |
| --- | --- | --- | --- |
| UT-01 | PASS | Pure transitions preserve declared state invariants and reject invalid transitions | `8770675d69af07ab0a135680df17820562d7949f4d84b2d3976a7eee8018bd52` |
| UT-02 | Без квитанции | Scope/grant intersection never expands authority; current policy beats historical role | — |
| UT-03 | PASS | Integer money reservations/settlement/allocation conserve totals and currencies | `42678bd940f354209637b3e5dc9da1b6768d9be1e11a0f9da457540d3000ded8` |
| UT-04 | Без квитанции | Cursor binds scope/filter/sort/cut/policy/schema and rejects tamper/expiry | — |
| UT-05 | PASS | Canonical intent ignores transport audit, preserves semantics, rejects requestId collision | `ec5001f05680e20aec8e9e329660ed2e7790cf5cb3c14b3c9428dac1ecb43fe6` |
| UT-06 | Без квитанции | Compare separates common-prefix/incremental cost and refuses unjustified equivalence | — |
| CMP-01 | Без квитанции | Form submits typed intent with requestId/expected and renders staged receipt/error | — |
| CMP-02 | Без квитанции | Tree/graph/inspector share entity identity including inactive entities | — |
| CMP-03 | Без квитанции | Claw scene and 2D selection/fallback remain synchronized | — |
| CMP-04 | Без квитанции | History playback controls never issue mutation/inference; keyboard focus remains usable | — |
| INT-01 | PASS | Real SQLite writer commits event/projection/receipt/effect intent atomically | `7833b6af014ac049eb8675ed46a1a14c2b272efe088c46885c728b6edc784eaa` |
| INT-02 | PASS | Snapshot-tail registration/high-water latch loses no commit and applies no duplicate | `0219b857512cf212bf2777fc4ddbc2b884d79a9f21db5cfd595cb6b94b75deb0` |
| INT-03 | Без квитанции | Native binding current grants/generation enforced before command and final effect | — |
| INT-04 | PASS | Real OpenCode HTTP model path reserves/sends/settles scripted calls with accurate accounting; denied/non200/malformed/mismatched reserve ACK yields zero physical provider POST; settlement failure never triggers resend | `5e0acd0d16204d01b0aa475ad41ecfe8032c6fdf99c86086496cdb58403b1581` |
| INT-05 | Без квитанции | Artifact read checks current grant/digest and rejects traversal/symlink/revocation | — |
| INT-06 | Без квитанции | Migrations and historical schema adapters preserve replayable canonical state | — |
| CON-01 | PASS | All closed domain request/response schemas pass positives and reject negatives | `71a81ae3983e4a0860bb372242ea998923275f663160c3e095fdaca08c8485af` |
| CON-02 | Без квитанции | All36 RPC/MCP mappings exhaustive and business parity holds with audit differences explicit | — |
| CON-03 | Без квитанции | Native MCP2025/2026 wire envelopes separate from Sobol payload; unsupported interaction fails explicitly | — |
| CON-04 | Без квитанции | Resource URIs/pages/errors/coverage obey exact contract and current grant scope | — |
| CON-05 | PASS | Contract/evidence/test manifests reject stale hashes,missing IDs,skip/only and wrong artifact | `435e58d00e98c5a4a8924143bc07b7807a054bf4aaa8f54cab7cb108ca2c8c22` |
| PROP-01 | PASS | Generated histories/checkpoints replay to identical semantic digest | `75a5bd733f0a7a300c15962543792933de4420fe58d07f0299a2c51b2bfc1a44` |
| PROP-02 | PASS | Generated forks preserve source and remap all internal/external links correctly | `0980a6d181582ff6ea4b750fc7011c302f5551261e4bdfd0d10de7bbeea251f9` |
| PROP-03 | PASS | Generated allocation/delegation/fork/resume traces conserve budget and narrow authority | `a614ca1bd5cb055ce488622a5fabadcae0bb63a7a68a9ba3d62cedf4d29e8ec6` |
| PROP-04 | PASS | Generated retries/page boundaries/acceptance provenance preserve dedup and query consistency | `2c18a723dbbcb8ceecfe6b41924aebe74ad72d5c68bfdab69a6569b7650d2597` |
| MODEL-01 | Без квитанции | Sequential valid/invalid commands agree with independent reference transitions and all11 invariants | — |
| MODEL-02 | PASS | Concurrent command schedules permit only legal linearizations, CAS and admission fences | `b42f557b38124505e39e370e8717cdc7c81932e24a9f5bf3a5a0b32281b05f9a` |
| MODEL-03 | Без квитанции | Crash/restart/replay/restore schedule preserves state and rejects stale execution authority | — |
| E2E-01 | Без квитанции | Exact clean install→owner bootstrap/funding→task/delegate→defect→repair→independent acceptance | — |
| E2E-02 | NOT_RUN | Working org→historical Claw replay→module fork→MCP experiment→parallel branches→owner compare/transfer | `0f9a401eba2c490bba2e87e1d335f6693f5134c7d3d9124f71a5ad45d7095b78` |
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
| PERF-03 | FAIL | Live stream fanout/slow subscriber/backpressure meets latency with bounded queues | `bb59962a49f79cba748e9f5d02cf46f38be143a9751e146da83b60455aab9755` |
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
| LIFE-01 | PASS | Install exact built artifact in clean host and complete Office/native MCP boot | `a9a9a1c877978c5b0422f6daec4009b82483b5e5ee8f48edd84c51f5514125b9` |
| LIFE-02 | PASS | Supported old schema migrations/replay preserve content and incompatible schema rejected | `9f603a31f1666600f2f981574b3de14bb1fbed6c6a6566afa637df891694639d` |
| LIFE-03 | PASS | Upgrade retains data/artifacts and switches one execution generation safely | `c7c77094729f206cd405a599b22d84790a239f9d7fa948aab968f75163ea5d1d` |
| LIFE-04 | PASS | Rollback uses supported schema or pre-upgrade backup; late new-generation writes fenced | `7309441fd7045611768bd4ef56a17e8e13a964a37b4a6bf828ab41c017de9457` |
| LIFE-05 | PASS | Export/checkpoint restores on different host with closure/digest and owner activation | `c0fb9bed71de28c2c7cc1772054e2ef94a29015f462bf9de91efc64a3a73a185` |
| LIFE-06 | PASS | Corrupt/partial/unsigned or wrong manifest installer and stale release verdict are rejected | `758c9950abbb67e30b07ae6236e0f5a65c3c3e34747e5bc6edd2a2d9931004a2` |
| MUT-01 | PASS | Kill omitted/reordered replay reducer transition mutant | `b7a491cfce353b9152d74d10da2211473c88524501ee11d5558cd093da7fed7a` |
| MUT-02 | PASS | Kill fork alias/write-to-source mutant | `570a3a4d8245f3bb93fadab488ec7ca0cebf840a0f1a53f65d9b5e53bc53197e` |
| MUT-03 | PASS | Kill omitted internal edge remapping mutant | `704d430c7c236e14636ef94be86c7c742b7c3de53b8092b5f8856a77f74176cf` |
| MUT-04 | PASS | Kill removed idempotency lookup/reservation mutant | `16e2c84cf5bad1b567e415029083eeb96966926884528198645abd8ea85dbfd8` |
| MUT-05 | PASS | Kill split transaction and removed CAS variants; record each variant separately | `f16323be345d59bd46223608c48177bdccd9009f6a80cd727aab14da5942f2b4` |
| MUT-06 | PASS | Kill grant-union/self-elevation/stale-binding authorization mutant | `503ea9ae3b77a6ab089f32cac17b1ee2e962738316207ee464722b1b23cd3456` |
| MUT-07 | PASS | Kill budget reservation/source-debit/conservation check mutant | `4425eae9710fa08cfe0c90387978e221c27ddfed19a5ce8f56b376aff8397c99` |
| MUT-08 | PASS | Kill reducer replay invoking native external effect mutant | `fce684db077d0b0730e3c028f50a4e71f02c3c2c44615223b0d71a48d5740e2f` |
| MUT-09 | PASS | Kill pause/final-generation admission check mutant | `68a898dbba54c0c264390172aa2fee5748b98b14649c6c97379de2bc921f9dea` |
| MUT-10 | PASS | Kill producer-lineage/reviewer-signature independence check mutant | `7f195d6b7005ec7d4e3d0147724e7e598e213b7013ff04d1bcd560fba5f45d89` |
| MUT-11 | PASS | Kill dropped commit/branchRev-only stream or stale-read parity mutant | `67bb2d223296235fdfb26b2700800393d2fbdb312d0081efba86a2bfc3163bf1` |
| OF-01 | PASS | Clean install/start/open Office — Работает один штатный запуск/порт; страница доступна без ручного Next/Python процесса | `0dba4b3a195048713fbc34b07622a9e1c5c4f4d542c902fbfa0143776a4fa4cc` |
| OF-02 | Без квитанции | L1→L2→nested L2→L3→back — Stable IDs, selection/camera/readPoint восстановлены; native session link открывает нужную session | — |
| OF-03 | Без квитанции | Active и inactive workers — Неактивные матрёшки остаются видимыми, execution не выводится из наличия session | — |
| OF-04 | PASS | Spatial↔graph↔table — Совпадают разрешённые entity IDs, states, selection, branch и cut | `fd9ad8c5e661c4bedcd3eeff2f58ca0c374742c1e42f6f46f477cc89b4531841` |
| OF-05 | PASS | 10-я и 20-я комнаты — Нет layout overlap/selection collision из legacy 3×3 | `858f775993d558fbc0c2933dcbb6a962f4041b982eb3cf379a55a2eca3643a73` |
| OF-06 | Без квитанции | Lot Map — Только подтверждённые typed activities; missing signals не дают fake reasoning/stations | — |
| OF-07 | Без квитанции | Owner attention — Зафиксированный blocker, responsible и evidence найдены без чтения тредов | — |
| OF-08 | Без квитанции | Keyboard/reduced motion/WebGL loss — Все обязательные операции доступны в 2D; animation off не меняет state | — |
| OF-09 | Без квитанции | Event arrives during pinned inspector — Selection не перескакивает; cancelled stale request не переписывает новый scope | — |
| OF-10 | Без квитанции | Viewer/read-only — Mutations не доступны и отвергаются сервером при ручном вызове | — |
| OF-11 | PASS | История до перестройки модулей — Membership соответствует выбранному cut, а не текущему дереву | `6d59a806a18d7487ebc39ecfc2e68bab2f9e80c641716a1299ef95670850a675` |
| OF-12 | PASS | Timestamp без исходных данных — HISTORY_TIME_UNAVAILABLE; ни одного выдуманного времени | `32ce28f9525a782c068f5c8d3a8aa5964a273f3be7d67838034c82416bd6cdb3` |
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
| MC-01 | PASS | tools/list обеих заявленных native versions — 36 tools, exact input/output schemas; нет hidden generic mutation | `018a1d6000b3f6a1fcc8d316120381eadff7b158e5592f9eea1f69f35461b4ac` |
| MC-02 | Без квитанции | Equivalent API/Office/MCP command — Одинаковая domain delta/отказ/effect intent; audit transport отдельно | — |
| MC-03 | Без квитанции | Same principal/requestId cross-transport retry — Тот же operationId, один commit effect; changed payload отвергнут | — |
| MC-04 | PASS | Lost first ACK — operation.get по requestId либо exact bootstrap retry восстанавливает единственный результат | `fc8ad17d564aef789f600c289824fb38bc378be2f5524716515ea8e87f00a88e` |
| MC-05 | PASS | Concurrent expected revisions — Один admissible write; второй STALE_REVISION, без partial mutation | `3a0d71773f569b33f97069df3e8d946a135ea3ecf0e65a8d9a8089214474a712` |
| MC-06 | Без квитанции | Spoofed actor/role/grant/session — Closed schema и canonical resolver отклоняют; чужой токен не помогает | — |
| MC-07 | Без квитанции | Advisor/keeper/executor scopes — Positive scope проходит; чужие entities/history/counts/links не видны | — |
| MC-08 | Без квитанции | Rebind/restart/revoke — Stale provider generation отвергнута, subscription закрыта до следующей выдачи | — |
| MC-09 | PASS | Budget double-allocation — Source/target revisions проверены, сумма funds сохраняется, reserved/unknown не освобождены | `39bf3898ea31afed0fceec8efef781b4516eabd0b71b4b32fe2e3dcbdf82738e` |
| MC-10 | PASS | Fork: полномочия/модель — Child paused/unfunded, no irreversible rights; disallowed model/config отклонены | `d6f37ff4c95d5ecac94ab46ca7392026f1f21f320572cdba5882dd7df3f6cba2` |
| MC-11 | Без квитанции | Fresh branch resume — Native prepare/bind/context path реален, новая сессия/workspace изолированы, source продолжает | — |
| MC-12 | PASS | Replay/read-only queries — Model attempts/tools/external effects=0; canonical state hash не изменён | `cda3c595508d936e66f4b7e3e6142fcea31edc0a93e370375b2c6a591321a429` |
| MC-13 | PASS | History time gaps — Нет fake native events/timestamps, точный HISTORY_TIME_UNAVAILABLE | `ca012f47b526f23c97bbf66d8cab05408c09907ee0b77d9410711e3641466525` |
| MC-14 | PASS | Pagination/resource descriptors — Fixed cut, filters+scope binding, limits; malformed/expired/foreign cursor отказ | `4f1fa67833060c2b744c6056ff8de4df0867a618be9e9a615b68e4312237f89a` |
| MC-15 | Без квитанции | Mixed-scope commit stream — Count/index относятся только к authorized projection; hidden rows/counts не утекают | — |
| MC-16 | PASS | MCP→Office push — Same commitSeq виден без reload; checkpoint-only и receipt-only cases включены | `97ac81bb581f3951cccb0e21337234d1a1975990bd14fff753624d83babd7cb8` |
| MC-17 | PASS | Office→MCP reaction — Fresh read + supported resource notification; no forced model inference | `f24c3f8cc839ff4b04d3b7637cbc9acf510a850b8b2c97d71565b9035fce3c3d` |
| MC-18 | PASS | Notification capability отсутствует — Profile NOT_QUALIFIED для push, polling не выдаётся за выполненный gate | `2a7c516969b4586c0880e75bdbf20d9d70b6f1f3f8b0753b67bd1acdcee2101f` |
| MC-19 | Без квитанции | Producer пытается принять свой/fork output — SELF_ACCEPTANCE_FORBIDDEN; separate verifier того же модуля разрешён | — |
| MC-20 | Без квитанции | Verdict на изменённые bytes/criteria — Отказ, старый verdict не окрашивает новый artifact в accepted | — |
| MC-21 | Без квитанции | Export/restore/retry/crash — Manifest/closure проверены, target execution-disabled, no duplicated external actions | — |
| MC-22 | Без квитанции | Source/target transfer — Exact source accepted ref; target CAS; no privilege/budget merge; conflict объяснён | — |
| MC-23 | Без квитанции | Wrong plan/denied tools through real runtime — OpenCode видит корректный tool error, исправляет fixture path; ядро не замокано | — |
| MC-24 | Без квитанции | Actual worker networking/token containment — Runtime достигает /mcp; producer shell/Office не получают owner/SSH/provider/control secrets | — |
| MC-25 | PASS | JSON/MCP protocol cancellation — Отмена transport не отменяет уже принятый domain intent; receipt сохраняется | `85b5b1bed1dd84930182eb2ba999b22b9804c5b878b3e615f705607ce9ad18a9` |
| MC-26 | Без квитанции | Pure deterministic full organization — E2E-01/02/03, zero paid requests, actual outputs/receipts/witnesses | — |
| MC-27 | PASS | Numeric/schema attacks — Extra properties, invalid money/overflow, wrong branch/readPoint, long inputs отклонены | `1d77c6b0f109de0e1faf8d121a128fee4efd36f5588a2764e5420f8a18c96f6a` |
| MC-28 | PASS | Owner bootstrap organization.create — Fresh IDs, paused/unfunded, duplicate bootstrap request не создаёт вторую org | `9c845ee8af7a1a23323f748007f21a7c1e504ee3fd5a180297f78665314b8027` |
| MC-29 | Без квитанции | Decision/criteria/structure commands — Typed path покрывает UI; role assignment не создаёт grant; criteria draft versioned | — |
| MC-30 | PASS | Large org/context footprint — Bounded result ≤64KiB, metadata links вместо transcript/full journal | `269a53558bec35cf9c3613d50cfbd4046d60fd4bde8743bb7c87a65bf41be3a9` |
