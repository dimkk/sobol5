import { describe, expect, it } from "vite-plus/test";
import { readWorkMessage } from "./WorkMessage";

const thread = "fe29205f-d279-4a14-b526-5342b7e9f116";
const cwd = "/tmp/work-orders/" + thread;
const body = {
  plan: null,
  workspaceTree: null,
  workOrderId: "s5." + "x".repeat(22) + ".order",
  title: "Сверка",
  description: "Сопоставить строки",
  criteria: {
    id: "s5." + "x".repeat(22) + ".criteria",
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
};
const text = JSON.stringify(body);
describe("native work message presentation", () => {
  it("shows a real work envelope only in its matching workspace", () => {
    expect(readWorkMessage({ text, cwd, thread })).toMatchObject({
      title: body.title,
      checks: [{ how: "Пересчитать" }],
    });
    expect(readWorkMessage({ text, cwd: "/tmp/other/" + thread, thread })).toBeNull();
    expect(readWorkMessage({ text, cwd, thread: "1".repeat(36) })).toBeNull();
  });
  it("keeps ordinary, incomplete, duplicate, or inconsistent text unchanged", () => {
    for (const s of [
      "Hello",
      "{}",
      "{",
      text + " trailing",
      text.replace('Сверка",', 'Сверка","title":"X",'),
      JSON.stringify({ ...body, resultDelivery: "other" }),
      JSON.stringify({ ...body, criteria: null }),
      JSON.stringify({ ...body, deadlineMs: -2 }),
      JSON.stringify({ ...body, workOrderId: "s5." + "y".repeat(22) + ".order" }),
    ]) {
      expect(readWorkMessage({ text: s, cwd, thread })).toBeNull();
    }
  });
});
