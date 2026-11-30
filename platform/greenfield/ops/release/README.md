# Решение о готовности выпуска

`assess.py` читает каталог точного комплекта выпуска и проверяет квитанции по единому реестру R1. Команда работает офлайн. Её результат относится к указанному профилю. Решение о фактическом переключении остаётся отдельной операцией.

```sh
python3 platform/greenfield/ops/release/assess.py /private/release-dossier \
  --expect-profile controlled-migration --manifest-sha256 "$INDEPENDENT_DOSSIER_DIGEST" \
  --trust /private/review-authorities.json --trust-sha256 "$EXTERNAL_TRUST_DIGEST"
```

Получатель сверяет два якоря по независимому каналу. Доверенный список содержит публичные Ed25519-ключи и критерии, которые вправе подтверждать каждый проверяющий. Ключи принятия и исходные секреты хранятся вне кандидата. В комплексном профиле вывод `qualified_for_scope` означает, что подписанты предоставили положительное подтверждение по каждому критерию для этих байтов и настроек. Решение не подменяет содержательную работу проверяющего. При недостающей или отрицательной квитанции выводится `hold` и код 1, при повреждённом комплекте или недоверенной подписи — код 2.

| Запись | Содержание |
| --- | --- |
| `manifest.json` | `format=sobol.release-dossier/v1`, SHA-256 файла subject и список хешей квитанций. Независимый якорь фиксирует весь состав. |
| `subject.json` | `format=sobol.release-subject/v1`, профиль, SHA-256 реестра, `producerKeys` и `inputs`. Эти ссылки закрепляют оба исполняемых файла, свод хешей, SBOM, lock, конфигурацию, reducer, модель и разрешения, исходный checkpoint и область миграции и полный манифест установленного поколения `runtimeClosure`. Он фиксирует Node, зависимости и их версии. Верификатор сверяет входы выпуска с файлами этого поколения. |
| `objects/<sha256>` | Фактические байты входов и доказательств. Получатель вычисляет SHA-256 потоково. |
| `receipts/<sha256>` | Тело с format `sobol.release-verdict/v1`, хешем subject, критерием, исходом, отпечатком подписанта и хешами доказательств. Подпись Ed25519 в base64 покрывает канонические JSON-байты тела по правилам acceptance/freeze.py. |
| Внешний trust | `format=sobol.release-trust/v1`, словарь `reviewers` по SHA-256 DER-представления публичного ключа. Каждая запись содержит `publicKey` в PEM и допустимые `criteria`. |

Организационный профиль покрывает 11 критериев замороженной рубрики. Профиль контролируемого переноса дополнительно охватывает технические и предметные результаты, семейства MIG, STA, UPD и SELFUPD и открытые критические дефекты. Репозиторий содержит тестовые сценарии решения, включая неверный предмет подписи, смешение ролей и утрату доказательства. Работа с настоящим досье требует фактических независимых квитанций по заявленному объёму.

## Сборка досье на Linux

| Поле `inputs` | Какой файл передать |
| --- | --- |
| `candidateLock` | Закреплённый `candidate.lock.json`. |
| `buildInventory` | Созданный при сборке `build-output.sha256`. |
| `buildInputsSBOM` | Перечень установленных сборочных зависимостей `build-inputs.cdx.json`. |
| `t3Executable` | Фактически проверенный T3 `apps/server/dist/bin.mjs`. |
| `openCodeExecutable` | Исполняемый файл OpenCode из проверенного дистрибутива. |
| `runtimeClosure` | Манифест `runtime.json` той установки, для которой проверены бинарники, Node и зависимости. После автономной квалификации его копия называется `runtime-closure.json`. |
| `config` | Версионированная конфигурация проверяемого развёртывания. В инженерном примере это закреплённый образ worker. |
| `reducer` | Исходник детерминированной проекции из закреплённого дерева T3. |
| `modelAndPermissions` | Свидетельство фактической модели и допусков именно этого испытания. Секреты остаются во внешнем хранилище. |
| `sourceCheckpoint` | Точные байты исходной поддержанной точки. Для продолжения исполнения отдельно сохраните замыкание Git. |
| `migrationScope` | Согласованный документ об области, исходной ветви, установке и зависимостях. |

Создайте приватный JSON с `format: "sobol.release-inputs/v1"`, `profile`, словарём `inputs` по одиннадцати полям subject из таблицы, массивом файлов открытых ключей сборщика `producerPublicKeys`, а также массивами файлов `receipts` и `evidence`. Пути разрешаются относительно этого JSON. В первом проходе оба последних массива могут быть пустыми. Входы должны указывать на фактические файлы выбранной установки, включая точные исполняемые файлы, модель и конфигурацию прав, checkpoint и область испытания.

```sh
python3 platform/greenfield/ops/release/assemble.py private-inputs.json /private/candidate-before-review
```

Передайте проверяющим хеш `subject` из вывода. Получив подписанные квитанции, добавьте их пути и исходные файлы доказательств в JSON и соберите новое досье в новом каталоге. При неизменных входах `subject` сохранится. Проверяющий сверяет новый якорь `manifest`, внешний trust и возвращённое `assess.py` решение. Команда сборки только упаковывает байты. Она не выдаёт полномочий подписантам.

Независимый проверяющий закрепляет собственное наблюдение командой ниже. Входы досье перепроверяются по хешам. Закрытый ключ принадлежит проверяющему. Исходы `fail` и `not_run` так же сохраняют привязку к доказательству.

```sh
python3 platform/greenfield/ops/release/attest.py /private/candidate-before-review /private/verdict.json \
  --subject "$EXPECTED_SUBJECT" --expect-profile organization-fixture \
  --trust /private/authorities.json --trust-sha256 "$TRUST_DIGEST" \
  --signer "$REVIEWER_KEY_ID" --private-key /private/reviewer.key \
  --criterion ORG-08 --outcome pass --evidence /private/observed-fork-retry.json
```

### Предварительно разрешённое обновление Node

Профиль `engineering-node-patch` охватывает закрытую Linux x64 установку Соболя и единственный переход с Node 26.13.0 на 26.13.1. Селектор проверяет два точных SHA-256 исполняемых файлов, закреплённые манифесты и полные проверенные поколения. Файлы T3, OpenCode, модули, права исполнения, каталоги и символические ссылки должны совпадать. Предварительная квалификация требует `L1-INSTALL`, `UPD-02`, `UPD-05`, `UPD-09` и `UPD-14` по тому же объекту релиза. Профиль контролируемой миграции сохраняет все 75 критериев.

Оператор читает идентификатор установки и её текущую эпоху. Для существующей инженерной установки без идентификатора эта же команда сохраняет UUID под штатной блокировкой. Изменение абсолютного пути или создание новой установки с другим UUID требует новой политики.

```sh
python3 -B platform/greenfield/ops/recovery/runtime_switch.py identity "$INSTALL"
```

Оператор выдаёт JSON с точными полями ниже. SHA-256 этого файла поступает доверенным каналом оператора отдельно от пакета. `dossierManifest` указывает на подписанный R1-манифест, `reviewerTrust` на список доверенных ключей и критериев. Собранный R1 subject должен содержать в `runtimeClosure` точный хеш целевого `runtime.json`.

```json
{
  "format": "sobol.engineering-node-policy/v1",
  "profile": "engineering-node-patch",
  "installationId": "<UUID из identity>",
  "installationPath": "<абсолютный путь из identity>",
  "fromEpoch": 1,
  "fromAnchor": "<SHA-256 текущего runtime.json>",
  "toAnchor": "<SHA-256 целевого runtime.json>",
  "dossierManifest": "<SHA-256 manifest.json>",
  "reviewerTrust": "<SHA-256 файла доверия>"
}
```

```sh
python3 -B platform/greenfield/ops/release/select_routine.py \
  "$INSTALL" "$NEW_GENERATION" "$DOSSIER" "$OPERATOR_POLICY" "$REVIEWER_TRUST" \
  --policy-sha256 "$OPERATOR_POLICY_SHA256"
```

Селектор под общей блокировкой проверяет текущие эпоху и хеш, подписи независимых от автора ключей и байты обеих версий. Он записывает в новую эпоху хеш политики, пять квитанций и точку отката, затем атомарно публикует указатель. Активный процесс T3 удерживает ту же блокировку. После утраты ответа повтор той же команды возвращает прежнюю квитанцию. Старт службы и откат остаются отдельными действиями оператора.

В `qualify_routine.py` используются одноразовые тестовые ключи, отдельный файл политики и состав уже проверенной поставки. Испытание загружает обе версии T3 одной базы, проверяет исполняемый процесс через Linux, сохранение новых решений и откат. Доверие к ключам этого испытания ограничено временной инженерной установкой.

## Installed Handoff 2 application on Linux x86-64

Use profile `handoff2-linux-x64` for the Office/native MCP distribution. Freeze `runtimeDelivery` from the runtime artifact's `delivery.json` and `workerDelivery` from the delivered OCI artifact's `oci-delivery.json` with the other subject files. The assembler pins their hashes. The assessor matches the runtime generation to its closure and validates the advertised archive, extractor and worker coordinates.

The registry contains the 80 Handoff test cases, 36 Office cases and 30 MCP cases. Each independent positive receipt signs a content-addressed `sobol.h2-execution.v1` index for its own criterion and exact release subject. It records `runtimeSha256`, `workerSha256`, counts of executed tests, assertions, failures and skips, and the hashes of observed output objects. Installed product criteria require `installed: true`. Each of the three E2E stories reports nonzero assertion counts separately for `api`, `mcp` and `office`. Full logs, traces, screenshots and seed schedules can remain separate objects in the dossier. The review key and trusted mandates stay with the independent receiver.

```sh
python3 platform/greenfield/ops/release/assess.py "$DOSSIER" \
  --expect-profile handoff2-linux-x64 --manifest-sha256 "$MANIFEST_SHA256" \
  --trust "$REVIEWER_TRUST" --trust-sha256 "$TRUST_SHA256"
```

A partial dossier prints every missing or blocked criterion and exits with a hold. Historical release subjects continue to use their original registry digest.

On an integration export the Linux candidate publishes `h2-release-subject` and
`h2-release-assessment`. Each contains a tar with the real content-addressed
dossier, its public producer key, and a portable `inputs.json`. The build-runner
key used for the sibling fixture is classified as producer-held. The subject
binds the extracted native binaries, source lock and product tree, sealed
organizational export, and the delivered OCI. An independent job checks the
fresh host's actual Office, native MCP and OCI observations before signing
LIFE-01 with an ephemeral engineering key scoped to that one criterion.
The assessment records remaining criteria individually. The release job
retains its evidence and fails on HOLD. To extend review on the **same** subject,
add independently signed receipts and observations to the exported descriptor,
assemble to a fresh destination, and run the assessor with independently trusted
reviewer mandates. The subject digest must still match the published anchor.

To recheck a completed review in Actions, dispatch **Release dossier integrity**
at the review ref with the producing run and artifact IDs, the SHA-256 of
`h2-release-assessed.tar`, the frozen subject and reviewed manifest anchors,
and the independently authorized trust digest. The tar contains
`dossier/{manifest.json,subject.json,objects/,receipts/}` and the public
mandates in `engineering-trust.json`. This path accepts every criterion in
the pinned H2 registry. The independent trust anchor must come from the
review authority. A submitted tar cannot authorize its own keys.

### Квитанции E2E-01/02/03 установленной поставки

Для положительного результата reviewer передаёт в `sobol.h2-execution.v1` поле `scenario` с SHA-256 исходного frozen JSON и `variants` с SHA-256 трёх отдельных записей для api, mcp и office. Исходник сценария, записи прогона и все указанные ими исходные наблюдения включаются в `objects/` досье.

Запись `sobol.h2-scenario-run.v1` содержит subject, scenario, seed, variant, installation (digest свидетельства отдельной чистой установки) и ordered steps. На каждом шаге сохраняются id, фактическая operation, surface, SHA-256 результата и checks. Для вызова mcp_native обязателен digest фактической привязки нативной сессии. Каждый check содержит SHA-256 канонического исходного assertion, фактический результат passed и digest подтверждающих байтов. Независимый reviewer проверяет содержание исходных наблюдений до подписания. Assessor также проверяет полный порядок, соответствие исходному определению и доступность всех указанных байтов.

В кандидатах с частичным прохождением `installed-steps/step-inventory.json` указывает исходный receiver report и JSON Pointer на каждый явно размеченный результат. Пустой список у шага означает отсутствие такой записи. Инвентаризация сохраняет исходный отчёт целиком и сама не выпускает квитанцию PASS.
