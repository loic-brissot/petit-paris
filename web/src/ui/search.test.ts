import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { parseSearchIndex } from "../data/formats";
import { CITY_ORIGIN } from "../geo";
import { arcPlan, WIDTH_MAX } from "../render/camera";
import {
  DEFAULT_WIDTH,
  geocodeUrl,
  mergeResults,
  parseGeocode,
  SearchIndex,
} from "./search";

const fixture = parseSearchIndex(
  JSON.parse(
    readFileSync(
      new URL("../../../fixtures/search/index.json", import.meta.url),
      "utf8",
    ),
  ),
);

const idx = new SearchIndex([
  ...fixture,
  { name: "Rue de Rivoli", kind: "street", x: 100, y: 0, width: 900 },
  { name: "Rivoli - Musée du Louvre", kind: "velib", x: 0, y: 0, ref: "1" },
  { name: "Sacré-Cœur", kind: "landmark", x: 0, y: 5000, ref: "sacre-coeur" },
]);

describe("local search", () => {
  it("matches word prefixes, ignoring case and accents", () => {
    expect(idx.query("chat").map((r) => r.name)).toEqual(["Châtelet"]);
    expect(idx.query("sacre coeur")[0]!.name).toBe("Sacré-Cœur");
    expect(idx.query("SACRÉ-CŒUR")[0]!.ref).toBe("sacre-coeur");
    expect(idx.query("tour jacq")[0]!.kind).toBe("landmark");
    expect(idx.query("zzz")).toEqual([]);
    expect(idx.query("  ")).toEqual([]);
  });

  it("ranks names that start with the query first, then by kind", () => {
    const names = idx.query("rivoli").map((r) => `${r.kind}:${r.name}`);
    expect(names[0]).toBe("velib:Rivoli - Musée du Louvre");
    expect(names).toContain("street:Rue de Rivoli");
    // Two halves of a street come back once.
    expect(names.filter((n) => n === "street:Rue de Rivoli")).toHaveLength(1);
  });

  it("frames a result with the index width, else the kind's default", () => {
    expect(idx.query("rue de rivoli")[0]!.width).toBe(3050);
    expect(idx.query("chatelet")[0]!.width).toBe(DEFAULT_WIDTH.station);
  });
});

describe("geocoder", () => {
  it("asks for Paris addresses only", () => {
    const u = new URL(geocodeUrl("10 rue de rivoli"));
    expect(u.origin + u.pathname).toBe(
      "https://data.geopf.fr/geocodage/search",
    );
    expect(u.searchParams.get("citycode")).toBe("75056");
    expect(u.searchParams.get("index")).toBe("address");
    expect(u.searchParams.get("q")).toBe("10 rue de rivoli");
  });

  it("reads Lambert-93 x / y as world metres and drops other towns", () => {
    const res = parseGeocode({
      features: [
        {
          properties: {
            name: "10 Rue de Rivoli",
            postcode: "75004",
            city: "Paris",
            citycode: "75104",
            type: "housenumber",
            x: 653070.41,
            y: 6861908.04,
          },
        },
        {
          properties: { name: "Rue de la Paix", citycode: "94080", x: 1, y: 2 },
        },
        { properties: { name: "no coordinates" } },
      ],
    });
    expect(res).toHaveLength(1);
    expect(res[0]).toMatchObject({
      name: "10 Rue de Rivoli",
      kind: "address",
      detail: "75004 Paris",
    });
    expect(res[0]!.x).toBeCloseTo(653070.41 - CITY_ORIGIN[0]);
    expect(res[0]!.y).toBeCloseTo(6861908.04 - CITY_ORIGIN[1]);
    expect(parseGeocode(null)).toEqual([]);
  });

  it("drops addresses the local index already has", () => {
    const local = idx.query("rue de rivoli");
    const remote = [
      { ...local[0]!, kind: "address" as const, x: local[0]!.x + 10 },
      {
        name: "1 Rue de Rivoli",
        kind: "address" as const,
        x: 0,
        y: 0,
        width: 250,
      },
    ];
    const m = mergeResults(local, remote);
    expect(m.map((r) => r.kind)).toEqual([
      ...local.map((r) => r.kind),
      "address",
    ]);
  });
});

describe("fly-to arc", () => {
  const s = (x: number, width: number) => ({
    x,
    z: 0,
    yaw: 0,
    pitch: 45,
    width,
  });
  it("takes 1 s for a hop and at most 2 s across the city", () => {
    expect(arcPlan(s(0, 500), s(100, 500)).dur).toBeCloseTo(1, 1);
    expect(arcPlan(s(0, 500), s(18000, 500)).dur).toBe(2);
  });
  it("zooms out to hold both ends, never past the max width", () => {
    const p = arcPlan(s(0, 500), s(4000, 500));
    expect(Math.exp(Math.log(500) + p.lift)).toBeCloseTo(5200);
    const far = arcPlan(s(0, 500), s(18000, 500));
    expect(Math.exp(Math.log(500) + far.lift)).toBeCloseTo(WIDTH_MAX);
    expect(arcPlan(s(0, 8000), s(10, 300)).lift).toBeGreaterThanOrEqual(0);
  });
});
