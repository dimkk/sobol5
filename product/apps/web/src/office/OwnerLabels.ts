import type { SobolOperation } from "@t3tools/contracts/sobol-office";

export const operationLabels: Record<SobolOperation, string> = {
  "capabilities.get": "Доступные действия и модели",
  "organization.get": "Организационное дерево",
  "entity.get": "Карточка участника или поручения",
  "workOrders.list": "Поручения",
  "plan.get": "План работы",
  "dependencies.list": "Зависимости",
  "resources.get": "Расходы и лимиты",
  "attention.list": "Что требует внимания",
  "events.read": "Журнал событий",
  "checkpoints.list": "Контрольные точки",
  "branches.list": "Ветви",
  compare: "Сравнение ветвей",
  "acceptance.get": "Решение о приёмке",
  "artifact.get": "Сведения о результате",
  "operation.get": "Квитанция",
  "organization.create": "Создать организацию на паузе",
  "workOrder.create": "Создать поручение",
  "workOrder.update": "Обновить поручение",
  "workOrder.assign": "Назначить исполнителя",
  "workOrder.delegate": "Делегировать часть работы",
  "plan.set": "Сохранить план",
  "structure.change": "Изменить состав дома",
  "dependency.change": "Изменить зависимость",
  "scope.pause": "Приостановить работу",
  "scope.resume": "Возобновить работу",
  "checkpoint.create": "Сохранить контрольную точку",
  "branch.fork": "Создать ветвь на паузе",
  "branch.configure": "Настроить новую ветвь",
  "budget.allocate": "Выделить часть бюджета",
  "budget.adjust": "Изменить лимит",
  "state.export": "Подготовить копию для переноса",
  "state.restore": "Восстановить на паузе",
  "result.transfer": "Перенести принятый результат",
  "acceptance.request": "Запросить приёмку",
  "acceptance.record": "Записать решение о приёмке",
  "decision.record": "Ответить на запрос",
};

export const trialNotice =
  "Первый локальный бюджет разрешает только пробный запуск через loopback. Без действующего допуска возможна проба в режиме сигналов. Такая проба не подтверждает квалификацию или приёмку результата. Для независимой приёмки нужен план с проверкой каждого шага. Его можно открыть в разделе «Поручения».";

export const consequences: Partial<Record<SobolOperation, string>> = {
  "scope.pause":
    "Новые действия будут запрещены. Уже начатые могут завершиться, их расходы сохранятся.",
  "scope.resume":
    "Возобновление может сразу запустить модель и расходовать бюджет, даже если план ещё не сохранён. Неподтверждённые внешние действия требуют сверки. " +
    trialNotice,
  "state.restore":
    "Восстановленная копия останется на паузе. Переключение источника требует отдельного решения.",
  "branch.fork": "Ветвь начнёт с паузы. Бюджет и разрешения исходной ветви не копируются.",
  "budget.allocate": "Выделенная сумма перестанет быть доступна источнику.",
  "result.transfer":
    "В целевую ветвь перейдёт только выбранный результат со сведениями о проверке.",
  "organization.create":
    "Советник получит собственный экземпляр. Для начала работы потребуются отдельные разрешения и бюджет.",
};

export const stateLabels: Record<string, string> = {
  NOT_RUN: "Экзамен не проводился",
  INVALID: "Допуск недействителен",
  PASS: "Экзамен пройден",
  FAIL: "Экзамен не пройден",
  EXPIRED: "Срок допуска истёк",
  historical: "Историческая ветвь",
  idle: "Свободен",
  active: "Активен",
  preparing: "Подготовка",
  ready: "Готов к запуску",
  reconciling: "Сверка результата",
  running: "В работе",
  blocked: "Заблокировано",
  pause_requested: "Завершает текущие действия",
  paused: "На паузе",
  failed: "Ошибка",
  completed: "Завершено",
  unknown: "Нет данных",
  unavailable: "Недоступно",
  accepted: "Запрос принят",
  succeeded: "Выполнено",
  rejected: "Отклонено",
  none: "Нет проверки",
  requested: "Ожидает проверки",
  independently_accepted: "Принято независимо",
  owner_accepted: "Принято владельцем",
  stale: "Нужна новая проверка",
  advisor: "Советник",
  developer: "Разработчик",
  guardian: "Хранитель",
  worker: "Исполнитель",
  organization: "Дом",
  order: "Поручение",
  matryoshka: "Матрёшка",
  plan: "План",
  criteria: "Критерии",
  budget: "Бюджет",
  session: "Сессия",
  artifact: "Результат",
  decision: "Решение",
  acceptance: "Приёмка",
  obligation: "Обязательство",
  message: "Сообщение",
  knowledge: "Знание",
  skill: "Навык",
  instruction: "Инструкция",
  workspace: "Рабочее место",
  effect: "Внешнее действие",
  lease: "Аренда",
  authority: "Полномочие",
};

export const label = (code: string) =>
  Object.hasOwn(stateLabels, code) ? stateLabels[code] : code;

export function receiptError(
  operation: SobolOperation | null,
  error: { code: string; detail: string } | null,
) {
  if (
    operation === "scope.resume" &&
    error?.code === "FORBIDDEN" &&
    error.detail === "A current allocation from the parent work order is required."
  ) {
    return "У поручения нет действующих полномочий. Назначьте его из родительского поручения и выделите ему часть разрешённых попыток. Затем повторите запуск.";
  }
  if (operation === "branch.configure" && error?.code === "EXTERNAL_EFFECT_UNRESOLVED") {
    return "Смена профиля или процедуры заблокирована. Откройте «Цели и ресурсы» и проверьте незавершённые запуски и списания по ветви. После сверки обновите данные.";
  }
  return error?.detail;
}

export function officeReadError(detail: string) {
  return /interrupted|not connected|disconnected|connection (?:lost|closed)|network error|websocket|timed? ?out|transport/i.test(
    detail,
  )
    ? "Нет связи с организацией. Дождитесь восстановления связи и обновите данные."
    : detail;
}
