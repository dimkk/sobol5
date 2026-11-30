# Поздняя сверка действующих работ — 30.11.2026, 18:08 МСК

Эта сверка дополняет исходный audit срез279c/bbafb. Main и integration не изменились; PR23 по-прежнему draft/open, merged=false. Runtime tree audit и предложенная архитектура остаются применимыми к своим точным SHA. Следующие **не слитые** линии появились/изменились во время подготовки документа.

## Не начинать повторно

| PR | Head / base | Фактический scope |
| --- | --- | --- |
| [#32](https://github.com/dimkk/sobol5/pull/32) | cc16478f5b8a999d06823910fdc397a33d7fff6e / work/h2-product-integration | 16 qualification/workflow files: cold portable organization, repaired signed result, roles/plan/criteria, reviewer tuple, branch barrier, effect reconciliation и receiving installation. Продолжение #22/#31, не новый продуктовый runtime |
| [#33](https://github.com/dimkk/sobol5/pull/33) | 720410be3c638d06517f433a09cd05690a66af2e / work/h2-product-integration | Четыре файла: explicit SOBOL_OFFICE_REQUEST_VECTORS из staged demo, fixture lookup, nominal Effect error brand, соответствующий product tree pin. Закрывает две ранее обнаруженные ошибки bbafb; это уже существующая работа |
| [#29](https://github.com/dimkk/sobol5/pull/29) | 87f43415060b5274a410f06983044146f4a191b7 / work/h2-control-facade | Qualification branch продвинулась после прежних чтений19d8/e7d8; не считать её результатом integration |
| [#27](https://github.com/dimkk/sobol5/pull/27) | e83196d6bbbc871d79867b8a65a0598a1576701c | Ранее установленный оставшийся witness-key fix |
| [#30](https://github.com/dimkk/sobol5/pull/30) | f45f8e7527e9b63e93f07f78b55476017ac8c1ac | Основные runtime changes перенесены иначе; нельзя повторно применять весь PR/старый lock |

## CI новых ветвей не меняет verdict main/integration автоматически

**#33 /720410be.** В [run46443543717](https://github.com/dimkk/sobol5/actions/runs/46443543717) source, worker, OpenCode, office-control, native-business-mutations и native — SUCCESS. Independent product/siblings/restored-workspace/audit также SUCCESS. Но installed offline, Office visual/pressure и donor cutover — FAILURE; receiver на момент18:08 МСК ещё in_progress; recover-installed — SKIPPED. Более ранний [run46442895627](https://github.com/dimkk/sobol5/actions/runs/46442895627) также прошёл native, но installed jobs там были skipped. [Host cutover type/fencing run46442895218](https://github.com/dimkk/sobol5/actions/runs/46442895218) проходит оба jobs.

**#32 /cc16478f.** В [run46443590686](https://github.com/dimkk/sobol5/actions/runs/46443590686) native/worker/OpenCode и independent product/siblings/workspace/audit — SUCCESS, но source, office-control и native-business-mutations — FAILURE; installed Office/cutover/offline/recover — SKIPPED. Подробные причины этих новых failures не квалифицированы данным architecture audit.

Следовательно, утверждение «ошибка fixture ещё не исправлена нигде» теперь неверно. Она остаётся на integrationbbafb, но её существующий fix33 уже проходит native на своём SHA. При продолжении нужно review/reuse33 и работать с установленными отказами, а не писать аналогичное исправление заново.

Открытые PR не сливались этим аудитом. Current H2 release — **HOLD**; прошедший job с именем decision либо component/native PASS не заменяет exact installed release verdict. Архитектурный hold23 сохраняется независимо от будущего исправления функциональных отказов.

## Дальнейшие разрешённые действия

Review существующего33 и результаты exact kit; продолжить уже существующий32 independent acceptance; проверить27 unique fix; сохранить новые и исторические exact artifacts. Любой следующий head и его receipts фиксировать отдельно. Предложенную архитектурную миграцию не начинать до owner approval.
