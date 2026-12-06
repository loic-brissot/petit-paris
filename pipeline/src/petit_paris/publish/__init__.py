"""`petit-paris publish`: `out/v{build}/` → `s3://{bucket}/assets/v{build}/`, then
`assets/current.json`.

- Every build file gets `Cache-Control: public, max-age=31536000, immutable` (docs/formats.md §1.6).
- CloudFront compresses JSON itself but not `application/octet-stream` / `model/gltf-binary`
  (checked in P6), so `.bin` and `.glb` are uploaded brotli-compressed with `Content-Encoding: br`.
- `current.json` goes last (`max-age=30`), once every file of the build is uploaded.
- Old builds beyond `keep` are deleted, never the live one or the one being published.
"""

from __future__ import annotations

import logging
import mimetypes
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import brotli

from .. import paths
from ..formats.manifest import dump_current, load_current, load_manifest

log = logging.getLogger(__name__)

IMMUTABLE = "public, max-age=31536000, immutable"
POINTER = "public, max-age=30"
CONTENT_TYPES = {
    ".glb": "model/gltf-binary",
    ".bin": "application/octet-stream",
    ".json": "application/json",
}
PRECOMPRESS = {".glb", ".bin"}
BUILD_DIR = re.compile(r"^assets/(v\d{4}-\d\d-\d\dT\d\d-\d\dZ-[0-9a-f]{7})/$")


@dataclass(frozen=True)
class Upload:
    key: str
    body: bytes
    content_type: str
    cache_control: str
    content_encoding: str | None = None


def plan(build_dir: Path, prefix: str) -> list[Upload]:
    """One upload per file of the build, manifest last."""
    files = sorted(p for p in build_dir.rglob("*") if p.is_file())
    files.sort(key=lambda p: p.name == "manifest.json")
    out = []
    for p in files:
        ext = p.suffix
        ct = CONTENT_TYPES.get(ext) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        body = p.read_bytes()
        enc = None
        if ext in PRECOMPRESS:
            body, enc = brotli.compress(body, quality=9), "br"
        key = f"{prefix}{p.relative_to(build_dir).as_posix()}"
        out.append(Upload(key, body, ct, IMMUTABLE, enc))
    return out


def _put(s3, bucket: str, u: Upload) -> None:
    extra = {"ContentType": u.content_type, "CacheControl": u.cache_control}
    if u.content_encoding:
        extra["ContentEncoding"] = u.content_encoding
    s3.put_object(Bucket=bucket, Key=u.key, Body=u.body, **extra)


def _builds(s3, bucket: str) -> list[str]:
    pages = s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix="assets/v", Delimiter="/"
    )
    found = []
    for page in pages:
        for cp in page.get("CommonPrefixes", []):
            m = BUILD_DIR.match(cp["Prefix"])
            if m:
                found.append(m.group(1)[1:])
    return sorted(found)


def prune(s3, bucket: str, keep: int, protect: set[str]) -> list[str]:
    """Delete `assets/v{build}/` for all but the newest `keep` builds (and `protect`)."""
    builds = _builds(s3, bucket)
    old = [b for b in builds[: max(0, len(builds) - keep)] if b not in protect]
    for b in old:
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"assets/v{b}/")
        keys = [o["Key"] for page in pages for o in page.get("Contents", [])]
        for k in range(0, len(keys), 1000):
            s3.delete_objects(
                Bucket=bucket,
                Delete={"Objects": [{"Key": x} for x in keys[k : k + 1000]], "Quiet": True},
            )
        log.info("pruned build %s (%d objects)", b, len(keys))
    return old


def run(build: str | None, bucket: str | None, keep: int = 7, dry_run: bool = False) -> str:
    bucket = bucket or os.environ.get("PETIT_PARIS_BUCKET")
    if not bucket and not dry_run:
        raise SystemExit("publish: --bucket or PETIT_PARIS_BUCKET required")
    if build is None:
        builds = sorted(p.name[1:] for p in paths.OUT.glob("v*") if (p / "manifest.json").exists())
        if not builds:
            raise SystemExit(f"publish: no baked build with a manifest in {paths.OUT}")
        build = builds[-1]
    build_dir = paths.OUT / f"v{build}"
    manifest = load_manifest((build_dir / "manifest.json").read_bytes())
    if manifest["build"] != build:
        raise SystemExit(f"publish: manifest build {manifest['build']} ≠ directory {build}")
    current = dump_current({"schema": 1, "build": build, "manifest": f"v{build}/manifest.json"})
    uploads = plan(build_dir, f"assets/v{build}/")
    raw = sum(p.stat().st_size for p in build_dir.rglob("*") if p.is_file())
    sent = sum(len(u.body) for u in uploads)
    log.info("publish %s: %d files, %.1f MB (%.1f MB on disk)", build, len(uploads), sent / 1e6,
             raw / 1e6)  # fmt: skip
    if dry_run:
        return build

    import boto3

    s3 = boto3.client("s3")
    *files, last = uploads  # the manifest goes after every file it lists
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(lambda u: _put(s3, bucket, u), files))
    _put(s3, bucket, last)
    previous = None
    try:
        obj = s3.get_object(Bucket=bucket, Key="assets/current.json")
        previous = load_current(obj["Body"].read())["build"]
    except s3.exceptions.NoSuchKey:
        pass
    _put(s3, bucket, Upload("assets/current.json", current, "application/json", POINTER))
    log.info("assets/current.json → %s (was %s)", build, previous)
    if keep > 0:
        prune(s3, bucket, keep, {build, *([previous] if previous else [])})
    return build
