// Golden-fixture tests. pipeline/tests/test_formats.py asserts the same values from fixtures/.
import { readFileSync } from "node:fs";
import { Box3 } from "three";
import { describe, expect, it } from "vitest";
import {
  FormatError,
  NONE_U16,
  NONE_U32,
  NONE_U8,
  type TileKind,
  dayTypeOf,
  fold,
  mergeManifests,
  moverRoutesPath,
  parseCurrent,
  parseDemand,
  parseManifest,
  parseRoutes,
  parseSearchIndex,
  parseStations,
  parseTileGlb,
  parseTransitManifest,
  parseWorldManifest,
  stationModes,
  supertileOf,
  parseVelibHistory,
  parseVelibLatest,
  parseVelibStations,
  parseWeather,
  pedsPath,
  readMoverRoutes,
  readPeds,
  readShapes,
  readTrips,
  heightAt,
  readHeights,
  readTerrain,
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

  it("reads shapes.bin without the optional bed section", () => {
    const full = new Uint8Array(bin("transit/shapes.bin"));
    const s = readShapes(full.slice().buffer);
    const v = s.dist.length;
    // The bed section (u8[V], padded to 4) sits after dist; drop it and clear the flag.
    const bedAt =
      16 + 4 * (s.count + 1) + Math.ceil((2 * s.count) / 4) * 4 + 16 * v;
    const bedLen = Math.ceil(v / 4) * 4;
    const plain = new Uint8Array(full.length - bedLen);
    plain.set(full.subarray(0, bedAt));
    plain.set(full.subarray(bedAt + bedLen), bedAt);
    plain[6] = 0;
    const p = readShapes(plain);
    expect(p.bed).toBeNull();
    expect(p.ids).toEqual(s.ids);
    expect(Array.from(p.dist)).toEqual(Array.from(s.dist));
    const odd = full.slice();
    odd[6] = 0x3;
    expect(() => readShapes(odd)).toThrow(/flags/);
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

  it("reads the terrain heightfield and heightAt", () => {
    const entry = parseWorldManifest(text("manifest.json")).terrain!;
    const t = readTerrain(bin("terrain/heights.bin"), entry);
    const want = expected["terrain/heights.bin"] as unknown as {
      nx: number;
      ny: number;
      heights: number[];
      heightAt: [number, number, number][];
    };
    expect([t.nx, t.ny]).toEqual([want.nx, want.ny]);
    expect(Array.from(t.heights)).toEqual(want.heights);
    for (const [x, y, z] of want.heightAt)
      expect(heightAt(t, x, y), `${x},${y}`).toBeCloseTo(z, 9);
    expect(heightAt(t, -1180, -880)).toBeCloseTo(3, 9);
    expect(heightAt(t, -1190, -900)).toBeCloseTo(0.5, 9);
    expect(heightAt(t, -1170, -870)).toBeCloseTo(5.75, 9);
    expect(heightAt(t, -9999, -9999)).toBe(0);
    expect(heightAt(t, 9999, 9999)).toBeCloseTo(5, 9);
    expect(heightAt(null, 123, -45)).toBe(0);
    expect(() =>
      readTerrain(bin("terrain/heights.bin"), { ...entry, nx: 4 }),
    ).toThrow(/manifest says/);
    expect(() =>
      readHeights(new Uint8Array(bin("terrain/heights.bin")).slice(0, 52)),
    ).toThrow();
  });

  it("accepts a world manifest without terrain", () => {
    const w = JSON.parse(text("manifest.json"));
    delete w.terrain;
    expect(parseWorldManifest(w).terrain).toBeUndefined();
    w.terrain = {
      ...parseWorldManifest(text("manifest.json")).terrain,
      step: 0,
    };
    expect(() => parseWorldManifest(w)).toThrow(/step/);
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
  const world = () => parseWorldManifest(text("manifest.json"));
  const transit = () => parseTransitManifest(text("transit/manifest.json"));

  it("parses the manifests and resolves paths", () => {
    const m = mergeManifests(world(), transit());
    expect(tripsPath(m, "2026-12-08", 8)).toBe("2026-12-08/08.bin");
    expect(moverRoutesPath(m, "walk", "1301_13722")).toBe(
      "movers/walk/1301_13722.bin",
    );
    expect(pedsPath(m, "1301_13722")).toBe("peds/1301_13722.bin");
    expect(m.tiles["1301_13722"]!.bytes).toBe(
      (expected["tiles/1301_13722/lod0.glb"]!.byteLength as number) +
        (expected["tiles/1301_13722/ground.glb"]!.byteLength as number),
    );
    expect(m.supertiles!["325_3430"]!.bytes).toBe(
      expected["supertiles/325_3430/lod2.glb"]!.byteLength,
    );
    expect(m.landmarks!.map((l) => l.glb)).toEqual([
      "landmarks/tour-saint-jacques.glb",
    ]);
    expect(m.sources.map((s) => s.id)).toEqual([
      "apur-emprise-batie",
      "idfm-gtfs",
    ]);
    expect(m.transitBuild).toBe(transit().build);
    expect(m.waterZ).toBe(-4);
    expect(() =>
      parseWorldManifest({ ...JSON.parse(text("manifest.json")), waterZ: 2 }),
    ).toThrow();
    expect(dayTypeOf(m, "2026-12-08")).toBe("weekday");
    expect(dayTypeOf(m, "2026-12-12")).toBe("saturday");
    expect(dayTypeOf(m, "2026-12-13")).toBe("sunday_holiday");
  });

  it("parses the build pointer", () => {
    const c = parseCurrent(text("current.json"));
    expect(c.paused).toBe(false);
    expect(c.world!.manifest).toBe(`world/v${world().build}/manifest.json`);
    expect(c.transit!.manifest).toBe(
      `transit/v${transit().build}/manifest.json`,
    );
    expect(parseCurrent({ schema: 2, paused: true })).toEqual({
      schema: 2,
      paused: true,
    });
    expect(() => parseCurrent({ schema: 2, world: world().build })).toThrow(
      /transit/,
    );
    expect(() => parseCurrent({ schema: 2, paused: 1 })).toThrow(/paused/);
  });

  it("reads schema 1 (legacy) as both layers", () => {
    const w = JSON.parse(text("manifest.json"));
    const t = JSON.parse(text("transit/manifest.json"));
    for (const k of ["layer", "terrain", "supertiles", "landmarks", "search"])
      delete w[k];
    const legacy = {
      ...w,
      schema: 1,
      calendar: t.calendar,
      transit: t.transit,
    };
    const m = parseManifest(legacy);
    expect(m.transitBuild).toBe(m.build);
    expect(parseWorldManifest(legacy).tiles).toEqual(w.tiles);
    const b = w.build as string;
    const c = parseCurrent({
      schema: 1,
      build: b,
      manifest: `v${b}/manifest.json`,
    });
    expect(c.world).toEqual(c.transit);
    expect(c.world!.manifest).toBe(`v${b}/manifest.json`);
  });

  it("maps tiles to supertiles", () => {
    expect(supertileOf("1301_13722")).toBe("325_3430");
    expect(supertileOf("-1_-4")).toBe("-1_-1");
    expect(supertileOf("-5_3")).toBe("-2_0");
  });

  it("parses transit JSON", () => {
    const routes = parseRoutes(text("transit/routes.json"));
    expect(routes.map((r) => r.mode)).toEqual(["metro", "rer", "tram"]);
    const stations = parseStations(text("transit/stations.json"));
    expect(stations[0]!.name).toBe("Châtelet");
    expect(stations.map((s) => stationModes(routes, s))).toEqual(
      stations.map((s) => s.modes),
    );
  });

  it("parses the search index and folds like the pipeline", () => {
    const e = parseSearchIndex(text(world().search!));
    expect(e.map((x) => x.kind)).toEqual([
      "station",
      "velib",
      "landmark",
      "street",
    ]);
    for (const [raw, key] of Object.entries(
      expected["search/fold"] as Record<string, string>,
    ))
      expect(fold(raw)).toBe(key);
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
    const t = text("transit/manifest.json");
    expect(() =>
      parseWorldManifest(m.replace('"schema":2', '"schema":3')),
    ).toThrow(/schema/);
    expect(() => parseWorldManifest(t)).toThrow(/layer/);
    expect(() => parseTransitManifest(m)).toThrow(/layer/);
    expect(() =>
      parseWorldManifest(m.replace('"1301_13722":{', '"1302_13722":{')),
    ).toThrow(/area\.tiles/);
    expect(() =>
      parseWorldManifest(m.replace('"325_3430":{', '"325_3431":{')),
    ).toThrow(/supertiles/);
    expect(() =>
      parseWorldManifest(m.replace('"yaw":0.25', '"yaw":7')),
    ).toThrow(/yaw/);
    expect(() =>
      parseRoutes(text("transit/routes.json").replace('"rer"', '"bus"')),
    ).toThrow(/mode/);
    expect(() =>
      parseStations(
        text("transit/stations.json").replace(
          '["metro","rer"]',
          '["rer","metro"]',
        ),
      ),
    ).toThrow(/modes/);
    expect(() =>
      parseSearchIndex(
        text("search/index.json").replace(',"ref":"IDFM:71264"', ""),
      ),
    ).toThrow(/ref/);
    expect(() =>
      parseVelibHistory({ schema: 1, fetched: 0, e: [[1, 0, 0, 0]] }),
    ).toThrow(/both deltas/);
    expect(() =>
      parseVelibLatest({ schema: 1, t: 0, fetched: 0, s: [[1, 2]] }),
    ).toThrow(/3 items/);
  });
});

describe("tile GLBs", () => {
  it.each([
    ["tiles/1301_13722/lod0.glb", "lod0", "1301_13722"],
    ["tiles/1301_13722/ground.glb", "ground", "1301_13722"],
    ["supertiles/325_3430/lod2.glb", "lod2", "325_3430"],
    ["landmarks/tour-saint-jacques.glb", "landmark", "tour-saint-jacques"],
  ] as [string, TileKind, string][])(
    "loads %s with GLTFLoader",
    async (path, kind, tile) => {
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
      const { groups } = await parseTileGlb(bin(path), kind, tile);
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
