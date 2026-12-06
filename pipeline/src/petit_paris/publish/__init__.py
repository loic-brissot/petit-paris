"""`petit-paris publish --layer world|transit`: `out/{layer}/v{build}/` →
`s3://{bucket}/assets/{layer}/v{build}/`, then the build pointer (docs/formats.md §1.6, §2.1).

- Every build file gets `Cache-Control: public, max-age=31536000, immutable`.
- CloudFront compresses JSON itself but not `application/octet-stream` / `model/gltf-binary`
  (checked in P6), so `.bin` and `.glb` are uploaded brotli-compressed with `Content-Encoding: br`.
- The manifest goes after every file it lists, the pointer last (`max-age=30`).
- The pointer is read, modified and written back with a conditional put (`If-Match`), so publishing
  one layer keeps the other layer's build even when both workflows publish at once. A schema-1
  pointer (M1) is upgraded: the other layer is taken from its newest build in S3, and the pointer
  stays schema 1 until both layers have one.
- While paused (`current.json` is `{"paused": true}`), the live pointer is `current.live.json`: it
  is updated instead, so a daily build never unpauses the site.
- Each layer keeps its newest `keep` builds. Never pruned: the build being published and every build
  that `current.json` or `current.live.json` names, before or after this publish. Legacy
  `assets/v{build}/` builds go once no pointer names them.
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
from ..formats.manifest import (
    LAYERS,
    dump_pointer,
    load_current,
    load_transit_manifest,
    load_world_manifest,
)

log = logging.getLogger(__name__)

IMMUTABLE = "public, max-age=31536000, immutable"
POINTER = "public, max-age=30"
CURRENT = "assets/current.json"
LIVE = "assets/current.live.json"
CONTENT_TYPES = {
    ".glb": "model/gltf-binary",
    ".bin": "application/octet-stream",
    ".json": "application/json",
}
PRECOMPRESS = {".glb", ".bin"}
BUILD = r"\d{4}-\d\d-\d\dT\d\d-\d\dZ-[0-9a-f]{7}"
BUILD_DIR = re.compile(rf"^assets/(?:(world|transit)/)?v({BUILD})/$")
LOADERS = {"world": load_world_manifest, "transit": load_transit_manifest}
RETRIES = 5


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
    files.sort(key=lambda p: p.relative_to(build_dir).as_posix() == "manifest.json")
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


def _put(s3, bucket: str, u: Upload, **cond) -> None:
    extra = {"ContentType": u.content_type, "CacheControl": u.cache_control, **cond}
    if u.content_encoding:
        extra["ContentEncoding"] = u.content_encoding
    s3.put_object(Bucket=bucket, Key=u.key, Body=u.body, **extra)


def _error_code(e: Exception) -> str | None:
    return getattr(e, "response", {}).get("Error", {}).get("Code")


def _get(s3, bucket: str, key: str) -> tuple[dict | None, str | None]:
    """(pointer, ETag), or (None, None) if the key does not exist."""
    try:
        obj = s3.get_object(Bucket=bucket, Key=key)
    except s3.exceptions.NoSuchKey:
        return None, None
    return load_current(obj["Body"].read()), obj.get("ETag")


def builds(s3, bucket: str, layer: str | None) -> list[str]:
    """Build ids under `assets/{layer}/` (`None`: the legacy `assets/v*/`), oldest first."""
    prefix = f"assets/{layer}/v" if layer else "assets/v"
    pages = s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix, Delimiter="/"
    )
    found = []
    for page in pages:
        for cp in page.get("CommonPrefixes", []):
            m = BUILD_DIR.match(cp["Prefix"])
            if m and m.group(1) == layer:
                found.append(m.group(2))
    return sorted(found)


def named(pointer: dict | None) -> dict[str | None, set[str]]:
    """{layer: build ids} a pointer names; legacy schema-1 builds under the key None."""
    out: dict[str | None, set[str]] = {None: set(), "world": set(), "transit": set()}
    if not pointer:
        return out
    if pointer["schema"] == 1:
        out[None].add(pointer["build"])
    else:
        for layer in LAYERS:
            if layer in pointer:
                out[layer].add(pointer[layer])
    return out


def updated_pointer(s3, bucket: str, base: dict | None, layer: str, build: str) -> dict | None:
    """`base` with `layer` set to `build`. From a schema-1 (or missing) base, the other layer is
    its newest build in S3; None if it has none yet (the pointer must then stay as it is)."""
    if base and base["schema"] == 2:
        return {"schema": 2, **{k: base[k] for k in LAYERS if k in base}, layer: build}
    other = next(k for k in LAYERS if k != layer)
    found = builds(s3, bucket, other)
    if not found:
        return None
    return {"schema": 2, layer: build, other: found[-1]}


def _delete_prefix(s3, bucket: str, prefix: str) -> int:
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    keys = [o["Key"] for page in pages for o in page.get("Contents", [])]
    for k in range(0, len(keys), 1000):
        s3.delete_objects(
            Bucket=bucket,
            Delete={"Objects": [{"Key": x} for x in keys[k : k + 1000]], "Quiet": True},
        )
    return len(keys)


def prune(s3, bucket: str, layer: str, keep: int, protect: set[str]) -> list[str]:
    """Delete `assets/{layer}/v{build}/` for all but the newest `keep` builds and `protect`."""
    found = builds(s3, bucket, layer)
    old = [b for b in found[: max(0, len(found) - keep)] if b not in protect]
    for b in old:
        n = _delete_prefix(s3, bucket, f"assets/{layer}/v{b}/")
        log.info("pruned %s build %s (%d objects)", layer, b, n)
    return old


def prune_legacy(s3, bucket: str, protect: set[str]) -> list[str]:
    """Delete every schema-1 `assets/v{build}/` that no pointer names."""
    old = [b for b in builds(s3, bucket, None) if b not in protect]
    for b in old:
        n = _delete_prefix(s3, bucket, f"assets/v{b}/")
        log.info("pruned legacy build %s (%d objects)", b, n)
    return old


def latest_local(layer: str) -> str:
    root = paths.OUT / layer
    found = sorted(p.name[1:] for p in root.glob("v*") if (p / "manifest.json").exists())
    if not found:
        raise SystemExit(f"publish: no baked {layer} build with a manifest in {root}")
    return found[-1]


def write_pointer(s3, bucket: str, layer: str, build: str) -> tuple[str, dict | None, list]:
    """Point `layer` at `build` (read-modify-write, retried on a concurrent change). Returns the
    key written (or "" if the pointer had to stay as it was), the new pointer and every pointer
    seen (for pruning)."""
    for _ in range(RETRIES):
        current, etag = _get(s3, bucket, CURRENT)
        key, base, base_etag = CURRENT, current, etag
        if current and current.get("paused"):
            live, live_etag = _get(s3, bucket, LIVE)
            if live is None:
                raise SystemExit(f"publish: paused but {LIVE} is missing; not touching the pointer")
            key, base, base_etag = LIVE, live, live_etag
        new = updated_pointer(s3, bucket, base, layer, build)
        seen = [current, *([base] if key == LIVE else [])]
        if new is None:
            log.warning("pointer stays %s: no %s build in S3 yet", base,
                        next(k for k in LAYERS if k != layer))  # fmt: skip
            return "", None, seen
        cond = {"IfMatch": base_etag} if base_etag else {"IfNoneMatch": "*"}
        body = Upload(key, dump_pointer(new), "application/json", POINTER)  # type: ignore[arg-type]
        try:
            _put(s3, bucket, body, **cond)
        except Exception as e:
            if _error_code(e) in ("PreconditionFailed", "ConditionalRequestConflict"):
                log.info("pointer changed while publishing; retrying")
                continue
            raise
        log.info("%s → %s (was %s)", key, new, base)
        return key, new, seen
    raise SystemExit("publish: the pointer kept changing; giving up")


def run(
    layer: str,
    build: str | None,
    bucket: str | None,
    keep: int = 7,
    dry_run: bool = False,
) -> str:
    if layer not in LAYERS:
        raise SystemExit(f"publish: unknown layer {layer!r}; known: {', '.join(LAYERS)}")
    bucket = bucket or os.environ.get("PETIT_PARIS_BUCKET")
    if not bucket and not dry_run:
        raise SystemExit("publish: --bucket or PETIT_PARIS_BUCKET required")
    build = build or latest_local(layer)
    build_dir = paths.OUT / layer / f"v{build}"
    manifest = LOADERS[layer]((build_dir / "manifest.json").read_bytes())
    if manifest["schema"] != 2 or manifest["build"] != build:
        raise SystemExit(f"publish: {build_dir}/manifest.json is not the schema-2 {layer} {build}")
    uploads = plan(build_dir, f"assets/{layer}/v{build}/")
    raw = sum(p.stat().st_size for p in build_dir.rglob("*") if p.is_file())
    sent = sum(len(u.body) for u in uploads)
    log.info("publish %s %s: %d files, %.1f MB (%.1f MB on disk)", layer, build, len(uploads),
             sent / 1e6, raw / 1e6)  # fmt: skip
    if dry_run:
        return build

    import boto3

    s3 = boto3.client("s3")
    *files, last = uploads  # the manifest goes after every file it lists
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(lambda u: _put(s3, bucket, u), files))
    _put(s3, bucket, last)
    _, new, seen = write_pointer(s3, bucket, layer, build)

    if keep > 0:
        # Whatever is live now (both pointers re-read) plus what was live before this publish.
        protect: dict[str | None, set[str]] = {None: set(), "world": set(), "transit": set()}
        for p in [*seen, new, _get(s3, bucket, CURRENT)[0], _get_live(s3, bucket)]:
            for k, v in named(p).items():
                protect[k] |= v
        protect[layer].add(build)
        prune(s3, bucket, layer, keep, protect[layer])
        if new is not None:
            prune_legacy(s3, bucket, protect[None])
    return build


def _get_live(s3, bucket: str) -> dict | None:
    try:
        return _get(s3, bucket, LIVE)[0]
    except Exception as e:  # the role may not read it; only matters while paused
        if _error_code(e) in ("AccessDenied", "403"):
            return None
        raise
