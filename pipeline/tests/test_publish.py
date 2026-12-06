"""Layer manifests from a baked directory, and publish against an in-memory S3."""

from __future__ import annotations

import json

import brotli
import pytest

from petit_paris import paths, publish
from petit_paris.areas import get_area
from petit_paris.bake import BakeContext
from petit_paris.bake.manifest import write_manifests
from petit_paris.formats.manifest import (
    MODES,
    load_current,
    load_transit_manifest,
    load_world_manifest,
)

BUILD = "2026-12-08T05-00Z-1a2b3c4"


def _bake(tmp_path, monkeypatch, build=BUILD) -> BakeContext:
    monkeypatch.setattr(paths, "DATA", tmp_path / "data")
    monkeypatch.setattr(paths, "OUT", tmp_path / "out")
    area = get_area("dev-tile")
    ctx = BakeContext.create(area, build)
    (ctx.work / "sources.json").write_text(
        json.dumps({"osm": {"id": "osm", "licence": "ODbL-1.0", "title": "OSM",
                            "fetched": "2026-12-07", "files": []}})
    )  # fmt: skip
    (tile,) = area.tile_ids
    ctx.write(f"tiles/{tile}/lod0.glb", b"g" * 100)
    ctx.write(f"tiles/{tile}/lod1.glb", b"g" * 10)
    ctx.write(f"tiles/{tile}/ground.glb", b"g" * 1)
    for rel in ("transit/routes.json", "transit/stations.json", "movers/demand.json"):
        ctx.write(rel, b"[]")
    ctx.write("transit/shapes.bin", b"\0" * 64)
    ctx.write("transit/2026-12-08/05.bin", b"\0" * 64)
    ctx.write("transit/2026-12-08/25.bin", b"\0" * 64)
    ctx.write("transit/2026-12-13/12.bin", b"\0" * 64)
    for m in MODES:
        ctx.write(f"movers/{m}/{tile}.bin", b"\0" * 32)
    ctx.write(f"peds/{tile}.bin", b"\0" * 32)
    return ctx


def test_layered_manifests_from_directory(tmp_path, monkeypatch):
    ctx = _bake(tmp_path, monkeypatch)
    assert write_manifests(ctx, ["buildings", "ground", "transit", "movers", "velib"]) == [
        "world",
        "transit",
    ]
    w = load_world_manifest((tmp_path / f"out/world/v{BUILD}/manifest.json").read_bytes())
    t = load_transit_manifest((tmp_path / f"out/transit/v{BUILD}/manifest.json").read_bytes())
    tile = ctx.area.tile_ids[0]
    assert w["schema"] == t["schema"] == 2
    assert w["layer"] == "world" and t["layer"] == "transit"
    assert w["tiles"][tile] == {"buildings": ["lod0.glb", "lod1.glb"], "ground": "ground.glb",
                                "bytes": 111}  # fmt: skip
    assert "bounds" not in w["area"]  # dev-tile has no outline
    assert not (ctx.out / "transit").exists()  # transit files live in their own layer
    assert (tmp_path / f"out/transit/v{BUILD}/routes.json").exists()
    assert (
        t["transit"]["routes"] == "routes.json" and t["transit"]["trips"] == "{serviceDay}/{HH}.bin"
    )
    assert t["transit"]["serviceDays"] == ["2026-12-08", "2026-12-13"]
    assert t["transit"]["tripHours"] == {"2026-12-08": [5, 25], "2026-12-13": [12]}
    assert t["calendar"] == {"2026-12-08": "weekday", "2026-12-13": "sunday_holiday"}
    assert w["sources"] == t["sources"] == [{"id": "osm", "fetched": "2026-12-07",
                                             "licence": "ODbL-1.0"}]  # fmt: skip


def test_paris_area_bounds():
    a = get_area("paris")
    assert 480 <= len(a.tiles) <= 540
    x0, y0, x1, y1 = a.bounds_world
    assert x1 - x0 == pytest.approx(18_010, abs=50) and y1 - y0 == pytest.approx(9_600, abs=50)
    # Bake bbox = outline + 1 km.
    bx0, _, bx1, _ = a.bake_bbox_l93
    assert bx1 - bx0 == pytest.approx(x1 - x0 + 2000, abs=0.1)


def test_manifest_refuses_missing_files(tmp_path, monkeypatch):
    ctx = _bake(tmp_path, monkeypatch)
    (ctx.out / f"peds/{ctx.area.tile_ids[0]}.bin").unlink()
    with pytest.raises(SystemExit, match="missing"):
        write_manifests(ctx, ["buildings", "ground", "movers", "velib"])
    # A partial bake only warns.
    assert write_manifests(ctx, ["buildings"]) == []


class FakeS3:
    class exceptions:
        class NoSuchKey(Exception):
            pass

    class Conflict(Exception):
        response = {"Error": {"Code": "PreconditionFailed"}}  # noqa: RUF012

    def __init__(self):
        self.objects: dict[str, dict] = {}
        self.order: list[str] = []
        self.etags: dict[str, int] = {}
        self.before_put = None  # hook to simulate a concurrent writer

    def put_object(self, Bucket, Key, Body, IfMatch=None, IfNoneMatch=None, **kw):
        if self.before_put and Key == "assets/current.json":
            hook, self.before_put = self.before_put, None
            hook(Key)
        if IfMatch is not None and str(self.etags.get(Key)) != IfMatch:
            raise self.Conflict()
        if IfNoneMatch == "*" and Key in self.objects:
            raise self.Conflict()
        self.objects[Key] = {"Body": Body, **kw}
        self.etags[Key] = self.etags.get(Key, 0) + 1
        self.order.append(Key)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey()
        body = self.objects[Key]["Body"]
        return {"Body": type("B", (), {"read": lambda _self: body})(), "ETag": str(self.etags[Key])}

    def get_paginator(self, _name):
        s3 = self

        class P:
            def paginate(self, Bucket, Prefix, Delimiter=None):
                keys = [k for k in s3.objects if k.startswith(Prefix)]
                if Delimiter:
                    cps = sorted({Prefix + k[len(Prefix) :].split("/")[0] + "/" for k in keys
                                  if "/" in k[len(Prefix) :]})  # fmt: skip
                    return [{"CommonPrefixes": [{"Prefix": c} for c in cps]}]
                return [{"Contents": [{"Key": k} for k in keys]}]

        return P()

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.objects.pop(o["Key"])


def _s3(monkeypatch) -> FakeS3:
    s3 = FakeS3()
    import boto3

    monkeypatch.setattr(boto3, "client", lambda _name: s3)
    return s3


def _pointer(s3, key="assets/current.json"):
    return load_current(s3.objects[key]["Body"])


def _layer_builds(s3, layer):
    pre = f"assets/{layer}/v" if layer else "assets/v"
    return {k[len(pre) :].split("/")[0] for k in s3.objects if k.startswith(pre)}


OLD = [f"2026-12-0{d}T05-00Z-0000000" for d in range(1, 4)]


def test_first_publish_upgrades_a_legacy_pointer(tmp_path, monkeypatch):
    s3 = _s3(monkeypatch)
    for b in OLD:
        s3.put_object(Bucket="b", Key=f"assets/v{b}/manifest.json", Body=b"{}")
    s3.put_object(Bucket="b", Key="assets/current.json",
                  Body=json.dumps({"schema": 1, "build": OLD[0],
                                   "manifest": f"v{OLD[0]}/manifest.json"}).encode())  # fmt: skip
    ctx = _bake(tmp_path, monkeypatch)
    write_manifests(ctx, ["buildings", "ground", "transit", "movers", "velib"])

    # World first: no transit build in S3 yet, so the legacy pointer and builds stay.
    s3.order.clear()
    assert publish.run("world", None, "b", keep=2) == BUILD
    assert _pointer(s3)["schema"] == 1
    assert s3.order[-1] == f"assets/world/v{BUILD}/manifest.json"
    assert _layer_builds(s3, None) == {*OLD}

    # Then transit: both layers exist and the pointer goes schema 2. Legacy builds go, except the
    # one that was live until now (open tabs may still read it); the next publish removes it.
    s3.order.clear()
    publish.run("transit", None, "b", keep=2)
    assert s3.order[-2:] == [f"assets/transit/v{BUILD}/manifest.json", "assets/current.json"]
    assert _pointer(s3) == {"schema": 2, "world": BUILD, "transit": BUILD}
    assert s3.objects["assets/current.json"]["CacheControl"] == publish.POINTER
    assert _layer_builds(s3, None) == {OLD[0]}
    publish.run("transit", None, "b", keep=2)
    assert _layer_builds(s3, None) == set()

    tile = ctx.area.tile_ids[0]
    glb = s3.objects[f"assets/world/v{BUILD}/tiles/{tile}/lod0.glb"]
    assert glb["ContentType"] == "model/gltf-binary" and glb["ContentEncoding"] == "br"
    assert brotli.decompress(glb["Body"]) == b"g" * 100
    assert glb["CacheControl"] == publish.IMMUTABLE
    js = s3.objects[f"assets/transit/v{BUILD}/routes.json"]
    assert js["ContentType"] == "application/json" and "ContentEncoding" not in js


def _seed_layers(s3):
    for layer in ("world", "transit"):
        for b in OLD:
            s3.put_object(Bucket="b", Key=f"assets/{layer}/v{b}/manifest.json", Body=b"{}")
    body = json.dumps({"schema": 2, "world": OLD[0], "transit": OLD[1]}).encode()
    s3.put_object(Bucket="b", Key="assets/current.json", Body=body)


def test_publish_keeps_the_other_layer_and_prunes_per_layer(tmp_path, monkeypatch):
    s3 = _s3(monkeypatch)
    _seed_layers(s3)
    ctx = _bake(tmp_path, monkeypatch)
    write_manifests(ctx, ["transit"])
    publish.run("transit", None, "b", keep=2)
    assert _pointer(s3) == {"schema": 2, "world": OLD[0], "transit": BUILD}
    # keep = 2: the new build and the newest old one; the previously live one is protected.
    assert _layer_builds(s3, "transit") == {BUILD, OLD[2], OLD[1]}
    assert _layer_builds(s3, "world") == {*OLD}  # untouched


def test_publish_while_paused_updates_the_live_pointer(tmp_path, monkeypatch):
    s3 = _s3(monkeypatch)
    _seed_layers(s3)
    live = s3.objects["assets/current.json"]["Body"]
    s3.put_object(Bucket="b", Key="assets/current.live.json", Body=live)
    s3.put_object(Bucket="b", Key="assets/current.json", Body=b'{"schema":2,"paused":true}\n')
    ctx = _bake(tmp_path, monkeypatch)
    write_manifests(ctx, ["transit"])
    publish.run("transit", None, "b", keep=1)
    assert _pointer(s3) == {"schema": 2, "paused": True}
    assert _pointer(s3, "assets/current.live.json") == {"schema": 2, "world": OLD[0],
                                                         "transit": BUILD}  # fmt: skip
    # keep = 1, but the build the live pointer named before stays.
    assert _layer_builds(s3, "transit") == {BUILD, OLD[1]}


def test_publish_retries_when_the_pointer_changes(tmp_path, monkeypatch):
    s3 = _s3(monkeypatch)
    _seed_layers(s3)
    ctx = _bake(tmp_path, monkeypatch)
    write_manifests(ctx, ["transit"])

    def world_publishes_meanwhile(key):
        if key == "assets/current.json":
            body = json.dumps({"schema": 2, "world": OLD[2], "transit": OLD[1]}).encode()
            s3.put_object(Bucket="b", Key=key, Body=body)

    s3.before_put = world_publishes_meanwhile
    publish.run("transit", None, "b", keep=0)
    assert _pointer(s3) == {"schema": 2, "world": OLD[2], "transit": BUILD}
