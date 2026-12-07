"""Golden fixtures shared by pytest and vitest (repo-root `fixtures/`).

Regenerate after a deliberate format change, then commit the result:

    uv run --directory pipeline python -m petit_paris.formats.fixtures

`expected.json` holds the decoded values of every binary fixture; both test suites read the
binaries with their own reader and compare against it. pytest also checks the committed files are
exactly what this script produces.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
from typing import Any

import numpy as np

from . import glb, live, manifest, movers, search, terrain, transit, velib

FIXTURES_DIR = Path(__file__).resolve().parents[4] / "fixtures"
BUILD = "2026-12-08T05-00Z-1a2b3c4"  # world layer
TRANSIT_BUILD = "2026-12-08T05-00Z-9f8e7d6"
TILE = "1301_13722"
SUPERTILE = manifest.supertile_of(TILE)  # 325_3430
LANDMARK = "tour-saint-jacques"
DAY = "2026-12-08"
FETCHED = 1796735400  # 2026-12-08T13:10:00Z


def _f32list(a: np.ndarray) -> list[float]:
    return [float(v) for v in np.asarray(a, np.float32).reshape(-1)]


def _intlist(a: np.ndarray) -> list[int]:
    return [int(v) for v in np.asarray(a).reshape(-1)]


# --- transit -------------------------------------------------------------------------------------

ROUTES: list[transit.Route] = [
    {
        "id": "IDFM:C01371",
        "short": "1",
        "long": "La Défense - Château de Vincennes",
        "mode": "metro",
        "color": "#ffcd00",
        "textColor": "#000000",
    },
    {
        "id": "IDFM:C01743",
        "short": "B",
        "long": "Aéroport CDG 2 TGV / Mitry - Claye ↔ Robinson / Saint-Rémy-lès-Chevreuse",
        "mode": "rer",
        "color": "#5291ce",
        "textColor": "#ffffff",
    },
    {
        "id": "IDFM:C01390",
        "short": "T3a",
        "long": "Pont du Garigliano - Porte de Vincennes",
        "mode": "tram",
        "color": "#ff7e2e",
        "textColor": "#000000",
    },
]

STATIONS: list[transit.Station] = [
    {
        "id": "IDFM:71264",
        "name": "Châtelet",
        "x": -180.25,
        "y": 245.5,
        "routes": [0, 1],
        "modes": ["metro", "rer"],
    },
    {
        "id": "IDFM:73794",
        "name": "Saint-Michel Notre-Dame",
        "x": -310.75,
        "y": -105.0,
        "routes": [1],
        "modes": ["rer"],
    },
    {
        "id": "IDFM:70143",
        "name": "Porte de Versailles",
        "x": -4810.5,
        "y": -3120.0,
        "routes": [2],
        "modes": ["tram"],
    },
]
assert all(s["modes"] == transit.station_modes(ROUTES, s) for s in STATIONS)


def _shapes() -> transit.Shapes:
    return transit.Shapes.from_lists(
        ids=["IDFM:shape-1a", "IDFM:shape-Bn", "IDFM:shape-T3a"],
        route=[0, 1, 2],
        xyz=[
            np.array([[-200, 100, 0], [-200, 350, -12], [100, 350, -12]]),
            np.array([[-310.75, -105, -25], [-180.25, 245.5, -25]]),
            # Tram: surface only; paved, then grass, then paved again.
            np.array(
                [[-4900, -3150, 0], [-4810.5, -3120, 0], [-4700, -3100, 0], [-4600, -3100, 0]]
            ),
        ],
        bed=[np.zeros(3), np.zeros(2), np.array([0, 1, 0, 0])],
    )


def _trips_08() -> transit.Trips:
    return transit.Trips.from_trips(
        DAY,
        8,
        [
            {
                "tripKey": 7,
                "route": 1,
                "shape": 1,
                "headsign": "Saint-Rémy-lès-Chevreuse",
                "direction": 1,
                "stops": [(0.0, 29500, 29560, 1), (373.5, 29700, 29700, 0)],
            },
            {
                "tripKey": 3,
                "route": 0,
                "shape": 0,
                "headsign": "Château de Vincennes",
                "direction": 0,
                "stops": [
                    (0.0, 28800, 28830, None),
                    (250.25, 28920, 28950, 0),
                    (550.25, 29040, 29040, None),
                ],
            },
        ],
    )


def _trips_25() -> transit.Trips:
    # Service-day hour 25: past midnight, times > 86 400.
    return transit.Trips.from_trips(
        DAY,
        25,
        [
            {
                "tripKey": 12,
                "route": 0,
                "shape": 0,
                "headsign": "La Défense",
                "direction": None,
                "stops": [(0.0, 89900, 89910, None), (550.25, 90100, 90100, 0)],
            }
        ],
    )


def _expect_shapes(s: transit.Shapes) -> dict[str, Any]:
    return {
        "count": s.count,
        "ids": s.ids,
        "vertexOffset": _intlist(s.vertex_offset),
        "route": _intlist(s.route),
        "xyz": _f32list(s.xyz),
        "dist": _f32list(s.dist),
        "bed": _intlist(s.bed) if s.bed is not None else None,
    }


def _expect_trips(t: transit.Trips) -> dict[str, Any]:
    return {
        "count": t.count,
        "serviceDay": t.service_day,
        "hour": t.hour,
        "tripKey": _intlist(t.trip_key),
        "stopOffset": _intlist(t.stop_offset),
        "route": _intlist(t.route),
        "shape": _intlist(t.shape),
        "headsign": _intlist(t.headsign),
        "direction": _intlist(t.direction),
        "stopDist": _f32list(t.stop_dist),
        "arr": _intlist(t.arr),
        "dep": _intlist(t.dep),
        "station": _intlist(t.station),
        "headsigns": t.headsigns,
    }


# --- movers --------------------------------------------------------------------------------------


def _mover_routes() -> dict[str, movers.MoverRoutes]:
    car = movers.MoverRoutes.from_lists(
        "car",
        TILE,
        polylines=[
            np.array([[-1400, -900], [-1400, -600], [-1100, -600]]),
            np.array([[-1200, -950], [-1050, -950]]),
        ],
        speed=[8.5, 11.0],
        speed_factor=[[1.25, 0.5, 0.875, 0.625], [1.0, 0.75, 1.0, 0.75]],
        weight=[3.0, 1.5],
    )
    bike = movers.MoverRoutes.from_lists("bike", TILE, [], [], [], [])
    walk = movers.MoverRoutes.from_lists(
        "walk",
        TILE,
        polylines=[np.array([[-1250, -720], [-1250, -700], [-1230, -700]])],
        speed=[1.375],
        speed_factor=[[1.0, 1.125, 1.0, 1.125]],
        weight=[1.0],
        origin=[0],
    )
    return {"car": car, "bike": bike, "walk": walk}


def _expect_mover_routes(m: movers.MoverRoutes) -> dict[str, Any]:
    return {
        "count": m.count,
        "mode": m.mode,
        "tileI": m.tile_i,
        "tileJ": m.tile_j,
        "vertexOffset": _intlist(m.vertex_offset),
        "xy": _f32list(m.xy),
        "dist": _f32list(m.dist),
        "speed": _f32list(m.speed),
        "speedFactor": _f32list(m.speed_factor),
        "weight": _f32list(m.weight),
        "origin": _intlist(m.origin),
    }


def _peds() -> movers.PedSpawns:
    p, d, h = np.meshgrid(np.arange(2), np.arange(3), np.arange(24), indexing="ij")
    return movers.PedSpawns(
        tile_i=1301,
        tile_j=13722,
        xy=np.array([[-1250, -720], [-1100, -880.5]], np.float32),
        rate=((p + 1) * (d + 1) * h * 0.5).astype(np.float32),
        kind=np.array([0, 1], np.uint8),
    )


def _expect_peds(p: movers.PedSpawns) -> dict[str, Any]:
    return {
        "count": p.count,
        "tileI": p.tile_i,
        "tileJ": p.tile_j,
        "xy": _f32list(p.xy),
        "rate": _f32list(p.rate),
        "kind": _intlist(p.kind),
    }


DEMAND: movers.Demand = {
    "schema": 1,
    "hourPeriod": [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 2, 2, 0, 0],
    "tiles": [TILE],
    "rates": {
        mode: {
            dt: [[round(h * k * m, 2) for h in range(24)]]
            for dt, k in (("weekday", 1.0), ("saturday", 0.75), ("sunday_holiday", 0.5))
        }
        for mode, m in (("car", 2.5), ("bike", 1.25))
    },
}

# --- tiles (GLB) ---------------------------------------------------------------------------------


def _quad(corners: list[list[float]], normal: list[float]) -> tuple[np.ndarray, list[int]]:
    """Four corners in order around the face; winding is fixed so the face points along `normal`."""
    c = np.asarray(corners, np.float64)
    tri = [0, 1, 2, 0, 2, 3]
    if np.dot(np.cross(c[1] - c[0], c[2] - c[0]), normal) < 0:
        tri = [0, 2, 1, 0, 3, 2]
    return c, tri


def _mesh(faces: list[tuple[list[list[float]], list[float], list[int]]]) -> dict[str, np.ndarray]:
    pos, nrm, col, idx = [], [], [], []
    for corners, normal, rgba in faces:
        c, tri = _quad(corners, normal)
        base = len(pos)
        pos.extend(c.tolist())
        nrm.extend([normal] * 4)
        col.extend([rgba] * 4)
        idx.extend(base + t for t in tri)
    return {
        "position": np.asarray(pos, np.float32),
        "normal": np.asarray(nrm, np.float32),
        "color": np.asarray(col, np.uint8),
        "indices": np.asarray(idx, np.uint16),
    }


def _building_mesh() -> dict[str, np.ndarray]:
    # World x -1250..-1240, y -750..-740, 20 m tall → glTF X -1250..-1240, Y 0..20, Z 740..750.
    x0, x1, z0, z1, h = -1250.0, -1240.0, 740.0, 750.0, 20.0
    wall, roof = [222, 205, 170, 90], [66, 84, 105, 90]  # linear rgb, a = building seed 90
    return _mesh(
        [
            ([[x0, h, z0], [x1, h, z0], [x1, h, z1], [x0, h, z1]], [0, 1, 0], roof),
            ([[x0, 0, z1], [x1, 0, z1], [x1, h, z1], [x0, h, z1]], [0, 0, 1], wall),
            ([[x0, 0, z0], [x1, 0, z0], [x1, h, z0], [x0, h, z0]], [0, 0, -1], wall),
            ([[x1, 0, z0], [x1, 0, z1], [x1, h, z1], [x1, h, z0]], [1, 0, 0], wall),
            ([[x0, 0, z0], [x0, 0, z1], [x0, h, z1], [x0, h, z0]], [-1, 0, 0], wall),
        ]
    )


def _box(x0: float, x1: float, z0: float, z1: float, h: float, rgba: list[int]):
    """Walls and a roof of a glTF-space box, base at Y = 0."""
    return _mesh(
        [
            ([[x0, h, z0], [x1, h, z0], [x1, h, z1], [x0, h, z1]], [0, 1, 0], rgba),
            ([[x0, 0, z1], [x1, 0, z1], [x1, h, z1], [x0, h, z1]], [0, 0, 1], rgba),
            ([[x0, 0, z0], [x1, 0, z0], [x1, h, z0], [x0, h, z0]], [0, 0, -1], rgba),
            ([[x1, 0, z0], [x1, 0, z1], [x1, h, z1], [x1, h, z0]], [1, 0, 0], rgba),
            ([[x0, 0, z0], [x0, 0, z1], [x0, h, z1], [x0, h, z0]], [-1, 0, 0], rgba),
        ]
    )


def _landmark_mesh() -> dict[str, np.ndarray]:
    # Local space: 10 m × 10 m, 52 m tall, base centred on the origin.
    return _box(-5.0, 5.0, -5.0, 5.0, 52.0, [200, 190, 160, 255])


def _supertile_meshes() -> dict[str, dict[str, np.ndarray]]:
    # One merged block, the landmark in place (world x -360..-350, y 240..250), flat ground.
    x0, x1, z0, z1 = -2000.0, 0.0, 0.0, 2000.0
    up = [0.0, 1.0, 0.0]
    return {
        "buildings": _box(-1250.0, -1230.0, 730.0, 750.0, 18.0, [222, 205, 170, 255]),
        "landmarks": _box(-360.0, -350.0, -250.0, -240.0, 52.0, [200, 190, 160, 255]),
        "ground": _mesh(
            [([[x0, 0, z0], [x1, 0, z0], [x1, 0, z1], [x0, 0, z1]], up, [220, 198, 165, 255])]
        ),
    }


def _ground_meshes() -> dict[str, dict[str, np.ndarray]]:
    x0, x1, z0, z1 = -1500.0, -1000.0, 500.0, 1000.0
    up = [0.0, 1.0, 0.0]
    return {
        "ground": _mesh(
            [([[x0, 0, z0], [x1, 0, z0], [x1, 0, z1], [x0, 0, z1]], up, [220, 198, 165, 255])]
        ),
        "water": _mesh(
            [([[x0, 0, 600], [x1, 0, 600], [x1, 0, 650], [x0, 0, 650]], up, [70, 135, 155, 255])]
        ),
    }


def _build_glb(
    kind: str, meshes: dict[str, dict[str, np.ndarray]], quantize: bool, tile: str = TILE
) -> bytes:
    """Write a GLB following docs/formats.md §3 (plain, or with KHR_mesh_quantization)."""
    buf = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    gltf_meshes, nodes, materials = [], [], []

    def add_view(data: bytes, stride: int | None, target: int) -> int:
        buf.extend(b"\x00" * (-len(buf) % 4))
        view = {"buffer": 0, "byteOffset": len(buf), "byteLength": len(data), "target": target}
        if stride:
            view["byteStride"] = stride
        buf.extend(data)
        views.append(view)
        return len(views) - 1

    def add_accessor(**kw: Any) -> int:
        accessors.append(kw)
        return len(accessors) - 1

    for name, m in meshes.items():
        node: dict[str, Any] = {"name": name, "mesh": len(gltf_meshes)}
        pos, n = m["position"], len(m["position"])
        if quantize:
            t, s = pos.min(axis=0), 0.25
            q = np.round((pos - t) / s)
            assert np.allclose(q * s + t, pos) and q.max() < 32768
            q16 = np.zeros((n, 4), "<i2")
            q16[:, :3] = q
            pv = add_view(q16.tobytes(), 8, 34962)
            pa = add_accessor(
                bufferView=pv, componentType=glb.SHORT, count=n, type="VEC3",
                min=[int(v) for v in q.min(axis=0)], max=[int(v) for v in q.max(axis=0)],
            )  # fmt: skip
            n8 = np.zeros((n, 4), "<i1")
            n8[:, :3] = np.round(m["normal"] * 127)
            nv = add_view(n8.tobytes(), 4, 34962)
            na = add_accessor(
                bufferView=nv, componentType=glb.BYTE, normalized=True, count=n, type="VEC3"
            )
            node["translation"] = [float(v) for v in t]
            node["scale"] = [s, s, s]
        else:
            pv = add_view(pos.astype("<f4").tobytes(), None, 34962)
            pa = add_accessor(
                bufferView=pv, componentType=glb.FLOAT, count=n, type="VEC3",
                min=[float(v) for v in pos.min(axis=0)], max=[float(v) for v in pos.max(axis=0)],
            )  # fmt: skip
            nv = add_view(m["normal"].astype("<f4").tobytes(), None, 34962)
            na = add_accessor(bufferView=nv, componentType=glb.FLOAT, count=n, type="VEC3")
        cv = add_view(m["color"].tobytes(), None, 34962)
        ca = add_accessor(
            bufferView=cv, componentType=glb.UBYTE, normalized=True, count=n, type="VEC4"
        )
        iv = add_view(m["indices"].astype("<u2").tobytes(), None, 34963)
        ia = add_accessor(
            bufferView=iv, componentType=glb.USHORT, count=len(m["indices"]), type="SCALAR"
        )
        materials.append(
            {
                "name": name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [1, 1, 1, 1],
                    "metallicFactor": 0,
                    "roughnessFactor": 1,
                },
            }
        )
        gltf_meshes.append(
            {
                "name": name,
                "primitives": [
                    {
                        "attributes": {"POSITION": pa, "NORMAL": na, "COLOR_0": ca},
                        "indices": ia,
                        "material": len(materials) - 1,
                        "mode": 4,
                    }
                ],
            }
        )
        nodes.append(node)
    buf.extend(b"\x00" * (-len(buf) % 4))
    gltf: dict[str, Any] = {
        "asset": {
            "version": "2.0",
            "generator": "petit-paris fixtures",
            "extras": {"petitParis": {"schema": 1, _extras_key(kind): tile, "kind": kind}},
        },
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": gltf_meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(buf)}],
    }
    if quantize:
        gltf["extensionsUsed"] = ["KHR_mesh_quantization"]
        gltf["extensionsRequired"] = ["KHR_mesh_quantization"]
    return glb.write_glb(gltf, bytes(buf))


def _extras_key(kind: str) -> str:
    return "landmark" if kind == "landmark" else "tile"


def _expect_glb(
    kind: str, meshes: dict[str, dict[str, np.ndarray]], tile: str = TILE
) -> dict[str, Any]:
    return {
        "kind": kind,
        _extras_key(kind): tile,
        "groups": {
            name: {
                "vertices": len(m["position"]),
                "triangles": len(m["indices"]) // 3,
                "bboxMin": _f32list(m["position"].min(axis=0)),
                "bboxMax": _f32list(m["position"].max(axis=0)),
                "firstColor": _intlist(m["color"][0]),
            }
            for name, m in meshes.items()
        },
    }


# --- live ----------------------------------------------------------------------------------------

VELIB_STATIONS: list[live.VelibStation] = [
    ("213688169", "4012", "Hôtel de Ville", -455.12, 120.5, 40),
    ("516709288", "1013", "Châtelet - Rivoli", -780.25, 310.75, 28),
    ("17278902806", "4103", "Île Saint-Louis (retirée)", 120.0, -60.25, 0),
]
VELIB_LATEST = [[12, 3, 25], [0, 1, 27], None]
VELIB_HISTORY = [
    [FETCHED - 300, 0, -1, 0],
    [FETCHED - 240, 0, 0, -2],
    [FETCHED - 240, 1, 0, 1],
    [FETCHED - 60, 1, 2, -1],
]
WEATHER_CURRENT: dict[str, Any] = {
    "time": FETCHED - 900,
    "interval": 900,
    "temperature_2m": 7.5,
    "precipitation": 0.2,
    "cloud_cover": 85,
    "visibility": 12000.0,
    "weather_code": 61,
    "is_day": 1,
}


# --- Vélib' placement ----------------------------------------------------------------------------


def _placement() -> velib.VelibPlacement:
    # Station ids of VELIB_STATIONS (sorted); the retired one has no pad.
    return velib.VelibPlacement(
        ids=["213688169", "516709288"],
        xy=np.array([[-457.5, 118.25], [-776.0, 316.5]], np.float32),
        yaw=np.array([0.5, 3.0], np.float32),
    )


def _expect_placement(p: velib.VelibPlacement) -> dict[str, Any]:
    return {"count": p.count, "ids": p.ids, "xy": _f32list(p.xy), "yaw": _f32list(p.yaw)}


# --- terrain -------------------------------------------------------------------------------------

# 5 x 4 samples, 20 m apart, from the south-west corner (-1200, -900); centimetres of world z.
TERRAIN_ENTRY: manifest.TerrainEntry = {
    "path": terrain.TERRAIN_PATH,
    "x0": -1200.0,
    "y0": -900.0,
    "step": 20.0,
    "nx": 5,
    "ny": 4,
    "scale": 0.01,
    "datum": 30.5,
}
TERRAIN_HEIGHTS = np.array(
    [
        [0, 100, 250, 250, -50],
        [200, 300, 500, 450, 100],
        [400, 600, 900, 800, 300],
        [600, 900, 1300, 1100, 500],
    ],
    np.int16,
)
# World (x, y) points for `height_at`: a sample, an edge midpoint, a cell centre, and clamped ones.
TERRAIN_POINTS = [
    (-1200.0, -900.0),
    (-1190.0, -900.0),
    (-1180.0, -880.0),
    (-1170.0, -870.0),
    (-1163.5, -851.25),
    (-1000.0, -890.0),
    (-5000.0, -5000.0),
    (5000.0, 5000.0),
    (-1300.0, -860.0),
]


def _expect_terrain() -> dict[str, Any]:
    t = terrain.read_terrain(terrain.write_heights(TERRAIN_HEIGHTS), TERRAIN_ENTRY)
    return {
        "nx": t.nx,
        "ny": t.ny,
        "heights": _intlist(TERRAIN_HEIGHTS),
        "heightAt": [[x, y, terrain.height_at(t, x, y)] for x, y in TERRAIN_POINTS],
    }


# --- search ------------------------------------------------------------------------------------

SEARCH: list[search.Entry] = [
    {"name": "Châtelet", "kind": "station", "x": -180.25, "y": 245.5, "ref": "IDFM:71264"},
    {"name": "Hôtel de Ville", "kind": "velib", "x": -455.12, "y": 120.5, "ref": "213688169"},
    {"name": "Tour Saint-Jacques", "kind": "landmark", "x": -355.0, "y": 245.0, "ref": LANDMARK},
    {"name": "Rue de Rivoli", "kind": "street", "x": -1520.5, "y": 410.25, "width": 3050.0},
]
FOLD_CASES = [
    "Châtelet",
    "Saint-Germain-l'Auxerrois",
    "Sacré-Cœur",
    "  Rue  d’Aboukir ",
    "Place de l'Hôtel-de-Ville – Esplanade de la Libération",
    "ÆON Straße",
    "Pont Neuf (1607)",
    "ÉGLISE SAINT-EUSTACHE",
]


# --- assembly ------------------------------------------------------------------------------------


def build_fixtures() -> dict[str, bytes]:
    """All generated fixture files, keyed by path relative to `fixtures/`."""
    files: dict[str, bytes] = {}
    expected: dict[str, Any] = {}

    shapes, t08, t25 = _shapes(), _trips_08(), _trips_25()
    files["transit/routes.json"] = transit.dump_routes(ROUTES)
    files["transit/stations.json"] = transit.dump_stations(STATIONS)
    files["transit/shapes.bin"] = transit.write_shapes(shapes)
    expected["transit/shapes.bin"] = _expect_shapes(shapes)
    for t in (t08, t25):
        path = f"transit/{DAY}/{t.hour:02d}.bin"
        files[path] = transit.write_trips(t)
        expected[path] = _expect_trips(t)

    for mode, m in _mover_routes().items():
        path = f"movers/{mode}/{TILE}.bin"
        files[path] = movers.write_mover_routes(m)
        expected[path] = _expect_mover_routes(m)
    files["movers/demand.json"] = movers.dump_demand(DEMAND)
    peds = _peds()
    files[f"peds/{TILE}.bin"] = movers.write_peds(peds)
    expected[f"peds/{TILE}.bin"] = _expect_peds(peds)

    placement = _placement()
    files[velib.PLACEMENT_PATH] = velib.write_placement(placement)
    expected[velib.PLACEMENT_PATH] = _expect_placement(placement)

    files[terrain.TERRAIN_PATH] = terrain.write_heights(TERRAIN_HEIGHTS)
    expected[terrain.TERRAIN_PATH] = _expect_terrain()

    building, ground = {"buildings": _building_mesh()}, _ground_meshes()
    files[f"tiles/{TILE}/lod0.glb"] = _build_glb("lod0", building, quantize=True)
    files[f"tiles/{TILE}/ground.glb"] = _build_glb("ground", ground, quantize=False)
    expected[f"tiles/{TILE}/lod0.glb"] = _expect_glb("lod0", building)
    expected[f"tiles/{TILE}/ground.glb"] = _expect_glb("ground", ground)

    supertile = _supertile_meshes()
    st_path = f"supertiles/{SUPERTILE}/lod2.glb"
    files[st_path] = _build_glb("lod2", supertile, quantize=False, tile=SUPERTILE)
    expected[st_path] = _expect_glb("lod2", supertile, SUPERTILE)
    landmark = {"landmarks": _landmark_mesh()}
    lm_path = f"landmarks/{LANDMARK}.glb"
    files[lm_path] = _build_glb("landmark", landmark, quantize=True, tile=LANDMARK)
    expected[lm_path] = _expect_glb("landmark", landmark, LANDMARK)

    files[search.SEARCH_PATH] = search.dump_index(SEARCH)
    expected["search/fold"] = {c: search.fold(c) for c in FOLD_CASES}

    tile_bytes = len(files[f"tiles/{TILE}/lod0.glb"]) + len(files[f"tiles/{TILE}/ground.glb"])
    files["manifest.json"] = manifest.dump_world_manifest(
        {
            "schema": 2,
            "layer": "world",
            "build": BUILD,
            "area": {
                "name": "fixtures",
                "tiles": [TILE],
                "bounds": [-1500.0, -1000.0, -1000.0, -500.0],
            },
            "waterZ": -4.0,
            "terrain": TERRAIN_ENTRY,
            "sources": [{"id": "apur-emprise-batie", "fetched": DAY, "licence": "ODbL-1.0"}],
            "tiles": {
                TILE: {"buildings": ["lod0.glb"], "ground": "ground.glb", "bytes": tile_bytes}
            },
            "supertiles": {SUPERTILE: {"lod2": "lod2.glb", "bytes": len(files[st_path])}},
            "landmarks": [
                {
                    "id": LANDMARK,
                    "name": "Tour Saint-Jacques",
                    "glb": lm_path,
                    "footprint": "apur:75104000AB0012",
                    "x": -355.0,
                    "y": 245.0,
                    "z": 0.0,
                    "yaw": 0.25,
                    "scale": 1.0,
                }
            ],
            "search": search.SEARCH_PATH,
            "movers": {
                "modes": list(movers.MODES),
                "routes": "movers/{mode}/{tile}.bin",
                "demand": "movers/demand.json",
                "peds": "peds/{tile}.bin",
            },
        }
    )
    files["transit/manifest.json"] = manifest.dump_transit_manifest(
        {
            "schema": 2,
            "layer": "transit",
            "build": TRANSIT_BUILD,
            "sources": [{"id": "idfm-gtfs", "fetched": DAY, "licence": "ODbL-1.0"}],
            "calendar": {DAY: "weekday"},
            "transit": {
                "serviceDays": [DAY],
                "routes": "routes.json",
                "shapes": "shapes.bin",
                "stations": "stations.json",
                "trips": "{serviceDay}/{HH}.bin",
                "tripHours": {DAY: [8, 25]},
            },
        }
    )
    files["current.json"] = manifest.dump_pointer(
        {"schema": 2, "world": BUILD, "transit": TRANSIT_BUILD}
    )

    files["live/velib/stations.json"] = live.dump_velib_stations(FETCHED - 1800, VELIB_STATIONS)
    files["live/velib/latest.json"] = live.dump_velib_latest(FETCHED - 45, FETCHED, VELIB_LATEST)
    files[live.velib_history_path(FETCHED - 300)] = live.dump_velib_history(FETCHED, VELIB_HISTORY)
    files["live/weather/latest.json"] = live.dump_weather(FETCHED, WEATHER_CURRENT)

    for path, data in files.items():
        if path.endswith(".bin") or path.endswith(".glb"):
            expected.setdefault(path, {})["byteLength"] = len(data)
    files["expected.json"] = (json.dumps(expected, indent=1, ensure_ascii=False) + "\n").encode()
    return dict(sorted(files.items()))


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURES_DIR
    for path, data in build_fixtures().items():
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"{len(data):>7}  {path}")


if __name__ == "__main__":
    assert struct.pack("<I", 1) == b"\x01\x00\x00\x00"
    main()
