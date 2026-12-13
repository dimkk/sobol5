import { expect, it, vi } from "vite-plus/test";
import { userEvent } from "vite-plus/test/browser";
import { render } from "../../test/render";
import { TimelineRowCtx } from "../components/chat/timelineRowContext";
import { CollapsibleUserMessageBody } from "../components/chat/TimelineUserMessageRow";
import "../index.css";

vi.mock("../components/ChatMarkdown", () => ({
  default: ({ text }: { text: string }) => <div style={{ height: 650 }}>{text}</div>,
}));

it("shows a work envelope through exactly one fold while preserving ordinary T3 folding", async () => {
  vi.stubEnv("VITE_SOBOL_OFFICE", "1");
  try {
    const threadId = "fe29205f-d279-4a14-b526-5342b7e9f116";
    const prefix = "s5." + "x".repeat(22) + ".";
    const text = JSON.stringify({
      plan: null,
      workspaceTree: null,
      workOrderId: prefix + "order",
      title: "Сверка",
      description: "Сопоставить строки. ".repeat(14),
      criteria: {
        id: prefix + "criteria",
        draft: {
          items: [
            {
              description: "Сумма верна",
              required: true,
              verification: { instruction: "Пересчитать" },
            },
          ],
        },
      },
      resultDelivery:
        "Write deliverable files beneath results/ in this private workspace. Each regular file there can be independently reviewed.",
    });
    const content = (cwd: string) => (
      <TimelineRowCtx value={{ threadRef: { threadId } } as never}>
        <div style={{ width: 360 }}>
          <CollapsibleUserMessageBody
            text={text}
            markdownCwd={cwd}
            skills={[]}
            renderContextReference={() => null}
          />
        </div>
      </TimelineRowCtx>
    );
    await using view = await render(content("/tmp/work-orders/" + threadId));
    const summary = view.getByText("Полный текст задания", { exact: true });
    await expect.element(summary).toBeVisible();
    (summary.element() as HTMLElement).focus();
    await userEvent.keyboard("{Enter}");
    const body = view.container.querySelector<HTMLElement>("[data-user-message-body]")!;
    const pre = body.querySelector("pre")!;
    await expect.poll(() => pre.getBoundingClientRect().height).toBeGreaterThan(0);
    expect(pre.textContent).toBe(text);
    expect(body.getBoundingClientRect().bottom).toBeGreaterThanOrEqual(
      pre.getBoundingClientRect().bottom - 1,
    );
    expect(body.dataset.userMessageCollapsed).toBe("false");
    await view.rerender(content("/tmp/other/" + threadId));
    await expect.poll(() => body.dataset.userMessageCollapsed).toBe("true");
    await expect.element(summary).not.toBeInTheDocument();
  } finally {
    vi.unstubAllEnvs();
  }
});
