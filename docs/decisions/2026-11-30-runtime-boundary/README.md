# Точка восстановления Соболя 5: архитектурная граница T3/OpenCode

**ARCHITECTURE HOLD. План подготовлен; согласования миграции ещё нет. PR #23 не сливать в main до явного решения владельца.**

Дата среза: 30 ноября 2026, 17:53 МСК. Основной audit SHA279c841; последнее проверенное состояние integration — bbafb822. Документационный PR не меняет runtime, locks, CI или данные организации.

**Позднее дополнение, 18:08 МСК:** [новые PR32/33 и актуальные проверки](latest-work.md). Исправление staged fixture и host error type уже подготовлено в PR33; не дублировать. Main/integration и архитектурный hold не изменились.

## Начать отсюда

1. Прочитать [архитектурное решение и план миграции](ADR.md).
2. Проверить [программу, приёмку и открытые работы](programme-and-evidence.md).
3. Использовать [реестр 35 изменений T3 и 17 патчей OpenCode](runtime-change-register.md) и [machine-readable source audit](source-audit.json).
4. Сверить live GitHub с [recovery.json](recovery.json); нельзя считать HEAD неизменным после этой даты.
5. Проверить [preservation.json](preservation.json): для intermediate runtime/OCI468eb постоянная копия ещё не подтверждена; срок Actions — 7 декабря.

Документ прошёл [независимую проверку точности и ограничений](independent-review.md); замечания внесены. Это не runtime acceptance и не согласование владельца.

## Что является действующим поручением

[Дополнение владельца в issue #11](https://github.com/dimkk/sobol5/issues/11#issuecomment-7281680020) заменяет только предписание поглотить исходники T3/AE1. Все Handoff2 функциональные требования и гарантии сохраняются. [PR #23](https://github.com/dimkk/sobol5/pull/23) остаётся draft/open; [hold](https://github.com/dimkk/sobol5/pull/23#issuecomment-7281681903) записан в его conversation.

Порядок: **план → согласование → реализация → независимая проверка → сверка с планом**. Предложен вариант2: versioned upstream T3 + audited minimal patches + собственные packages. Stock T3 — предпочтительная цель; thin downstream — отдельное резервное решение.

Наличие этого документа не означает одобрения. Перед архитектурной реализацией нужно явное решение владельца с указанием принятого ADR revision и scope. Диагностика, независимая приёмка и обычные функциональные исправления без закрепления спорной архитектуры уже разрешены.

## Сохранённая точка исходников

- [Recovery branch](https://github.com/dimkk/sobol5/tree/recovery/h2-architecture-hold-20261130) → bbafb822fcbd2756d78c68d291cc17a37b8d921e.
- main → afe6b59d5e48b510d474b3236394500fd3eaf281.
- PR22 уже merged в integration как4d1f743; не начинать повторную линию приёмки по его прежнему статусу.
- PR27 имеет оставшийся witness-key fix. Основные fixes PR30 уже перенесены; читать фактический diff, не накладывать весь старый PR/lock.
- Все references, dependencies, evidence limits и next tasks — в recovery.json.

Текущий выпуск **HOLD**. Последний Linux candidate имеет native FAIL и required installed SKIPs. Исторические PASS сохраняют exact SHA/artifact scope и не переносятся на новый состав runtime.

## Защита от повторной потери контекста

После существенного инкремента обновлять WORKLOG и recovery record: исходный/новый SHA, цель, actual diff, run/job/artifact/digest, выявленный дефект, ограничения и следующий шаг. Решение владельца фиксировать ссылкой на конкретный ADR revision. Thread — интерфейс; состояние программы хранится в GitHub.

При новом треде не переисследовать Соболь с нуля и не перезапускать чужую текущую реализацию. Сначала сверить live refs, новые comments/CI и patch-equivalence открытых линий. Старые артефакты и незавершённую работу не удалять и не переписывать.

## Ограничение сохранности

В этой работе сохранены source recovery ref и документация/evidence inventory. Не заявляется, что manifest сам сохранил бинарные bytes. Среда выполнения отключилась до постоянного архивирования current intermediate runtime/OCI. Не выдавать их за accepted release и не ослаблять существующий verified-prerelease gate ради публикации failed candidate.
