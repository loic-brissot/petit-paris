// Attribution (DATA_LICENSE.md): who to credit for each source a build used (manifest `sources`),
// plus the live feeds and services the client calls itself. One row per holder, so IDFM's three
// datasets show as one credit. A source id we don't know still shows, with its manifest licence.

import type { Source } from "../data/formats";
import type { Lang } from "../i18n";

export interface Holder {
  /** Attribution line, exactly as in DATA_LICENSE.md. */
  credit: string;
  url: string;
}

export interface Credit {
  credit: string;
  url?: string;
  data: string[];
  licences: string[];
  /** Latest `fetched` date of its baked sources, if any. */
  fetched?: string;
}

const HOLDERS = {
  osm: {
    credit: "© OpenStreetMap contributors",
    url: "https://www.openstreetmap.org/copyright",
  },
  apur: { credit: "© Apur", url: "https://opendata.apur.org/" },
  ign: { credit: "© IGN", url: "https://geoservices.ign.fr/" },
  idfm: {
    credit: "© Île-de-France Mobilités",
    url: "https://data.iledefrance-mobilites.fr/",
  },
  paris: { credit: "© Ville de Paris", url: "https://opendata.paris.fr/" },
  meteo: {
    credit: "Weather data by Open-Meteo.com",
    url: "https://open-meteo.com/",
  },
} satisfies Record<string, Holder>;
type HolderId = keyof typeof HOLDERS;

type Text = Record<Lang, string>;

/** Baked source ids (pipeline `ingest/sources.py`) → holder and what we use. */
export const SOURCE_INFO: Record<string, { holder: HolderId; data: Text }> = {
  osm: {
    holder: "osm",
    data: { fr: "Rues, eau, parcs, rail", en: "Streets, water, parks, rail" },
  },
  "apur-emprise-batie": {
    holder: "apur",
    data: {
      fr: "Emprises, époques et toitures des bâtiments",
      en: "Building footprints, era, roof type",
    },
  },
  "ign-bdtopo": {
    holder: "ign",
    data: { fr: "Hauteurs des bâtiments", en: "Building heights" },
  },
  "ign-rge-alti": {
    holder: "ign",
    data: { fr: "Relief", en: "Terrain elevation" },
  },
  "ign-admin-express": {
    holder: "ign",
    data: { fr: "Limites de Paris", en: "Paris boundary" },
  },
  "idfm-gtfs": {
    holder: "idfm",
    data: { fr: "Horaires (GTFS)", en: "Timetables (GTFS)" },
  },
  "idfm-acces": {
    holder: "idfm",
    data: {
      fr: "Référentiel arrêts et lignes",
      en: "Stops and lines reference",
    },
  },
  "idfm-validations": {
    holder: "idfm",
    data: { fr: "Profils de validation", en: "Validation profiles" },
  },
  "paris-comptages-routiers": {
    holder: "paris",
    data: { fr: "Comptages routiers", en: "Road counters" },
  },
  "paris-comptages-velo": {
    holder: "paris",
    data: { fr: "Comptages vélo", en: "Bike counters" },
  },
  "velib-gbfs": {
    holder: "paris",
    data: { fr: "Stations Vélib' (GBFS)", en: "Vélib' stations (GBFS)" },
  },
};

/** Not in any build: fetched live by the Lambdas or by the browser. */
export const LIVE: { holder: HolderId; data: Text; licence: string }[] = [
  {
    holder: "paris",
    data: {
      fr: "Disponibilité Vélib' en direct",
      en: "Live Vélib' availability",
    },
    licence: "ODbL-1.0",
  },
  {
    holder: "meteo",
    data: { fr: "Météo", en: "Weather" },
    licence: "CC-BY-4.0",
  },
  {
    holder: "ign",
    data: {
      fr: "Recherche d'adresses (Géoplateforme, BAN)",
      en: "Address search (Géoplateforme, BAN)",
    },
    licence: "etalab-2.0",
  },
];

const LICENCES: Record<string, string> = {
  "ODbL-1.0": "ODbL 1.0",
  "etalab-2.0": "Licence Ouverte 2.0",
  "CC-BY-4.0": "CC BY 4.0",
  MIT: "MIT",
};
export const licenceLabel = (spdx: string): string => LICENCES[spdx] ?? spdx;

/** Credits for a build's sources plus the live ones, in holder order. */
export function credits(sources: Source[], lang: Lang): Credit[] {
  const rows = new Map<string, Credit>();
  const add = (
    key: string,
    c: Omit<Credit, "data" | "licences">,
    data: string,
    licence: string,
    fetched?: string,
  ) => {
    let r = rows.get(key);
    if (!r) rows.set(key, (r = { ...c, data: [], licences: [] }));
    if (!r.data.includes(data)) r.data.push(data);
    const l = licenceLabel(licence);
    if (!r.licences.includes(l)) r.licences.push(l);
    if (fetched && (!r.fetched || fetched > r.fetched)) r.fetched = fetched;
  };
  for (const s of sources) {
    const info = SOURCE_INFO[s.id];
    if (info)
      add(
        info.holder,
        HOLDERS[info.holder],
        info.data[lang],
        s.licence,
        s.fetched,
      );
    else add(s.id, { credit: s.id }, s.id, s.licence, s.fetched);
  }
  for (const l of LIVE)
    add(l.holder, HOLDERS[l.holder], l.data[lang], l.licence);
  const order = Object.keys(HOLDERS);
  const rank = (k: string) =>
    order.includes(k) ? order.indexOf(k) : order.length;
  return [...rows.entries()]
    .sort((a, b) => rank(a[0]) - rank(b[0]))
    .map(([, c]) => c);
}

export const HOLDER_CREDITS = Object.values(HOLDERS).map((h) => h.credit);
