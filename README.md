# Соболь 5

Соболь выполняет рабочее поручение в T3 Code и OpenCode V2. T3 хранит поручение, границы полномочий и решения о приёмке. OpenCode ведёт сессию модели. Код продукта собирается в отдельном rootless-контейнере.

## Приложение из продуктового monorepo

Исходники T3, браузерного Office, общего сервиса управления и штатных provider-адаптеров находятся в [product/](product/). На Linux x86-64 рабочая точка входа владельца — `/office` запущенного T3. После штатного сопряжения откройте организацию, выберите 2D или Claw3D и зафиксируйте точку истории перед созданием отдельной ветви. Для управляющего клиента используется нативный `/mcp` того же сервера. Права на выбранную организацию выдаёт владелец.

[Установка и адрес Office](platform/greenfield/ops/recovery/OFFLINE-KIT.md#office-в-поставке-t3) · [Каталог операций](platform/greenfield/qualification/handoff2/contracts/mcp-tool-catalog.v1.json) · [Программа поставки и статус приёмки](https://github.com/dimkk/sobol5/issues/11)

## Выпущенная инженерная версия и команды владельца

| Задача | С чего начать |
| --- | --- |
| Установить испытанный Linux-комплект без сборки | Скачайте runtime, OCI-образ, распаковщик и квитанцию со страницы конкретного инженерного релиза. Сверьте SHA-256 с квитанцией второго Linux-хоста. [Комплект f0730436 с командами владельца](https://github.com/dimkk/sobol5/releases/tag/engineering-offline-46420133150-f0730436a504) · [Инструкция](platform/greenfield/ops/recovery/OFFLINE-KIT.md) |
| Открыть прошлую ревизию и продолжить советника с подчинёнными в отдельной ветви | В собранном T3 Desktop откройте Settings → Maintenance → Local Sobol organization. Выберите ветвь, ревизию и поддерево, создайте checkpoint и fork. Для продолжения выдайте ветви новый допуск к модели и рабочему пространству. [Панель](platform/greenfield/qualification/owner-ui/README.md) · [Пример команд](platform/greenfield/ops/organization/README.md#команды-работающей-организации) |
| Забрать один принятый результат из соседней ветви | Сравните две закреплённые ревизии. Передайте ключ артефакта и решение о его приёмке вместе с ожидаемой ревизией получателя. [Организационный протокол](platform/greenfield/t3-domain/organization-time.md) |
| Подготовить действующую организацию к переносу | Закрытый снимок источника, сверка писателей и обязательств, репетиция и подписанное досье определяют допустимый объём. [Покрытие 75 критериев](docs/qualification/coverage.md) · [Репетиция](platform/greenfield/ops/migrate/rehearsal/README.md) |

## Реализация и доказательства

- [Программа реализации и состояния пакетов](docs/programme.md) · [WORKLOG](WORKLOG.md)
- [Архитектура, матрёшки и этапы реализации](docs/architecture.md)
- [Продуктовый workspace T3](product/) · [Зафиксированные версии, дерево и патчи OpenCode](platform/greenfield/candidate.lock.json)
- [Контракт поручения и привязки к сессии](platform/greenfield/t3-domain/README.md)
- [История поручения и replay](platform/greenfield/t3-domain/semantic-history.md)
- [Запись плана в T3](platform/greenfield/t3-domain/canonical-plan.md) и [инструмент OpenCode](platform/greenfield/production-plugin/record-plan.md)
- [Приёмка замороженных байтов](platform/greenfield/acceptance/README.md) · [Инвентаризация Git](platform/greenfield/ops/migrate/README.md)
- [История организации, поддеревьев и поручений](platform/greenfield/t3-domain/organization-time.md) · [Перенос снимка](platform/greenfield/ops/organization/README.md)
- [Панель истории в T3 Desktop](platform/greenfield/qualification/owner-ui/README.md) · [Команды владельца для рабочего T3](platform/greenfield/ops/organization/README.md#команды-работающей-организации) · [Видимая история диалога](platform/greenfield/t3-domain/visible-history.md)
- [Дом и знания матрёшки](platform/greenfield/ops/home/README.md) · [Делегирование и бюджеты](platform/greenfield/qualification/delegation/README.md)
- [Полный комплект для автономной инженерной установки](platform/greenfield/ops/recovery/OFFLINE-KIT.md) · [Офлайн-восстановление](platform/greenfield/ops/recovery/README.md) · [Проверка локальной модели](platform/greenfield/qualification/local-model/README.md)
- [Учёт физических запросов модели](platform/greenfield/model-attempt/README.md)
- [Изоляция рабочего процесса и проверка браузером](platform/greenfield/worker/README.md)
- [Предметный пилот](platform/greenfield/acceptance/audit-pilot/README.md) · [Решение о готовности выпуска](platform/greenfield/ops/release/README.md)
- [Подготовка эксперимента с Bolt и OpenCode](platform/greenfield/experiments/pr104/README.md)

## Собрать и проверить из исходников

На Linux x86-64 из чистого клона выполните одну команду. Нужны glibc, Python 3.10+, Git, Node с npm и rootless Podman с настроенными диапазонами UID/GID для текущего пользователя. T3 собирается из каталога `product/` этого коммита. Первичная сборка скачивает закреплённый OpenCode, зависимости и образ Chromium. На этапе проверки T3 отправляет запросы тестовому HTTP-ответчику на локальном компьютере.

```sh
bash platform/greenfield/ops/demo.sh
```

Скрипт проверяет хеши патчей и версий, собирает T3 и OpenCode, проводит разрешённое действие, проверяет отказ, а затем сверяет PNG из браузера с байтами в запросе к локальной модели. В конце он выводит путь к квитанциям `negative-a1.json`, `native-a1.json`, хешам бинарных файлов и перечню зависимостей CycloneDX. Для хранения результата можно передать путь к новому каталогу за пределами клона. При ошибке промежуточные квитанции и журналы этапов остаются в нём. [Результаты прогона на Linux](https://github.com/dimkk/sobol5/actions/workflows/candidate.yml).

Чтобы проверить только подготовку исходников, используйте команды ниже. Для офлайн-подготовки передайте `--mirrors` с локальным Git-репозиторием `opencode`.

```sh
python3 platform/greenfield/ops/candidate.py prepare ../sobol-candidate
python3 platform/greenfield/ops/candidate.py verify ../sobol-candidate
```

При изменении T3 редактируйте исходники в `product/`. Добавьте изменения в Git index, запустите `python3 platform/greenfield/ops/candidate.py pin-workspace` и включите обновлённый `platform/greenfield/candidate.lock.json` в тот же коммит. Сборка проверяет дерево и зависимости по этой фиксации. До переноса тот же workspace восстанавливали 37 патчей. [Архив очереди и исходный lock](https://github.com/dimkk/sobol5/tree/616707d211676b3e67cd9f00dc300af8023ae366/platform/greenfield).

## Статус

Подтверждённые испытания включают нативный производственный профиль с браузером, исправление продукта по подписанному отказу, независимое восстановление SQLite и перенос организационного снимка. Отдельно учитываются интеграционные кандидаты, результаты реальных моделей и готовность конкретной установки к переключению. Актуальные версии, ограничения и квитанции приведены в [журнале](WORKLOG.md).
