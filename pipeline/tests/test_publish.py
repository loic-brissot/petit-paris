"""Manifest from a baked directory, and publish against an in-memory S3."""

from __future__ import annotations

import json

import brotli
import pytest

from petit_paris import paths, publish
from petit_paris.areas import get_area
from petit_paris.bake import BakeContext
from petit_paris.bake.manifest import write_manifest
from petit_paris.formats.manifest import MODES, load_current, load_manifest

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


def test_manifest_from_directory(tmp_path, monkeypatch):
    ctx = _bake(tmp_path, monkeypatch)
    write_manifest(ctx)
    m = load_manifest((ctx.out / "manifest.json").read_bytes())
    tile = ctx.area.tile_ids[0]
    assert m["tiles"][tile] == {"buildings": ["lod0.glb", "lod1.glb"], "ground": "ground.glb",
                                "bytes": 111}  # fmt: skip
    assert m["transit"]["serviceDays"] == ["2026-12-08", "2026-12-13"]
    assert m["transit"]["tripHours"] == {"2026-12-08": [5, 25], "2026-12-13": [12]}
    assert m["calendar"] == {"2026-12-08": "weekday", "2026-12-13": "sunday_holiday"}
    assert m["sources"] == [{"id": "osm", "fetched": "2026-12-07", "licence": "ODbL-1.0"}]


def test_manifest_refuses_missing_files(tmp_path, monkeypatch):
    ctx = _bake(tmp_path, monkeypatch)
    (ctx.out / f"peds/{ctx.area.tile_ids[0]}.bin").unlink()
    with pytest.raises(SystemExit, match="missing"):
        write_manifest(ctx)


class FakeS3:
    class exceptions:
        class NoSuchKey(Exception):
            pass

    def __init__(self):
        self.objects: dict[str, dict] = {}
        self.order: list[str] = []

    def put_object(self, Bucket, Key, Body, **kw):
        self.objects[Key] = {"Body": Body, **kw}
        self.order.append(Key)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey()
        body = self.objects[Key]["Body"]
        return {"Body": type("B", (), {"read": lambda _self: body})()}

    def get_paginator(self, _name):
        s3 = self

        class P:
            def paginate(self, Bucket, Prefix, Delimiter=None):
                keys = [k for k in s3.objects if k.startswith(Prefix)]
                if Delimiter:
                    cps = sorted({Prefix + k[len(Prefix) :].split("/")[0] + "/" for k in keys})
                    return [{"CommonPrefixes": [{"Prefix": c} for c in cps]}]
                return [{"Contents": [{"Key": k} for k in keys]}]

        return P()

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.objects.pop(o["Key"])


def test_publish_order_headers_and_prune(tmp_path, monkeypatch):
    s3 = FakeS3()
    import boto3

    monkeypatch.setattr(boto3, "client", lambda _name: s3)
    old = [f"2026-12-0{d}T05-00Z-0000000" for d in range(1, 4)]
    for b in old:
        s3.put_object(Bucket="b", Key=f"assets/v{b}/manifest.json", Body=b"{}")
    s3.put_object(Bucket="b", Key="assets/current.json",
                  Body=json.dumps({"schema": 1, "build": old[0],
                                   "manifest": f"v{old[0]}/manifest.json"}).encode())  # fmt: skip
    s3.order.clear()

    ctx = _bake(tmp_path, monkeypatch)
    write_manifest(ctx)
    assert publish.run(None, "b", keep=2) == BUILD

    keys = s3.order
    assert keys[-1] == "assets/current.json" and keys[-2] == f"assets/v{BUILD}/manifest.json"
    assert load_current(s3.objects["assets/current.json"]["Body"])["build"] == BUILD
    assert s3.objects["assets/current.json"]["CacheControl"] == publish.POINTER
    tile = ctx.area.tile_ids[0]
    glb = s3.objects[f"assets/v{BUILD}/tiles/{tile}/lod0.glb"]
    assert glb["ContentType"] == "model/gltf-binary" and glb["ContentEncoding"] == "br"
    assert brotli.decompress(glb["Body"]) == b"g" * 100
    assert glb["CacheControl"] == publish.IMMUTABLE
    js = s3.objects[f"assets/v{BUILD}/transit/routes.json"]
    assert js["ContentType"] == "application/json" and "ContentEncoding" not in js
    # keep = 2: the new build and the newest old one; the previously live build is protected.
    left = {k.split("/")[1] for k in s3.objects if k.startswith("assets/v")}
    assert left == {f"v{BUILD}", f"v{old[2]}", f"v{old[0]}"}
