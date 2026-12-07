# Data sources and licences

The **code** in this repository is under the [MIT licence](LICENSE). The **data** Petit Paris
displays comes from the open-data sources below and stays under their licences. Tiles and files baked
from ODbL sources are derivative databases and are published under the
[ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).

| Source | Data used | Licence | Attribution |
|---|---|---|---|
| OpenStreetMap | Streets, water, parks, rail | ODbL 1.0 | © OpenStreetMap contributors |
| Apur | Building footprints, era, roof type | ODbL 1.0 | © Apur |
| IGN BD TOPO | Building heights | Licence Ouverte (Etalab) 2.0 | © IGN |
| IGN RGE ALTI | Terrain elevation (hills, river banks) | Licence Ouverte (Etalab) 2.0 | © IGN |
| IGN ADMIN EXPRESS | Paris boundary (which tiles are baked) | Licence Ouverte (Etalab) 2.0 | © IGN |
| IGN Géoplateforme geocoder (BAN) | Address search, asked from the browser; nothing is stored | Licence Ouverte (Etalab) 2.0 | © IGN |
| Île-de-France Mobilités | Timetables (GTFS), validation profiles | ODbL 1.0 ¹ | © Île-de-France Mobilités |
| Île-de-France Mobilités | Stops and lines reference data | Licence Ouverte (Etalab) 2.0 | © Île-de-France Mobilités |
| Île-de-France Mobilités (PRIM) | Real-time next arrivals, disruptions (from M3) | ODbL 1.0 | © Île-de-France Mobilités |
| Ville de Paris | Vélib' stations and availability (GBFS), road and bike counters | ODbL 1.0 | © Ville de Paris |
| Open-Meteo | Weather | CC BY 4.0 | Weather data by Open-Meteo.com |

¹ On 2026-12-06 the GTFS dataset's metadata on IDFM's portal read "Licence Mobilité". To be confirmed
with IDFM before the public launch; this table will be updated if its terms differ.

IDFM maps and plans (CC BY-NC-ND 3.0 FR) are **not** used.

The site's about panel builds its credits from each build's manifest `sources` plus the live feeds
(`web/src/ui/attribution.ts`); a test checks its attribution lines against this table.
