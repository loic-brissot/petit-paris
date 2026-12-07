"""Golden-fixture tests. vitest (web/src/data/formats/formats.test.ts) asserts the same values."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from petit_paris.formats import (
    FormatError,
    glb,
    live,
    manifest,
    movers,
    search,
    terrain,
    transit,
    velib,
)
from petit_paris.formats.fixtures import FIXTURES_DIR, build_fixtures

EXPECTED = json.loads((FIXTURES_DIR / "expected.json").read_text())


def fx(path: str) -> bytes:
    return (FIXTURES_DIR / path).read_bytes()


def test_committed_fixtures_match_generator() -> None:
    generated = build_fixtures()
    on_disk = {
        p.relative_to(FIXTURES_DIR).as_posix()
        for p in FIXTURES_DIR.rglob("*")
        if p.is_file() and p.name != "README.md"
    }
    assert on_disk == set(generated), "stale or missing fixtures: regenerate them"
    for path, data in generated.items():
        assert fx(path) == data, f"{path} differs from the generator: regenerate fixtures"


def _assert_fields(obj: object, expected: dict, mapping: dict[str, str]) -> None:
    for key, value in expected.items():
        if key == "byteLength":
            continue
        got = getattr(obj, mapping.get(key, key))
        if isinstance(got, np.ndarray):
            got = got.reshape(-1).tolist()
        assert got == value, key


TRIPS_MAP = {
    "serviceDay": "service_day",
    "tripKey": "trip_key",
    "stopOffset": "stop_offset",
    "stopDist": "stop_dist",
}
ROUTES_MAP = {
    "tileI": "tile_i",
    "tileJ": "tile_j",
    "vertexOffset": "vertex_offset",
    "speedFactor": "speed_factor",
}


@pytest.mark.parametrize("path", [p for p in EXPECTED if p.endswith((".bin", ".glb"))])
def test_byte_length(path: str) -> None:
    data = fx(path)
    assert len(data) == EXPECTED[path]["byteLength"]
    assert len(data) % 4 == 0


def test_shapes() -> None:
    s = transit.read_shapes(fx("transit/shapes.bin"))
    _assert_fields(s, EXPECTED["transit/shapes.bin"], {"vertexOffset": "vertex_offset"})
    xyz, dist = s.shape(0)
    assert xyz.shape == (3, 3) and dist[0] == 0


def test_shapes_bed_is_optional() -> None:
    s = transit.read_shapes(fx("transit/shapes.bin"))
    assert s.bed is not None and s.bed.tolist()[-4:] == [0, 1, 0, 0]
    plain = transit.write_shapes(transit.Shapes(s.vertex_offset, s.route, s.xyz, s.dist, s.ids))
    assert plain[6:8] == b"\x00\x00" and len(plain) == len(fx("transit/shapes.bin")) - 12
    assert transit.read_shapes(plain).bed is None
    bad = transit.Shapes(s.vertex_offset, s.route, s.xyz, s.dist, s.ids, np.full(len(s.dist), 2))
    with pytest.raises(FormatError, match="bed"):
        transit.write_shapes(bad)
    flagged = bytearray(fx("transit/shapes.bin"))
    flagged[6] = 0x3  # an undefined bit
    with pytest.raises(FormatError, match="flags"):
        transit.read_shapes(flagged)


@pytest.mark.parametrize("path", ["transit/2026-12-08/08.bin", "transit/2026-12-08/25.bin"])
def test_trips(path: str) -> None:
    t = transit.read_trips(fx(path))
    _assert_fields(t, EXPECTED[path], TRIPS_MAP)


@pytest.mark.parametrize("mode", movers.MODES)
def test_mover_routes(mode: str) -> None:
    path = f"movers/{mode}/1301_13722.bin"
    m = movers.read_mover_routes(fx(path))
    _assert_fields(m, EXPECTED[path], ROUTES_MAP)
    assert m.tile == "1301_13722"


def test_peds() -> None:
    p = movers.read_peds(fx("peds/1301_13722.bin"))
    _assert_fields(p, EXPECTED["peds/1301_13722.bin"], ROUTES_MAP)
    assert p.rate.shape == (2, 3, 24) and p.rate[1, 2, 10] == 2 * 3 * 10 * 0.5


def test_velib_placement() -> None:
    p = velib.read_placement(fx(velib.PLACEMENT_PATH))
    _assert_fields(p, EXPECTED[velib.PLACEMENT_PATH], {})
    # Ids are the GBFS station_id of the live fixture, minus the retired station.
    ids = [s[0] for s in live.load_velib_stations(fx("live/velib/stations.json"))["stations"]]
    assert p.ids == sorted(ids[:2])


def test_velib_placement_validates() -> None:
    xy = np.zeros((2, 2), np.float32)
    with pytest.raises(FormatError, match="sorted"):
        velib.write_placement(velib.VelibPlacement(["b", "a"], xy, np.zeros(2, np.float32)))
    with pytest.raises(FormatError, match="yaw"):
        velib.write_placement(velib.VelibPlacement(["a", "b"], xy, np.array([0, 3.2], np.float32)))
    empty = velib.write_placement(velib.VelibPlacement([], np.zeros((0, 2)), np.zeros(0)))
    assert velib.read_placement(empty).count == 0


def test_terrain_golden() -> None:
    entry = manifest.load_world_manifest(fx("manifest.json"))["terrain"]
    t = terrain.read_terrain(fx(terrain.TERRAIN_PATH), entry)
    want = EXPECTED[terrain.TERRAIN_PATH]
    assert t.heights.reshape(-1).tolist() == want["heights"]
    assert (t.nx, t.ny) == (want["nx"], want["ny"])
    for x, y, z in want["heightAt"]:
        assert terrain.height_at(t, x, y) == pytest.approx(z, abs=1e-9), (x, y)
    # Hand-checked: a sample, an edge midpoint, a cell centre, the clamped corners.
    assert terrain.height_at(t, -1180, -880) == pytest.approx(3.0)
    assert terrain.height_at(t, -1190, -900) == pytest.approx(0.5)
    assert terrain.height_at(t, -1170, -870) == pytest.approx(5.75)
    assert terrain.height_at(t, -9999, -9999) == 0.0
    assert terrain.height_at(t, 9999, 9999) == pytest.approx(5.0)
    assert terrain.height_at(None, 123.0, -45.0) == 0.0


def test_terrain_validates() -> None:
    entry = manifest.load_world_manifest(fx("manifest.json"))["terrain"]
    data = fx(terrain.TERRAIN_PATH)
    with pytest.raises(FormatError, match="manifest says"):
        terrain.read_terrain(data, {**entry, "nx": 4})
    with pytest.raises(FormatError, match="truncated"):
        terrain.read_heights(data[:-4])
    with pytest.raises(FormatError, match="range"):
        terrain.write_heights(np.array([[0, 40000], [0, 0]]))
    with pytest.raises(FormatError, match="delta"):
        terrain.write_heights(np.array([[-20000, 20000], [0, 0]]))
    # Row deltas that sum past int16 are rejected on read.
    bad = bytearray(data)
    bad[16:20] = (30000).to_bytes(2, "little", signed=True) * 2
    with pytest.raises(FormatError, match="range"):
        terrain.read_heights(bad)
    w = json.loads(fx("manifest.json"))
    w["terrain"]["step"] = 0
    with pytest.raises(FormatError, match="step"):
        manifest.load_world_manifest(json.dumps(w))
    del w["terrain"]  # a world with no terrain is valid (flat)
    assert "terrain" not in manifest.load_world_manifest(json.dumps(w))


def test_readers_are_zero_copy() -> None:
    data = bytearray(fx("transit/shapes.bin"))
    s = transit.read_shapes(data)
    at = 16 + 4 * (s.count + 1) + (2 * s.count + 3) // 4 * 4  # after vertexOffset and route
    data[at : at + 4] = np.float32(42).tobytes()  # xyz[0]
    assert s.xyz[0, 0] == 42


def test_round_trip_empty_and_full() -> None:
    for blob, reader, writer in [
        (fx("transit/shapes.bin"), transit.read_shapes, transit.write_shapes),
        (fx("transit/2026-12-08/08.bin"), transit.read_trips, transit.write_trips),
        (fx("movers/walk/1301_13722.bin"), movers.read_mover_routes, movers.write_mover_routes),
        (fx("movers/bike/1301_13722.bin"), movers.read_mover_routes, movers.write_mover_routes),
        (fx("peds/1301_13722.bin"), movers.read_peds, movers.write_peds),
    ]:
        assert writer(reader(blob)) == blob
    empty = transit.Trips.from_trips("2026-12-08", 3, [])
    assert transit.read_trips(transit.write_trips(empty)).count == 0


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda b: b"XXXX" + b[4:], "magic"),
        (lambda b: b[:4] + b"\x02\x00" + b[6:], "version"),
        (lambda b: b[:6] + b"\x01\x00" + b[8:], "flags"),
        (lambda b: b[:-4], "truncated|length"),
        (lambda b: b + b"\x00\x00\x00\x00", "length"),
    ],
)
def test_binary_rejects(mutate, message: str) -> None:
    with pytest.raises(FormatError, match=message):
        transit.read_trips(mutate(fx("transit/2026-12-08/08.bin")))


def test_writer_validates() -> None:
    bad = transit.Trips.from_trips(
        "2026-12-08",
        8,
        [{"tripKey": 1, "route": 0, "shape": 0, "headsign": "x", "direction": 0,
          "stops": [(0.0, 29000, 28990, None), (10.0, 29100, 29100, None)]}],
    )  # fmt: skip
    with pytest.raises(FormatError, match="out of order"):
        transit.write_trips(bad)
    inactive = transit.Trips.from_trips(
        "2026-12-08",
        9,
        [{"tripKey": 1, "route": 0, "shape": 0, "headsign": "x", "direction": 0,
          "stops": [(0.0, 29000, 29000, None), (10.0, 29100, 29100, None)]}],
    )  # fmt: skip
    with pytest.raises(FormatError, match="not active"):
        transit.write_trips(inactive)


def test_json_fixtures() -> None:
    m = manifest.load_world_manifest(fx("manifest.json"))
    t = manifest.load_transit_manifest(fx("transit/manifest.json"))
    assert manifest.trips_path(t, "2026-12-08", 8) == "2026-12-08/08.bin"
    assert manifest.mover_routes_path(m, "walk", "1301_13722") == "movers/walk/1301_13722.bin"
    assert manifest.peds_path(m, "1301_13722") == "peds/1301_13722.bin"
    assert m["tiles"]["1301_13722"]["bytes"] == (
        EXPECTED["tiles/1301_13722/lod0.glb"]["byteLength"]
        + EXPECTED["tiles/1301_13722/ground.glb"]["byteLength"]
    )
    assert (
        m["supertiles"]["325_3430"]["bytes"]
        == EXPECTED["supertiles/325_3430/lod2.glb"]["byteLength"]
    )
    assert [lm["glb"] for lm in m["landmarks"]] == ["landmarks/tour-saint-jacques.glb"]
    c = manifest.load_current(fx("current.json"))
    assert manifest.manifest_paths(c) == {
        "world": f"world/v{m['build']}/manifest.json",
        "transit": f"transit/v{t['build']}/manifest.json",
    }
    routes = transit.load_routes(fx("transit/routes.json"))
    assert [r["mode"] for r in routes] == ["metro", "rer", "tram"]
    stations = transit.load_stations(fx("transit/stations.json"))
    assert stations[0]["name"] == "Châtelet"
    assert [transit.station_modes(routes, s) for s in stations] == [s["modes"] for s in stations]
    entries = search.load_index(fx(m["search"]))
    assert [e["kind"] for e in entries] == list(search.KINDS)
    d = movers.load_demand(fx("movers/demand.json"))
    assert d["rates"]["car"]["weekday"][0][8] == 20.0
    assert d["hourPeriod"][8] == 1
    st = live.load_velib_stations(fx("live/velib/stations.json"))
    assert st["stations"][2][5] == 0
    lt = live.load_velib_latest(fx("live/velib/latest.json"))
    assert lt["s"] == [[12, 3, 25], [0, 1, 27], None]
    h = live.load_velib_history(fx("live/velib/history/2026-12-08/13.json"))
    assert h["e"][0] == [1796735100, 0, -1, 0]
    assert live.velib_history_path(1796735100) == "live/velib/history/2026-12-08/13.json"
    w = live.load_weather(fx("live/weather/latest.json"))
    assert w["current"]["weather_code"] == 61


def _legacy_manifest() -> dict:
    """The schema-1 combined manifest that the fixtures' two layers make up."""
    w = json.loads(fx("manifest.json"))
    t = json.loads(fx("transit/manifest.json"))
    for k in ("layer", "terrain", "supertiles", "landmarks", "search"):
        w.pop(k)
    w["schema"] = 1
    w["calendar"] = t["calendar"]
    w["transit"] = t["transit"]
    return w


def test_legacy_schema_1() -> None:
    legacy = _legacy_manifest()
    blob = json.dumps(legacy).encode()
    assert manifest.load_manifest(blob)["build"] == legacy["build"]
    assert manifest.load_world_manifest(blob)["tiles"] == legacy["tiles"]
    assert manifest.load_transit_manifest(blob)["transit"] == legacy["transit"]
    b = legacy["build"]
    c = manifest.load_current(
        manifest.dump_current({"schema": 1, "build": b, "manifest": f"v{b}/manifest.json"})
    )
    assert manifest.manifest_paths(c) == {
        "world": f"v{b}/manifest.json",
        "transit": f"v{b}/manifest.json",
    }


def test_pointer() -> None:
    paused = manifest.load_current(manifest.dump_pointer({"schema": 2, "paused": True}))
    assert manifest.manifest_paths(paused) is None
    with pytest.raises(FormatError, match="transit"):
        manifest.dump_pointer({"schema": 2, "world": "2026-12-08T05-00Z-1a2b3c4"})  # type: ignore[typeddict-item]
    with pytest.raises(FormatError, match="paused"):
        manifest.load_current(b'{"schema":2,"paused":1}')
    with pytest.raises(FormatError, match="schema"):
        manifest.load_current(b'{"schema":3}')


def test_supertile_of() -> None:
    assert manifest.supertile_of("1301_13722") == "325_3430"
    assert manifest.supertile_of("-1_-4") == "-1_-1"
    assert manifest.supertile_of("-5_3") == "-2_0"


def test_fold() -> None:
    for raw, key in EXPECTED["search/fold"].items():
        assert search.fold(raw) == key


def test_json_rejects() -> None:
    world, tr = fx("manifest.json"), fx("transit/manifest.json")
    with pytest.raises(FormatError, match="schema"):
        manifest.load_world_manifest(world.replace(b'"schema":2', b'"schema":3'))
    with pytest.raises(FormatError, match="layer"):
        manifest.load_world_manifest(tr)
    with pytest.raises(FormatError, match="layer"):
        manifest.load_transit_manifest(world)
    with pytest.raises(FormatError, match=r"area\.tiles"):
        manifest.load_world_manifest(world.replace(b'"1301_13722":{', b'"1302_13722":{'))
    with pytest.raises(FormatError, match="supertiles"):
        manifest.load_world_manifest(world.replace(b'"325_3430":{', b'"325_3431":{'))
    with pytest.raises(FormatError, match="yaw"):
        manifest.load_world_manifest(world.replace(b'"yaw":0.25', b'"yaw":7'))
    with pytest.raises(FormatError, match="mode"):
        transit.load_routes(fx("transit/routes.json").replace(b'"rer"', b'"bus"'))
    with pytest.raises(FormatError, match="modes"):
        transit.load_stations(
            fx("transit/stations.json").replace(b'["metro","rer"]', b'["rer","metro"]')
        )
    with pytest.raises(FormatError, match="ref"):
        search.load_index(fx("search/index.json").replace(b',"ref":"IDFM:71264"', b""))
    with pytest.raises(FormatError, match="both deltas"):
        live.dump_velib_history(0, [[1, 0, 0, 0]])
    with pytest.raises(FormatError, match="3 items"):
        live.dump_velib_latest(0, 0, [[1, 2]])


GLBS = [
    ("tiles/1301_13722/lod0.glb", "lod0", "1301_13722"),
    ("tiles/1301_13722/ground.glb", "ground", "1301_13722"),
    ("supertiles/325_3430/lod2.glb", "lod2", "325_3430"),
    ("landmarks/tour-saint-jacques.glb", "landmark", "tour-saint-jacques"),
]


@pytest.mark.parametrize(("path", "kind", "tile"), GLBS)
def test_glb(path: str, kind: str, tile: str) -> None:
    gltf, binary = glb.read_glb(fx(path))
    exp = EXPECTED[path]
    groups = glb.validate_tile_gltf(gltf, kind, tile)
    assert groups == list(exp["groups"])
    for node in gltf["nodes"]:
        prim = gltf["meshes"][node["mesh"]]["primitives"][0]
        acc = gltf["accessors"]
        g = exp["groups"][node["name"]]
        assert acc[prim["attributes"]["POSITION"]]["count"] == g["vertices"]
        assert acc[prim["indices"]]["count"] == 3 * g["triangles"]
        t = np.array(node.get("translation", [0, 0, 0]))
        s = np.array(node.get("scale", [1, 1, 1]))
        pos = acc[prim["attributes"]["POSITION"]]
        assert (np.array(pos["min"]) * s + t).tolist() == g["bboxMin"]
        assert (np.array(pos["max"]) * s + t).tolist() == g["bboxMax"]
    assert len(binary) == gltf["buffers"][0]["byteLength"]


def test_glb_rejects_bad_group() -> None:
    gltf, _ = glb.read_glb(fx("tiles/1301_13722/lod0.glb"))
    gltf["nodes"][0]["name"] = "water"
    with pytest.raises(FormatError, match="group"):
        glb.validate_tile_gltf(gltf, "lod0", "1301_13722")


def test_fixture_dir_is_repo_root() -> None:
    assert Path(__file__).resolve().parents[2] / "fixtures" == FIXTURES_DIR
