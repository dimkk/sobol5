import { useState } from "react";
import { expect, it, vi } from "vite-plus/test";
import { render } from "../../test/render";
import { historySpeeds, useHistoryPlayback } from "./useHistoryPlayback";

it("waits for both historical navigation and rendering before advancing at 10×", async () => {
  const navigate = vi.fn();
  function Harness() {
    const [cut, setCut] = useState(78);
    const [rendered, setRendered] = useState(78);
    const playback = useHistoryPlayback(cut, rendered, false, navigate);
    return <>
      <button onClick={() => { playback.setSpeed(10); playback.start([4, 9]); }}>Start</button>
      <button onClick={() => setCut(4)}>Navigate</button>
      <button onClick={() => setRendered(4)}>Render</button>
      <button onClick={() => { setCut(9); setRendered(9); }}>Finish</button>
      <output>{playback.playing ? "playing" : "stopped"}</output>
    </>;
  }
  expect(historySpeeds).toEqual([0.5, 1, 2, 4, 10]);
  await using view = await render(<Harness />);
  await view.getByRole("button", { name: "Start" }).click();
  await expect.element(view.getByRole("status")).toHaveTextContent("playing");
  await view.getByRole("button", { name: "Navigate" }).click();
  await new Promise((resolve) => setTimeout(resolve, 175));
  expect(navigate.mock.calls).toEqual([[4]]);
  await view.getByRole("button", { name: "Render" }).click();
  await expect.poll(() => navigate.mock.calls).toEqual([[4], [9]]);
  await view.getByRole("button", { name: "Finish" }).click();
  await expect.element(view.getByRole("status")).toHaveTextContent("stopped");
});
