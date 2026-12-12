import { useRef, useState } from "react";
import type { EnvironmentId } from "@t3tools/contracts";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import type { Scope } from "./model";
import { registerOfficeProject } from "./native";

export function ProjectSetup({
  environmentId,
  scope,
  workspaceRoot,
  reload,
}: {
  environmentId: EnvironmentId;
  scope: Scope;
  workspaceRoot: string;
  reload: () => void;
}) {
  const [title, rename] = useState("Соболь 5");
  const [edit, show] = useState(false);
  const [review, confirm] = useState(false);
  const [busy, working] = useState(false);
  const [error, warn] = useState("");
  const sending = useRef(false);
  async function submit() {
    if (sending.current || !review || !title.trim()) return;
    sending.current = true;
    working(true);
    warn("");
    try {
      await registerOfficeProject(environmentId, scope, workspaceRoot, title.trim());
      reload();
    } catch (error) {
      warn(error instanceof Error ? error.message : "Не удалось подключить проект.");
    } finally {
      sending.current = false;
      working(false);
    }
  }
  return (
    <section className="grid gap-2">
      <p>
        Папка установки пока не подключена как проект T3. Исполнителям нужен этот проект для
        запуска.
      </p>
      {!edit ? (
        <div>
          <Button variant="outline" onClick={() => show(true)}>
            Подключить проект T3
          </Button>
        </div>
      ) : (
        <form
          className="grid max-w-xl gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (title.trim()) confirm(true);
          }}
        >
          <label>
            Название проекта
            <Input
              value={title}
              disabled={review}
              required
              maxLength={100}
              onChange={(event) => rename(event.target.value)}
            />
          </label>
          <p>
            Папка установки · <code>{workspaceRoot}</code>
          </p>
          {review && (
            <p>
              Проект «{title.trim()}» будет добавлен в T3 с этой папкой. Файлы останутся на месте.
              Работа не запустится автоматически.
            </p>
          )}
          <div className="so-toolbar">
            {review ? (
              <Button type="button" disabled={busy} onClick={() => void submit()}>
                {busy ? "Подключаем…" : "Подтвердить"}
              </Button>
            ) : (
              <Button type="submit" disabled={!title.trim()}>
                Проверить подключение
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                warn("");
                if (review) confirm(false);
                else show(false);
              }}
            >
              {review ? "Назад" : "Отмена"}
            </Button>
          </div>
          {error && <p role="alert">{error}</p>}
        </form>
      )}
    </section>
  );
}
