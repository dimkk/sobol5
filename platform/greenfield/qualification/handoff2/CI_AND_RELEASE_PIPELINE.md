# CI_AND_RELEASE_PIPELINE

## 1. Принцип поставки

Build один раз создаёт candidate для конкретной OS/arch. Все последующие проверки, независимая приёмка и promotion относятся к **тем же bytes и manifest**. Изменение source, locks, schemas, migrations, assets, fixture или обязательных tests создаёт новый candidate и инвалидирует затронутые доказательства. Пересборка после qualification не называется тем же релизом. Исключение для метода проверки: mutation campaign создаёт изолированные mutant builds с base candidate digest + exact mutation patch digest. Они никогда не публикуются и не заменяют baseline artifact; полная installed release suite выполняется на неизменённом candidate.

Схема — проект текущей поставки Office/MCP/приложения. Firewall/cryptographic storage остаются отдельным next-delivery пакетом; их реализация не является блокером этого pipeline. Текущая сборка не рекламирует ещё не существующие cryptographic isolation guarantees.

## 2. Что переиспользуется фактически

Из pinned T3 берутся pnpm/Vite+ workspace commands, frozen lockfile/toolchain, dependency-aware CI selection, native Effect tests, web/browser infrastructure, scripts/scenarios/prove, release smoke, archive/desktop упаковка, existing update compatibility механизм. Root Node=26.13.1, pnpm=12.14.0; версии не заменяются установленной в случайном runner Node без явного диагностического статуса.

T3 ci-changes.cjs выбирает затронутые packages и dependents, а при неразрешимом diff запускает полный набор. Required Check агрегирует status. Для Соболя добавляется **безусловный минимальный продуктовый slice и manifest обязательных scenario IDs**: path filter не должен сделать E2E/Fork/Auth проверки невидимыми. Full qualification не использует changed-only selection.

В current Sobol уже существуют candidate, organization-qualification, retained-recovery, delegation, portable-review и release-assessment workflows. Их расширяют и объединяют evidence contracts, а не заменяют новой системой. Independent product verifier запускается отдельно от producer; release assess использует scoped Ed25519 receipts и exact hashes, возвращает qualified_for_scope/hold и activated:false. Существующий negative hold fixture не выдаётся за release PASS. Источники — T3_ENGINEERING_REFERENCE §4–6.

## 3. Уровни запуска

| Gate | Когда | Обязательный состав | Целевой feedback budget, не измеренный результат |
|---|---|---|---|
| G-LOCAL | Перед commit/PR, повторим локально | Format/lint/typecheck affected packages, contracts, focused units, regression counterexample, один no-paid native vertical slice по изменяемому seam | Обычно до 5 min после warm install; slow tests отдельно |
| G-PR | Каждый PR и merge queue | Frozen install, generated-contract drift, all critical units/contracts, targeted integration, fixed seeded property/model smoke, real API/MCP/Office slice, impacted browser/visual tests, source/test manifest integrity | Цель до 20 min с parallel jobs; budget не разрешает пропуск required |
| G-INTEGRATION | Candidate/merge main, перед объединением feature packages | Полные E2E-01/02/03, concurrency/fault/security, all 36 mappings, actual workers, migrations/install/restore и changed platform tests | По измеренной длительности; без paid model |
| G-NIGHTLY | Расширение поиска, не замена PR/release | Большие seeded campaigns и shrink, large org/event scales, soak/leak, scheduler permutations, все critical mutations, cross-platform расширение | Сохраняет seeds и failing minimal traces |
| G-RELEASE | Exact built distribution до promotion | Clean install без checkout, full required product suite, offline assets, update/rollback/other-host restore, full selected invariant/mutation evidence, security/perf budgets, independent signed verdict | Полный manifest; ни один обязательный тест не missing/skipped/not_run |
| G-REAL | Отдельно, только по явному разрешению | Actual paid provider/model capability, reasoning/vision/compaction, quality/cost experiments с budget cap | Не является условием бесплатной инженерной квалификации; может быть отдельным product capability gate |

Fast source jobs могут использовать caches, но cache key включает toolchain, lock, target, source и relevant test/config hash. Release qualification не принимает чужой report только потому, что GitHub job был зелёным. Native runtime/provider/OS behaviour проверяется на фактической поддерживаемой платформе.

## 4. Candidate graph

~~~mermaid
flowchart TD
  Source["Pins, source, locks"] --> Build["Build и immutable manifest"]
  Build --> Fast["Contracts, unit, integration"]
  Build --> Product["Installed E2E, browser, lifecycle"]
  Build --> Safety["Security, fault, invariants, performance"]
  Fast --> Evidence["Полный evidence dossier"]
  Product --> Evidence
  Safety --> Evidence
  Evidence --> Review["Независимый verifier"]
  Review --> Gate["qualified_for_scope или hold"]
  Gate --> Promote["Promotion тех же artifacts"]
~~~

Promotion разрешает публикацию дистрибутива в пределах согласованного release процесса. Production activation/cutover остаётся отдельно авторизованной операцией. CI не запускает платный inference и не меняет работающую организацию владельца.

## 5. Build manifest и доказательства

Candidate manifest имеет schemaVersion, productVersion, productCommit, sourceTreeHash, T3/OpenCode pins и patch provenance, toolchain image/digest, pnpm lock hash, platform/arch, build inputs, contracts digest, migration range, artifacts с bytes/sha256, license/SBOM manifest, supported capabilities и required test manifest digest. Timestamp и build identity находятся отдельно от воспроизводимого содержимого.

Test evidence содержит candidate digest, suite/test IDs, test source/config/fixture hashes, seed, OS/browser/runtime profile, start/end, real execution count, status, assertions summary, observed state/receipt/artifact/effect hashes, logs/trace refs и sanitizer version. Не записываются настоящие provider tokens или клиентские данные. Native synthetic provider traffic содержит только тестовые данные.

Independent receipt связывает reviewer identity/key, criteria version, exact candidate/evidence inputs, per-criterion verdict и unresolved items. Producer не владеет reviewer signing key. Review scope нельзя расширить после подписи. Missing/not_run/failed обязательное evidence даёт hold; owner decision не превращает отрицательную проверку в положительную.

## 6. Локальная воспроизводимость

Один documented qualification entrypoint принимает immutable candidate, suite selection, seed, artifact output directory и platform profile. Он вызывает существующие pnpm/vp/scripts команды. CI и developer запускают одинаковые suite definitions; CI-specific secrets нужны только публикации/signing и отдельному authorized real-provider lane.

Проектные команды могут быть оформлены как sobol:check, sobol:qualify и sobol:release:verify, но финальные имена утверждаются implementation PR и не описываются как уже существующие. Для текущего patch path entrypoint сначала реконструирует exact lock candidate; после monorepo migration использует тот же manifest и suites. Нельзя иметь один production build для CI и другой облегчённый build для локальных E2E.

Fixture model/provider запускается loopback с тестовыми credentials; server/OpenCode выполняют обычный путь. В qualification записывается actual provider endpoint fingerprint и request trace, чтобы нельзя было заменить real path вызовом canned domain response. Время и randomness управляются manifest; реальные kernel/process failure tests сохраняют фактический schedule.

## 7. Правила обязательного агрегатора

Агрегатор читает версионируемый expected-tests manifest, не список случайно выполненных тестов. У каждой required platform/scenario пары есть status и evidence digest. Поддерживаются PASS, FAIL, NOT_RUN, NOT_EXERCISED, UNSUPPORTED, BLOCKED; только PASS удовлетворяет обязательному gate. Declarative unsupported platform исключается из release claim заранее, а не во время неудачного запуска.

Нулевое число тестов, missing artifact, только лог «ok», dropped assertion count, skip/todo/only, quarantined required scenario и stale report — hold. Изменения baseline/threshold/test selection reviewable и отмечаются в dossier. Retries сохраняют все outcomes: flaky recovery не скрывает первый отказ. Schema-only PASS публикуется с узким scope и не удовлетворяет native/browser/release gate.

Affected-path экономия сохраняется для быстрых jobs. Core policy/transaction/history/runtime/contracts/client stream/CI changes принудительно запускают critical suite независимо от path heuristics. Изменение самих tests/runner/evidence parser также требует независимого review, иначе producer мог бы ослабить способ проверки собственного результата.

## 8. Релиз, установка и возврат

Release pipeline переиспользует существующий T3 archive/desktop порядок и supply-chain hooks, но заменяет product IDs, URLs, update feed и signing identities на Соболь. Checksum, OIDC provenance и platform code signing не смешиваются: каждый capability явно отражён в manifest. Отсутствие собственной signing инфраструктуры нельзя маскировать upstream подписью.

Release qualification создаёт чистый host без checkout, устанавливает artifact штатным installer, открывает Office, проходит native MCP и E2E scenarios. Повторяет previous-supported-version upgrade, migration interruption, rollback и checkpoint restore на другой машине. Если platform поддерживает только schema-forward migration, rollback использует проверенный pre-upgrade snapshot и execution fencing, а не старый binary поверх новой DB.

T3 updater и Sobol retained recovery не должны одновременно владеть activation. Выбранный authoritative lifecycle path документируется: native install/update для binaries; Sobol retained release/data snapshot и generation guards для предметной continuity. Auto-pruning не удаляет единственную retained rollback версию/backup до expiry policy и успешной новой qualification. Lease/retention проверяется тестом.

Нельзя автоматически продолжать неизвестный внешний эффект после restore или replay. Release test external sink регистрирует attempt IDs; duplication/unknown reconciliation видны в receipt. Наблюдения owner/UI не заменяют этот ledger.

## 9. Развитие по инкрементам

QE1 добавляет contracts/fixture baseline одновременно с OM1–OM3. QE2 подключает same scenario API/MCP/Office и model-based invariants вместе с OM4/OM7. QE3 добавляет Claw3D browser/visual/perf/fault/security вместе с OM5/OM6/OM8. QE4 подключает exact distribution/install/upgrade/release и независимые receipts вместе с OM9/L1/R1. AE1 source normalization идёт отдельно с equivalence evidence.

Первый vertical slice не ждёт полного nightly harness. Каждый PR добавляет meaningful tests к своей новой семантике. Полный release gate остаётся обязательным для финальной поставки; поэтапность разработки не означает перенос обещанных Office/MCP/E2E на следующую версию.
