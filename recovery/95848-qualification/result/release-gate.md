# Приёмка Handoff 2

**HOLD** · handoff2-linux-x64 · 48 PASS · 1 FAIL · 0 NOT_RUN · 97 без квитанций · 27/77 ячеек инвариантов.

Предмет поставки `46c45b2abf9ec3b6b897ecae0c5ddb00a5e027b6e758bcc64c034761ddf3ae69`. Оценённый manifest `e745ffea9f00797cdd1243ba1a569c009e048db96e2ce2687727e0983ab8fe46`.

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
| UT-03 | PASS | Integer money reservations/settlement/allocation conserve totals and currencies | `f7899e050414d08b8e780a3fe4845988ca82cebab2d682592e082d598ecb98bb` |
| UT-04 | Без квитанции | Cursor binds scope/filter/sort/cut/policy/schema and rejects tamper/expiry | — |
| UT-05 | PASS | Canonical intent ignores transport audit, preserves semantics, rejects requestId collision | `ef98152777d394f26c9b76d7569d157c034270774192bb64549c95a4de0d9ec2` |
| UT-06 | Без квитанции | Compare separates common-prefix/incremental cost and refuses unjustified equivalence | — |
| CMP-01 | Без квитанции | Form submits typed intent with requestId/expected and renders staged receipt/error | — |
| CMP-02 | Без квитанции | Tree/graph/inspector share entity identity including inactive entities | — |
| CMP-03 | Без квитанции | Claw scene and 2D selection/fallback remain synchronized | — |
| CMP-04 | Без квитанции | History playback controls never issue mutation/inference; keyboard focus remains usable | — |
| INT-01 | PASS | Real SQLite writer commits event/projection/receipt/effect intent atomically | `455cdf67b094a95441a8bc48d37837bd60281f317695049fa11bf855ba96230d` |
| INT-02 | PASS | Snapshot-tail registration/high-water latch loses no commit and applies no duplicate | `e432a25842389ca6abdfa2224180f9f0b16d19ab51d1227fc3291aabbcfec45e` |
| INT-03 | Без квитанции | Native binding current grants/generation enforced before command and final effect | — |
| INT-04 | PASS | Real OpenCode HTTP model path reserves/sends/settles scripted calls with accurate accounting; denied/non200/malformed/mismatched reserve ACK yields zero physical provider POST; settlement failure never triggers resend | `49eb412a6a2225eaf62bda75e1929101f33e6701524ce738b164cc593aec55f6` |
| INT-05 | Без квитанции | Artifact read checks current grant/digest and rejects traversal/symlink/revocation | — |
| INT-06 | Без квитанции | Migrations and historical schema adapters preserve replayable canonical state | — |
| CON-01 | PASS | All closed domain request/response schemas pass positives and reject negatives | `6222e02d48f15f76de4ddcc12efb54fe142cb2fb66aa316c9ebde076b845d544` |
| CON-02 | Без квитанции | All36 RPC/MCP mappings exhaustive and business parity holds with audit differences explicit | — |
| CON-03 | Без квитанции | Native MCP2025/2026 wire envelopes separate from Sobol payload; unsupported interaction fails explicitly | — |
| CON-04 | Без квитанции | Resource URIs/pages/errors/coverage obey exact contract and current grant scope | — |
| CON-05 | PASS | Contract/evidence/test manifests reject stale hashes,missing IDs,skip/only and wrong artifact | `808ce8041c7c47301d74ec308faaabaf04173e960810ce6a073e20603fd082c7` |
| PROP-01 | PASS | Generated histories/checkpoints replay to identical semantic digest | `d6e2f11cbc76746bc2f7f6a5b3ae71d10b2371f868bf614d1518be16f6e36726` |
| PROP-02 | PASS | Generated forks preserve source and remap all internal/external links correctly | `3196a4e8a870669918282e3cc933fcb9c0d473a598b4c6f2528b254669eeeee5` |
| PROP-03 | PASS | Generated allocation/delegation/fork/resume traces conserve budget and narrow authority | `acc4e597dccec4d69103beadeaba711f1683cd7381a976330270699649ccc490` |
| PROP-04 | PASS | Generated retries/page boundaries/acceptance provenance preserve dedup and query consistency | `b49c0906587ae0bf82a8148fa418b2414c75db07a6dcc1c710a9ee686a6569b5` |
| MODEL-01 | Без квитанции | Sequential valid/invalid commands agree with independent reference transitions and all11 invariants | — |
| MODEL-02 | PASS | Concurrent command schedules permit only legal linearizations, CAS and admission fences | `fab7b7dfb9613e39b60d2fbc515b2bb2d95a4ecc14eead44611a07b3c2e0c32c` |
| MODEL-03 | Без квитанции | Crash/restart/replay/restore schedule preserves state and rejects stale execution authority | — |
| E2E-01 | Без квитанции | Exact clean install→owner bootstrap/funding→task/delegate→defect→repair→independent acceptance | — |
| E2E-02 | FAIL | Working org→historical Claw replay→module fork→MCP experiment→parallel branches→owner compare/transfer | `ffacbe8c3599daef0031834e378dd70756e6b7ddfcec99dea4b2d91652fd2ca4` |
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
| LIFE-01 | PASS | Install exact built artifact in clean host and complete Office/native MCP boot | `6be99c1c1cf0f94326c8cf8e95b0ebbfa57529efb681f453c3a1ca6e50d7d859` |
| LIFE-02 | PASS | Supported old schema migrations/replay preserve content and incompatible schema rejected | `70a36285af385e8412ea8d2e890860963c9db027bc251ec22b21c7e0b1570283` |
| LIFE-03 | PASS | Upgrade retains data/artifacts and switches one execution generation safely | `175b753d0f18baef2564a0420cc529b9a752f438cc1734cebc2be6e5509d3a64` |
| LIFE-04 | PASS | Rollback uses supported schema or pre-upgrade backup; late new-generation writes fenced | `3f041c919322c8b6045e1aadc4ecaff1985492d3bb1cead9f915a0ecd250d1a2` |
| LIFE-05 | Без квитанции | Export/checkpoint restores on different host with closure/digest and owner activation | — |
| LIFE-06 | PASS | Corrupt/partial/unsigned or wrong manifest installer and stale release verdict are rejected | `d2481ae0f6384b625f4ab442c20256295f00ffb45ed9aa9607bfb25b9d1647c8` |
| MUT-01 | PASS | Kill omitted/reordered replay reducer transition mutant | `599cb6de8b19a356b3e5856a55654dda37b7a17216f30eb1a7286fd7e3f093c6` |
| MUT-02 | PASS | Kill fork alias/write-to-source mutant | `f2cd885d83359c1df309594a87efe0314f3eca717d3eb185c3b1fd822e8fd530` |
| MUT-03 | PASS | Kill omitted internal edge remapping mutant | `31899cf4e24dd4b2525434d3f06ab5cd9d2f86c244395f2c52db08800c26b5ca` |
| MUT-04 | PASS | Kill removed idempotency lookup/reservation mutant | `ead41d7ffa6e2731e39eb92d2bdda241cabf988156d13d9781316f7fec0e5109` |
| MUT-05 | PASS | Kill split transaction and removed CAS variants; record each variant separately | `ceff60c62bc9d9501dddf079418b73de7e42185d443d134cb11a045eec111462` |
| MUT-06 | PASS | Kill grant-union/self-elevation/stale-binding authorization mutant | `0fbb2691d2ae037650edd8a843e7626d4fe753df9ecf352e39998a2a1ad5ff68` |
| MUT-07 | PASS | Kill budget reservation/source-debit/conservation check mutant | `0254ba149fcf1d35a76918b11a7d6e07432542ebd6673e2a07bf3a37d6b519fd` |
| MUT-08 | PASS | Kill reducer replay invoking native external effect mutant | `e72a27bcb1992f14c21e1790f1937e1ab26437960dd8a9e7f9dd53922ed4855e` |
| MUT-09 | PASS | Kill pause/final-generation admission check mutant | `0a10ce8f32461c5e1db4e1e2f7f6dce77e167d997c48d8859ca74926a9587b4e` |
| MUT-10 | PASS | Kill producer-lineage/reviewer-signature independence check mutant | `8c82a5a33f75d60a64ff9c3b68d6d54511d631266a503155640269579b5df34b` |
| MUT-11 | PASS | Kill dropped commit/branchRev-only stream or stale-read parity mutant | `2556df5074bc9a6af12031317ccc3c412cfe119f56caa1fe49a79d000dd38432` |
| OF-01 | PASS | Clean install/start/open Office — Работает один штатный запуск/порт; страница доступна без ручного Next/Python процесса | `b5a2e6a38bc62130f0913df64db94c04daefbe0a0a1cef40be48430ab1fc7648` |
| OF-02 | Без квитанции | L1→L2→nested L2→L3→back — Stable IDs, selection/camera/readPoint восстановлены; native session link открывает нужную session | — |
| OF-03 | Без квитанции | Active и inactive workers — Неактивные матрёшки остаются видимыми, execution не выводится из наличия session | — |
| OF-04 | PASS | Spatial↔graph↔table — Совпадают разрешённые entity IDs, states, selection, branch и cut | `1947e4390fb7573fe8835219a6614d6e9647b4ddb51ec9063d134f2a0de16f0f` |
| OF-05 | PASS | 10-я и 20-я комнаты — Нет layout overlap/selection collision из legacy 3×3 | `243e4e15d38c261ba17c54c9756d70f46cbb35c1e27976ea75cdc1afe6423da7` |
| OF-06 | Без квитанции | Lot Map — Только подтверждённые typed activities; missing signals не дают fake reasoning/stations | — |
| OF-07 | Без квитанции | Owner attention — Зафиксированный blocker, responsible и evidence найдены без чтения тредов | — |
| OF-08 | Без квитанции | Keyboard/reduced motion/WebGL loss — Все обязательные операции доступны в 2D; animation off не меняет state | — |
| OF-09 | Без квитанции | Event arrives during pinned inspector — Selection не перескакивает; cancelled stale request не переписывает новый scope | — |
| OF-10 | Без квитанции | Viewer/read-only — Mutations не доступны и отвергаются сервером при ручном вызове | — |
| OF-11 | PASS | История до перестройки модулей — Membership соответствует выбранному cut, а не текущему дереву | `d2d8a6dd60f8bcaf40b389975fd24036b2575a62d60c0b2029443f7e51b3d5a1` |
| OF-12 | PASS | Timestamp без исходных данных — HISTORY_TIME_UNAVAILABLE; ни одного выдуманного времени | `d8a980db44c2207acda4b59fd2720d1f93c92c30712a4f6c121901e6e990f186` |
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
| MC-01 | PASS | tools/list обеих заявленных native versions — 36 tools, exact input/output schemas; нет hidden generic mutation | `7e3668ebf869177d6beb2dafcaa02928547783ee1c13e6323596d1a625de845d` |
| MC-02 | Без квитанции | Equivalent API/Office/MCP command — Одинаковая domain delta/отказ/effect intent; audit transport отдельно | — |
| MC-03 | Без квитанции | Same principal/requestId cross-transport retry — Тот же operationId, один commit effect; changed payload отвергнут | — |
| MC-04 | PASS | Lost first ACK — operation.get по requestId либо exact bootstrap retry восстанавливает единственный результат | `d8a5ced01468f9d823793ee0f9f1b54ddc6ab5d144b055d8cc8ddda9d12b25aa` |
| MC-05 | PASS | Concurrent expected revisions — Один admissible write; второй STALE_REVISION, без partial mutation | `770ee83930aca7662c7cd1661145c2f972ae84fe23cf1e829a1244f2c548db58` |
| MC-06 | Без квитанции | Spoofed actor/role/grant/session — Closed schema и canonical resolver отклоняют; чужой токен не помогает | — |
| MC-07 | Без квитанции | Advisor/keeper/executor scopes — Positive scope проходит; чужие entities/history/counts/links не видны | — |
| MC-08 | Без квитанции | Rebind/restart/revoke — Stale provider generation отвергнута, subscription закрыта до следующей выдачи | — |
| MC-09 | PASS | Budget double-allocation — Source/target revisions проверены, сумма funds сохраняется, reserved/unknown не освобождены | `8816dd9b86ada094d1b0569cfc6fb61383cd058fdc2b28a912aaca412ed530c3` |
| MC-10 | PASS | Fork: полномочия/модель — Child paused/unfunded, no irreversible rights; disallowed model/config отклонены | `7f6bfeb2c753389f774e30a2936c7ffa6c315580d31e152426d941e00884fbf4` |
| MC-11 | Без квитанции | Fresh branch resume — Native prepare/bind/context path реален, новая сессия/workspace изолированы, source продолжает | — |
| MC-12 | PASS | Replay/read-only queries — Model attempts/tools/external effects=0; canonical state hash не изменён | `7601a1e151f8bb5e29d573b40ed548402e5326e63b4cfb9687c0171ef458b80c` |
| MC-13 | PASS | History time gaps — Нет fake native events/timestamps, точный HISTORY_TIME_UNAVAILABLE | `2bda7eb2f38efc68d515cbc19d5dd5507bd843abee94d9b9cb864cd8e61a391d` |
| MC-14 | PASS | Pagination/resource descriptors — Fixed cut, filters+scope binding, limits; malformed/expired/foreign cursor отказ | `da898777510c709c7c9f7936f8b6abd98a1b20a60dc8091e1a9e748f9e14b95f` |
| MC-15 | Без квитанции | Mixed-scope commit stream — Count/index относятся только к authorized projection; hidden rows/counts не утекают | — |
| MC-16 | PASS | MCP→Office push — Same commitSeq виден без reload; checkpoint-only и receipt-only cases включены | `964533b28f326f48c4f9e4be799e8705f795da6d17fd9daa709e4fff3cc19bcb` |
| MC-17 | PASS | Office→MCP reaction — Fresh read + supported resource notification; no forced model inference | `2d273a7e8924858465d4dce27440da3e7557b991a9c211f270080106ff1a53e2` |
| MC-18 | PASS | Notification capability отсутствует — Profile NOT_QUALIFIED для push, polling не выдаётся за выполненный gate | `727a9d74c19f8265046f3347a2adbc5b0abacc86d3e3397ef339eddfbcd4067d` |
| MC-19 | Без квитанции | Producer пытается принять свой/fork output — SELF_ACCEPTANCE_FORBIDDEN; separate verifier того же модуля разрешён | — |
| MC-20 | Без квитанции | Verdict на изменённые bytes/criteria — Отказ, старый verdict не окрашивает новый artifact в accepted | — |
| MC-21 | Без квитанции | Export/restore/retry/crash — Manifest/closure проверены, target execution-disabled, no duplicated external actions | — |
| MC-22 | Без квитанции | Source/target transfer — Exact source accepted ref; target CAS; no privilege/budget merge; conflict объяснён | — |
| MC-23 | Без квитанции | Wrong plan/denied tools through real runtime — OpenCode видит корректный tool error, исправляет fixture path; ядро не замокано | — |
| MC-24 | Без квитанции | Actual worker networking/token containment — Runtime достигает /mcp; producer shell/Office не получают owner/SSH/provider/control secrets | — |
| MC-25 | PASS | JSON/MCP protocol cancellation — Отмена transport не отменяет уже принятый domain intent; receipt сохраняется | `d7d9a4b541a19a50e1ae360800940a56a1a109995ca8814324d738ad4764b5d3` |
| MC-26 | Без квитанции | Pure deterministic full organization — E2E-01/02/03, zero paid requests, actual outputs/receipts/witnesses | — |
| MC-27 | PASS | Numeric/schema attacks — Extra properties, invalid money/overflow, wrong branch/readPoint, long inputs отклонены | `7880556a35d00089dd864fc1b59decf1939d80fc8c09d32ad36877983224b4ca` |
| MC-28 | PASS | Owner bootstrap organization.create — Fresh IDs, paused/unfunded, duplicate bootstrap request не создаёт вторую org | `a0dc310569484d497ee9e324e8f95ac0d348ae925d3aab76462ae50c2cfc005c` |
| MC-29 | Без квитанции | Decision/criteria/structure commands — Typed path покрывает UI; role assignment не создаёт grant; criteria draft versioned | — |
| MC-30 | PASS | Large org/context footprint — Bounded result ≤64KiB, metadata links вместо transcript/full journal | `2c3bfd731266c0b4208acc7159f46d9889308bcd64734ecc018f38b33608dde6` |
