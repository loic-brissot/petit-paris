import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  credits,
  HOLDER_CREDITS,
  licenceLabel,
  SOURCE_INFO,
} from "./attribution";

const repo = (p: string) =>
  readFileSync(new URL(`../../../${p}`, import.meta.url), "utf8");

describe("attribution", () => {
  it("credits every holder exactly as DATA_LICENSE.md does", () => {
    const doc = repo("DATA_LICENSE.md");
    for (const c of HOLDER_CREDITS) expect(doc).toContain(c);
  });

  it("knows every source the pipeline ingests", () => {
    const py = repo("pipeline/src/petit_paris/ingest/sources.py");
    const ids = [...py.matchAll(/Source\(\s*"([a-z0-9-]+)"/g)].map(
      (m) => m[1]!,
    );
    expect(ids.length).toBeGreaterThan(5);
    for (const id of ids) expect(SOURCE_INFO, id).toHaveProperty([id]);
  });

  it("groups a holder's datasets in one row, with the live feeds", () => {
    const rows = credits(
      [
        { id: "idfm-gtfs", fetched: "2026-12-06", licence: "ODbL-1.0" },
        { id: "idfm-acces", fetched: "2026-12-07", licence: "etalab-2.0" },
        { id: "osm", fetched: "2026-12-06", licence: "ODbL-1.0" },
        { id: "mystery", fetched: "2026-12-06", licence: "X-1" },
      ],
      "en",
    );
    expect(rows[0]!.credit).toBe("© OpenStreetMap contributors");
    const idfm = rows.find((r) => r.credit === "© Île-de-France Mobilités")!;
    expect(idfm.licences).toEqual(["ODbL 1.0", "Licence Ouverte 2.0"]);
    expect(idfm.fetched).toBe("2026-12-07");
    expect(rows.map((r) => r.credit)).toContain(
      "Weather data by Open-Meteo.com",
    );
    expect(rows.at(-1)).toMatchObject({ credit: "mystery", licences: ["X-1"] });
    // osm, IDFM, mystery + live: Ville de Paris, Open-Meteo, IGN.
    expect(rows.length).toBe(6);
  });

  it("labels licences", () => {
    expect(licenceLabel("etalab-2.0")).toBe("Licence Ouverte 2.0");
    expect(licenceLabel("Other")).toBe("Other");
  });
});
