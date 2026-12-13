// Display only. The raw T3 message remains the payload of copy, retry and history.
type Input = { text: string; cwd: string | undefined; thread: string | undefined };
const record = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === "object" && !Array.isArray(v);
const id = /^s5\.([A-Za-z0-9_-]{22})\.[A-Za-z0-9_-]+$/;
const delivery =
  "Write deliverable files beneath results/ in this private workspace. Each regular file there can be independently reviewed.";

export function readWorkMessage({ text, cwd, thread }: Input) {
  if (
    !thread ||
    !/^[a-f0-9-]{36}$/.test(thread) ||
    !cwd
      ?.replaceAll("\\", "/")
      .replace(/\/$/, "")
      .endsWith("/work-orders/" + thread) ||
    !text.startsWith("{") ||
    text.length > 262144
  )
    return null;
  try {
    const body: unknown = JSON.parse(text);
    if (
      !record(body) ||
      JSON.stringify(body) !== text ||
      body.resultDelivery !== delivery ||
      typeof body.workOrderId !== "string" ||
      !id.test(body.workOrderId) ||
      typeof body.title !== "string" ||
      !body.title.trim() ||
      typeof body.description !== "string" ||
      !Object.hasOwn(body, "workspaceTree") ||
      !Object.hasOwn(body, "plan") ||
      !record(body.criteria) ||
      typeof body.criteria.id !== "string" ||
      id.exec(body.criteria.id)?.[1] !== id.exec(body.workOrderId)?.[1] ||
      !record(body.criteria.draft) ||
      !Array.isArray(body.criteria.draft.items) ||
      body.criteria.draft.items.length === 0
    )
      return null;
    const checks: { description: string; how: string; required: boolean }[] = [];
    for (const entry of body.criteria.draft.items) {
      if (
        !record(entry) ||
        typeof entry.description !== "string" ||
        !record(entry.verification) ||
        typeof entry.required !== "boolean"
      )
        return null;
      checks.push({
        description: entry.description,
        required: entry.required,
        how:
          typeof entry.verification.instruction === "string" ? entry.verification.instruction : "",
      });
    }
    const due = body.deadlineMs;
    if (
      due !== undefined &&
      (typeof due !== "number" || !Number.isSafeInteger(due) || due <= 0 || due > 8640000000000000)
    )
      return null;
    return {
      title: body.title,
      description: body.description,
      checks,
      deadlineMs: due,
      task: body.repair ? "Исправление" : body.review ? "Проверка результата" : "Поручение",
      plan: !!body.plan,
      correction: !!body.correction,
      procedure: !!body.procedure,
    };
  } catch {
    return null;
  }
}

export function workMessage(props: Input) {
  const job = readWorkMessage(props);
  if (!job) return null;
  return (
    <section className="space-y-2 whitespace-pre-wrap wrap-anywhere" aria-label="Задание в сессии">
      <div className="text-xs text-muted-foreground">{job.task} · Соболь 5</div>
      <p className="font-medium">{job.title}</p>
      <p>{job.description}</p>
      {job.deadlineMs !== undefined && (
        <p>
          Срок цели ·{" "}
          {new Date(job.deadlineMs).toLocaleString("ru-RU", { timeZoneName: "shortOffset" })}
        </p>
      )}
      <div className="text-xs font-medium text-muted-foreground">Критерии приёмки</div>
      <ul className="list-disc space-y-1 ps-4">
        {job.checks.map((check, index) => (
          <li key={index}>
            {check.description}
            {!check.required && " (необязательно)"}
            {check.how && <div className="text-sm text-muted-foreground">{check.how}</div>}
          </li>
        ))}
      </ul>
      {(job.plan || job.procedure || job.correction) && (
        <p className="text-xs text-muted-foreground">
          В задании есть{" "}
          {[
            job.plan && "план",
            job.procedure && "процедура",
            job.correction && "указания по исправлению",
          ]
            .filter(Boolean)
            .join(", ")}
          .
        </p>
      )}
      <details className="text-sm">
        <summary className="cursor-pointer">Полный текст задания</summary>
        <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap text-xs wrap-anywhere">
          {props.text}
        </pre>
      </details>
    </section>
  );
}
