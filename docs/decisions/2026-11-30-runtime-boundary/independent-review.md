# Независимая проверка документации

Проверен [commit2a285250](https://github.com/dimkk/sobol5/commit/2a2852507b294961428a6f8688df68da59674f9b) документационного PR34. Три отдельных проверяющих сверяли восстановление программы/CI/артефактов, T3 source boundaries и OpenCode/domain/security. Проверка read-only; это проверка **документа**, не runtime acceptance и не согласование архитектуры вместо владельца.

## Выявленные вопросы и внесённые уточнения

| Вопрос | Коррекция |
| --- | --- |
| PROPOSED ADR не может сама отменить прежнее решение | Приоритет принадлежит новому прямому поручению владельца; proposed способ исполнения ждёт согласования |
| PR27 negative control | Проверяется duplicate public key в trust PEM bundle, не дублированная подпись |
| OpenCode не должен стать обязательной специализацией domain | Provider inventory/lifecycle принадлежит T3; native loop/transcript — выбранному provider, OpenCode — текущая закреплённая dependency |
| MAX migration ID150 может скрыть будущий upstream121 | Добавлен explicit upgrade gate и audited active-ledger adoption с immutable provenance |
| officeNativeEffects не ставит outbox jobs | Источники заменены на officeRuntime/EventSink/EffectWorker; observations не названы pre-effect gate |
| Запрет всех pre-commit I/O был слишком широким | Read-only immutable preflight вне transaction допустим; external side effects после commit; authority/CAS/digests повторно проверяются |
| Minimal patches могут повредить обычный T3 | Явный regression gate для unmanaged thread, non-engineering OpenCode и другого поддерживаемого native provider |

Дополнительно уточнена доверенная граница transaction/admission modules: только pinned installed code, без произвольной загрузки от модели/MCP-клиента.

## Подтверждённая полнота

- 35 уникальных modified T3 paths; все строки совпадают с source tree audit.
- Все 17 OpenCode patches и границы guarded/stock profiles перечислены.
- Native SDK не выдуман; применение существующих interfaces должно быть доказано до patch.
- Исторические PASS отделены от текущей H2 приёмки; required skips остаются HOLD.
- Полная H2 функциональность, org fork, history, scope, budgets, independent acceptance и rollback ограничения сохранены.
- Bytes preservation не преувеличена: exact intermediate runtime/OCI permanent archive остаётся открытым пунктом.
- Новые runtime tests, новый build, merge23 или architecture implementation в рамках этого PR не выполнялись.

Механически проверены JSON, арифметика counts, регистры35/17, относительные ссылки и readback документов из GitHub. Реализация будущей архитектуры потребует отдельной независимой проверки на exact artifacts.

Дополнительная проверка первоисточника root подтвердила существующий assertV2MigrationsCanRun/skippedV2Migrations: current id/name collision вызывает BadState. Документы уточнены: речь о риске несовместимости/блокировки обновления и сохранении guard при adoption, не о воспроизведённом silent migration skip.
