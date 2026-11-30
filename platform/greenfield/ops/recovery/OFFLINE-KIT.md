# Соболь 5 для автономной инженерной установки

Комплект рассчитан на Linux x86-64 с совместимой glibc, Python 3.10+ с SQLite и Git. Для исполняющего контейнера нужен локальный rootless Podman. Включены закреплённый Node, runtime-модули квалифицированной сборки T3, OpenCode V2, исходные patch/lock, CycloneDX, документация, лицензии и квитанция запуска. Точное число модулей и байтов конкретной сборки указано в `kit.json`. В нём также приведены glibc сборочной машины и динамические библиотеки обоих основных executable, предоставляемые системой. Лицензии приложений, Node и встроенного в бинарник OpenCode Bun, исходные notices и доступные декларации/тексты зависимостей собраны в `licenses`. Файл исполнителя `worker.oci.tar` поставляется отдельным артефактом. Эти материалы содержат инженерную конфигурацию.

Сохраните SHA-256 обоих архивов и якорь поколения по независимой квитанции сборки. В ZIP Actions находятся транспортный архив и справочный JSON; режимы и относительные ссылки сохраняет вложенный tar. Вместе с tar поставляется автономный распаковщик на Python (только стандартная библиотека). Сверьте его SHA-256 с независимой квитанцией, затем выполните:

```sh
printf '%s  extract_kit.py\n' "$TRUSTED_EXTRACTOR_SHA256" | sha256sum --check --strict
python3 -I extract_kit.py extract \
  sobol-engineering-linux-x64.tar.gz "$TRUSTED_TAR_SHA256" "$PRIVATE_KIT"
cd "$PRIVATE_KIT"
ops=platform/greenfield/ops/recovery
python3 -I "$ops/verify_toolkit.py" generation --expect "$TRUSTED_GENERATION"
python3 -B "$ops/runtime_generation.py" health generation --expect "$TRUSTED_GENERATION"
python3 -B "$ops/runtime_switch.py" init "$PRIVATE_INSTALL"
python3 -B "$ops/runtime_switch.py" select "$PRIVATE_INSTALL" generation --epoch 0 --expect "$TRUSTED_GENERATION"
python3 -B "$ops/runtime_switch.py" serve "$PRIVATE_INSTALL" --epoch 1 --expect "$TRUSTED_GENERATION"
```

В этих командах PRIVATE_KIT и PRIVATE_INSTALL — разные приватные абсолютные пути. Служба работает на loopback и удерживает блокировку поколения до остановки. В архиве также есть закреплённый предыдущий Node для автономного испытания обновления A→B→A с одним SQLite home.

```sh
python3 -B "$ops/node_patch.py" generation toolchain/node-linux-x64-26.13.0.tgz "$PRIVATE_OLDER" --expect "$TRUSTED_GENERATION"
python3 -B "$ops/runtime_upgrade_drill.py" "$PRIVATE_OLDER" "$OLDER_ANCHOR" generation "$TRUSTED_GENERATION"
```

Для отдельного образа примените квитанцию OCI из того же прогона и короткий новый приватный путь STORE. Podman ограничивает длину runroot на данном профиле Linux. Файл содержит закреплённые слои Node/Chromium, проверяются их сжатые и распакованные хеши. Операция восстановления не стартует контейнер.

```sh
python3 -B "$ops/worker_image.py" verify "$WORKER_ARCHIVE" --expect "$TRUSTED_OCI_SHA256"
python3 -B "$ops/worker_image.py" restore "$WORKER_ARCHIVE" "$STORE" --expect "$TRUSTED_OCI_SHA256"
```

Поставка учитывает квалифицированные неизменяемые программы и локальные инструменты. Состояние организации, история работы, пользовательские настройки, ключи доступа, npm/pnpm/Bun caches и рабочие Git-копии в поставку не входят. Для развёртывания пользовательского состояния требуется отдельная авторизованная миграция. Эксперимент не изменяет действующую организацию и не запускает коммерческий инференс.

После проверки второй машиной владелец может сохранить полученные публичные инженерные архивы как GitHub prerelease. Команда `engineering_prerelease.py --help` описывает четыре привязки к точному коммиту и файлам. В режиме проверки она пересчитывает каждый архив. Опция `--publish` публикует только сверенные файлы, инструкцию и квитанцию приёмки. Самостоятельная установка инженерного комплекта не меняет действующую организацию.

## Репетиция замены T3 и OpenCode

Прогон `application-upgrade.yml` принимает два ранее собранных комплекта. Для каждого нужен успешный независимый запуск `independent-offline-install` и SHA-256 его файла `offline-receiver.json`. Запишите выбранную пару в `platform/greenfield/ops/recovery/application-upgrade-inputs.json` с форматом `sobol.application-upgrade-inputs.v1` и двумя объектами `prior` и `candidate`. Каждый объект содержит числовой `run`, полный Git SHA `commit`, SHA-256 квитанции `receiver` и SHA-256 вложенного tar `runtime`. Запуск по `workflow_dispatch` сверяет SHA-256 именно этой заявки. Для запуска по событиям Git используется отдельная ветка `qualification/application-upgrade` с изменением файла заявки.

На Linux с изолированной сетью прогон запускает прежние приложения, затем новые и снова прежние. T3 получает один временный SQLite home и Git store на все три запуска. Квитанция фиксирует точные деревья исходников, хеш всех файлов дистрибутива T3, хеш исполняемого файла процесса OpenCode, хеши принятых решений и сохранённого артефакта новой версии. Испытание сверяет полные проекции с содержимым отправленных команд в каждой фазе. Для полного зачёта должны измениться исходники и собранные программы обеих платформ. При ошибке новый процесс останавливается, затем прогон пытается прочитать данные прежними приложениями и сохраняет результаты обеих фаз. Эта инженерная репетиция выдаёт квитанцию для выбранной пары поколений. Допуск штатного переключения эксплуатационной организации требует отдельного решения владельца.
