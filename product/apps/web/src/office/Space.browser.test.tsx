import { expect, it, vi } from "vite-plus/test";
import { render } from "../../test/render";
import type { Entity } from "./model";
import Space from "./Space";
import { buildScene, renderer } from "./scene";

const idle: Entity = {
  id: "m-idle",
  originId: "origin-12",
  kind: "matryoshka",
  parentId: "room-1",
  role: "worker",
  title: "Архивист",
  executionState: "idle",
  stateEvidenceRef: null,
  modelId: null,
  runtimeId: null,
  nativeSessionId: null,
  activeWorkOrderId: null,
};
it("draws real workstation geometry and frees its GL resources", () => {
  const canvas = document.createElement("canvas");
  canvas.width = 128;
  canvas.height = 128;
  const gl = canvas.getContext("webgl2");
  expect(gl).toBeTruthy();
  const scene = renderer(gl!);
  try {
    scene.update(buildScene([idle], idle.id).instances);
    scene.draw(128, 128, 22, Math.PI / 4, 10);
    const pixels = new Uint8Array(128 * 128 * 4);
    gl!.readPixels(0, 0, 128, 128, gl!.RGBA, gl!.UNSIGNED_BYTE, pixels);
    let occupied = 0;
    for (let i = 0; i < pixels.length; i += 4)
      if (pixels[i]! > 80 && pixels[i + 1]! > 65) occupied++;
    expect(occupied).toBeGreaterThan(100);
    expect(gl!.getError()).toBe(gl!.NO_ERROR);
  } finally {
    scene.dispose();
  }
  expect(gl!.getError()).toBe(gl!.NO_ERROR);
});
it("selects the inactive identity from the spatial view and reports actual context loss", async () => {
  const select = vi.fn(),
    fallback = vi.fn();
  await using screen = await render(
    <Space entities={[idle]} selected={idle.id} select={select} fallback={fallback} />,
  );
  const pin = screen.getByRole("button", { name: "Архивист" });
  await expect.element(pin).toHaveAttribute("aria-pressed", "true");
  await pin.click();
  expect(select).toHaveBeenCalledWith("m-idle");
  expect(fallback).not.toHaveBeenCalled();
  const canvas = document.querySelector<HTMLCanvasElement>(
    "canvas[aria-label='Рабочие места матрёшек']",
  )!;
  const ext = canvas.getContext("webgl2")!.getExtension("WEBGL_lose_context");
  expect(ext).toBeTruthy();
  ext!.loseContext();
  await expect.poll(() => fallback.mock.calls.length).toBe(1);
});
