# Соболь 5

Соболь выполняет рабочее поручение в T3 Code и OpenCode V2. T3 хранит поручение, границы полномочий и решения о приёмке. OpenCode ведёт сессию модели. Код продукта собирается в отдельном rootless-контейнере.

- [Архитектура, матрёшки и этапы реализации](docs/architecture.md)
- [Зафиксированные исходники и очередь патчей](platform/greenfield/candidate.lock.json)
- [Контракт поручения и привязки к сессии](platform/greenfield/t3-domain/README.md)
- [Учёт физических запросов модели](platform/greenfield/model-attempt/README.md)
- [Изоляция рабочего процесса и проверка браузером](platform/greenfield/worker/README.md)
- [Подготовка эксперимента с Bolt и OpenCode](platform/greenfield/experiments/pr104/README.md)

## Воспроизвести первый инкремент

На Linux из корня репозитория можно подготовить изолированные исходники и независимо пересчитать результат применения патчей. Нужны Python 3.10+, Git и доступ к двум публичным upstream-репозиториям. Для локальных зеркал используется `--mirrors /путь/к/зеркалам` с подпапками `t3` и `opencode`.

```sh
python3 -m unittest discover -s platform/greenfield/tests -v
python3 platform/greenfield/ops/candidate.py prepare ../sobol-candidate
python3 platform/greenfield/ops/candidate.py verify ../sobol-candidate
```

Команда `verify` проверяет чистые подготовленные исходники до установки зависимостей. Она заново собирает Git-дерево из исходного коммита и хешированной очереди патчей. Сборка и рабочие данные размещаются отдельно от репозитория.

Полный прогон использует закреплённые Node, pnpm, Bun и OCI-образ с Chromium. Он создаёт тестовое поручение и локальный HTTP-ответчик. Команды установки, сборки, тестов и проверки сессии приведены в [Linux candidate](.github/workflows/candidate.yml). Результаты каждого запуска доступны в [GitHub Actions](https://github.com/dimkk/sobol5/actions).

## Статус

Репозиторий содержит инженерный кандидат WP-A1 и подготовку квалификационного эксперимента. Производственный релиз, перенос действующей организации и платное сравнение моделей требуют выполнения следующих этапов и отдельной приёмки.
