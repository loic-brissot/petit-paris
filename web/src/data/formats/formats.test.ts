// Golden-fixture tests. pipeline/tests/test_formats.py asserts the same values from fixtures/.
import { readFileSync } from "node:fs";
import { Box3 } from "three";
import { describe, expect, it } from "vitest";
import {
  FormatError,
  NONE_U16,
  NONE_U32,
  NONE_U8,
  dayTypeOf,
  moverRoutesPath,
  parseCurrent,
  parseDemand,
  parseManifest,
  parseRoutes,
  parseStations,
  parseTileGlb,
  parseVelibHistory,
  parseVelibLatest,
  parseVelibStations,
  parseWeather,
  pedsPath,
  readMoverRoutes,
  readPeds,
  readShapes,
  readTrips,
  readVelibPlacement,
  tripsPath,
  velibHistoryPath,
} from ".";

const FIXTURES = new URL("../../../../fixtures/", import.meta.url);

/** Fixture bytes as an ArrayBuffer of their own (offset 0, like a fetch() result). */
function bin(path: string): ArrayBuffer {
  const b = readFileSync(new URL(path, FIXTURES));
  return b.buffer.slice(
    b.byteOffset,
    b.byteOffset + b.byteLength,
  ) as ArrayBuffer;
}
const text = (path: string): string =>
  readFileSync(new URL(path, FIXTURES), "utf-8");
const expected = JSON.parse(text("expected.json")) as Record<
  string,
  Record<string, unknown>
>;

/** Compare every expected field (typed arrays as plain arrays, f32 values exactly). */
function assertFields(got: object, want: Record<string, unknown>): void {
  for (const [key, value] of Object.entries(want)) {
    if (key === "byteLength") continue;
    const v = (got as Record<string, unknown>)[key];
    const plain = ArrayBuffer.isView(v)
      ? Array.from(v as unknown as ArrayLike<number>)
      : v;
    expect(plain, key).toEqual(value);
  }
}

describe("binary fixtures", () => {
  it.each(Object.keys(expected).filter((p) => /\.(bin|glb)$/.test(p)))(
    "%s has the expected length",
    (path) => {
      expect(bin(path).byteLength).toBe(expected[path]!.byteLength);
    },
  );

  it("reads shapes.bin", () => {
    const s = readShapes(bin("transit/shapes.bin"));
    assertFields(s, expected["transit/shapes.bin"]!);
    expect(s.dist[s.vertexOffset[1]!]).toBe(0);
  });

  it.each(["transit/2026-12-08/08.bin", "transit/2026-12-08/25.bin"])(
    "reads %s",
    (path) => {
      const t = readTrips(bin(path));
      assertFields(t, expected[path]!);
    },
  );

  it("decodes sentinels and past-midnight times", () => {
    const t08 = readTrips(bin("transit/2026-12-08/08.bin"));
    expect(Array.from(t08.tripKey)).toEqual([3, 7]);
    expect(t08.station[0]).toBe(NONE_U16);
    expect(t08.headsigns[t08.headsign[1]!]).toBe("Saint-Rémy-lès-Chevreuse");
    const t25 = readTrips(bin("transit/2026-12-08/25.bin"));
    expect(t25.direction[0]).toBe(NONE_U8);
    expect(t25.arr[1]).toBeGreaterThan(86_400);
  });

  it.each(["car", "bike", "walk"])("reads movers/%s", (mode) => {
    const path = `movers/${mode}/1301_13722.bin`;
    const m = readMoverRoutes(bin(path));
    assertFields(m, expected[path]!);
    if (mode === "car") expect(m.origin[0]).toBe(NONE_U32);
  });

  it("reads peds", () => {
    const p = readPeds(bin("peds/1301_13722.bin"));
    assertFields(p, expected["peds/1301_13722.bin"]!);
    expect(p.rate[1 * 72 + 2 * 24 + 10]).toBe(2 * 3 * 10 * 0.5);
  });

  it("reads the Vélib' placement", () => {
    const p = readVelibPlacement(bin("velib/placement.bin"));
    assertFields(p, expected["velib/placement.bin"]!);
    const ids = (
      parseVelibStations(text("live/velib/stations.json"))
        .stations as string[][]
    ).map((s) => s[0]!);
    expect(p.ids).toEqual(ids.slice(0, 2).sort());
  });

  it("is zero-copy on aligned input and copes with unaligned views", () => {
    const buf = bin("transit/shapes.bin");
    const s = readShapes(buf);
    expect(s.xyz.buffer).toBe(buf);
    const shifted = new Uint8Array(buf.byteLength + 1);
    shifted.set(new Uint8Array(buf), 1);
    const s2 = readShapes(shifted.subarray(1));
    expect(Array.from(s2.xyz)).toEqual(Array.from(s.xyz));
  });

  it.each([
    ["magic", (b: Uint8Array) => b.set([88, 88, 88, 88], 0)],
    ["version", (b: Uint8Array) => b.set([2, 0], 4)],
    ["flags", (b: Uint8Array) => b.set([1, 0], 6)],
  ])("rejects bad %s", (message, mutate) => {
    const b = new Uint8Array(bin("transit/2026-12-08/08.bin"));
    mutate(b);
    expect(() => readTrips(b)).toThrow(new RegExp(message));
  });

  it("rejects wrong lengths", () => {
    const b = new Uint8Array(bin("transit/2026-12-08/08.bin"));
    expect(() => readTrips(b.subarray(0, b.length - 4))).toThrow(FormatError);
    const longer = new Uint8Array(b.length + 4);
    longer.set(b);
    expect(() => readTrips(longer)).toThrow(/length/);
  });
});

describe("JSON fixtures", () => {
  it("parses the manifest and resolves paths", () => {
    const m = parseManifest(text("manifest.json"));
    expect(tripsPath(m, "2026-12-08", 8)).toBe("transit/2026-12-08/08.bin");
    expect(moverRoutesPath(m, "walk", "1301_13722")).toBe(
      "movers/walk/1301_13722.bin",
    );
    expect(pedsPath(m, "1301_13722")).toBe("peds/1301_13722.bin");
    expect(m.tiles["1301_13722"]!.bytes).toBe(
      (expected["tiles/1301_13722/lod0.glb"]!.byteLength as number) +
        (expected["tiles/1301_13722/ground.glb"]!.byteLength as number),
    );
    expect(m.waterZ).toBe(-4);
    expect(() =>
      parseManifest({ ...JSON.parse(text("manifest.json")), waterZ: 2 }),
    ).toThrow();
    expect(dayTypeOf(m, "2026-12-08")).toBe("weekday");
    expect(dayTypeOf(m, "2026-12-12")).toBe("saturday");
    expect(dayTypeOf(m, "2026-12-13")).toBe("sunday_holiday");
    expect(parseCurrent(text("current.json")).manifest).toBe(
      "v2026-12-08T05-00Z-1a2b3c4/manifest.json",
    );
  });

  it("parses transit JSON", () => {
    expect(parseRoutes(text("transit/routes.json")).map((r) => r.mode)).toEqual(
      ["metro", "rer"],
    );
    expect(parseStations(text("transit/stations.json"))[0]!.name).toBe(
      "Châtelet",
    );
  });

  it("parses demand", () => {
    const d = parseDemand(text("movers/demand.json"));
    expect(d.rates.car.weekday[0]![8]).toBe(20);
    expect(d.hourPeriod[8]).toBe(1);
  });

  it("parses live files", () => {
    expect(
      parseVelibStations(text("live/velib/stations.json")).stations[2]![5],
    ).toBe(0);
    expect(parseVelibLatest(text("live/velib/latest.json")).s).toEqual([
      [12, 3, 25],
      [0, 1, 27],
      null,
    ]);
    const h = parseVelibHistory(text("live/velib/history/2026-12-08/13.json"));
    expect(h.e[0]).toEqual([1796735100, 0, -1, 0]);
    expect(velibHistoryPath(1796735100)).toBe(
      "live/velib/history/2026-12-08/13.json",
    );
    expect(
      parseWeather(text("live/weather/latest.json")).current.weather_code,
    ).toBe(61);
  });

  it("rejects contract violations", () => {
    const m = text("manifest.json");
    expect(() => parseManifest(m.replace('"schema":1', '"schema":2'))).toThrow(
      /schema/,
    );
    expect(() =>
      parseManifest(m.replace('"1301_13722":{', '"1302_13722":{')),
    ).toThrow(/area\.tiles/);
    expect(() =>
      parseRoutes(text("transit/routes.json").replace('"rer"', '"tram"')),
    ).toThrow(/mode/);
    expect(() =>
      parseVelibHistory({ schema: 1, fetched: 0, e: [[1, 0, 0, 0]] }),
    ).toThrow(/both deltas/);
    expect(() =>
      parseVelibLatest({ schema: 1, t: 0, fetched: 0, s: [[1, 2]] }),
    ).toThrow(/3 items/);
  });
});

describe("tile GLBs", () => {
  it.each(["lod0", "ground"] as const)(
    "loads %s.glb with GLTFLoader",
    async (kind) => {
      const path = `tiles/1301_13722/${kind}.glb`;
      const want = expected[path]!.groups as Record<
        string,
        {
          vertices: number;
          triangles: number;
          bboxMin: number[];
          bboxMax: number[];
          firstColor: number[];
        }
      >;
      const { groups } = await parseTileGlb(bin(path), kind, "1301_13722");
      expect([...groups.keys()]).toEqual(Object.keys(want));
      for (const [name, mesh] of groups) {
        const g = want[name]!;
        expect(mesh.geometry.getAttribute("position").count).toBe(g.vertices);
        expect(mesh.geometry.index!.count).toBe(3 * g.triangles);
        const box = new Box3().setFromObject(mesh); // uses the node's dequantization transform
        expect(box.min.toArray()).toEqual(g.bboxMin);
        expect(box.max.toArray()).toEqual(g.bboxMax);
        const color = mesh.geometry.getAttribute("color");
        expect(
          [color.getX(0), color.getY(0), color.getZ(0), color.getW(0)].map(
            (c) => Math.round(c * 255),
          ),
        ).toEqual(g.firstColor);
      }
    },
  );

  it("rejects a tile mismatch", async () => {
    await expect(
      parseTileGlb(bin("tiles/1301_13722/lod0.glb"), "lod0", "1_1"),
    ).rejects.toThrow(FormatError);
  });
});
