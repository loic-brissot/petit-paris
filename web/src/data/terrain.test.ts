import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { parseWorldManifest } from "./formats";
import { loadTerrain } from "./terrain";

const F = new URL("../../../fixtures/", import.meta.url);
const manifest = parseWorldManifest(
  JSON.parse(readFileSync(new URL("manifest.json", F), "utf8")),
);
const heights = (): ArrayBuffer => {
  const b = readFileSync(new URL("terrain/heights.bin", F));
  return b.buffer.slice(
    b.byteOffset,
    b.byteOffset + b.byteLength,
  ) as ArrayBuffer;
};

describe("loadTerrain", () => {
  it("fetches the manifest's file under the build root and decodes it", async () => {
    const fetchBin = vi.fn(async () => heights());
    const t = await loadTerrain(manifest, "assets/world/v1/", fetchBin);
    expect(fetchBin).toHaveBeenCalledWith(
      "assets/world/v1/terrain/heights.bin",
    );
    expect([t!.nx, t!.ny, t!.step]).toEqual([5, 4, 20]);
  });

  it("is flat (null) without a terrain entry, and fetches nothing", async () => {
    const fetchBin = vi.fn(async () => heights());
    expect(await loadTerrain({}, "x/", fetchBin)).toBeNull();
    expect(fetchBin).not.toHaveBeenCalled();
  });

  it("falls back to flat when the file is missing or does not match", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const gone = async (): Promise<ArrayBuffer> => {
      throw new Error("HTTP 404");
    };
    expect(await loadTerrain(manifest, "x/", gone)).toBeNull();
    const wrong = { ...manifest, terrain: { ...manifest.terrain!, nx: 9 } };
    expect(await loadTerrain(wrong, "x/", async () => heights())).toBeNull();
    expect(warn).toHaveBeenCalledTimes(2);
    warn.mockRestore();
  });
});
