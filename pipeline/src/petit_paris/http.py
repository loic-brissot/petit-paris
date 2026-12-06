"""Download with an on-disk HTTP cache.

Each cached file `path` has a sidecar `path.meta.json` with the URL, ETag / Last-Modified, the
fetch date and the SHA-256 of the body. A later fetch sends a conditional request and keeps the file
on 304. `max_age` skips the request entirely while the cached copy is younger than that (used for
sources without validators, e.g. ArcGIS / Opendatasoft queries).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

USER_AGENT = "petit-paris-pipeline/0.1 (+https://github.com/loic-brissot/petit-paris)"
CHUNK = 1 << 20


@dataclass(frozen=True)
class Fetched:
    path: Path
    url: str
    fetched: str  # YYYY-MM-DD (UTC) of the last download that changed the body
    sha256: str
    size: int
    from_cache: bool


def _meta_path(path: Path) -> Path:
    return path.with_name(path.name + ".meta.json")


def read_meta(path: Path) -> dict | None:
    mp = _meta_path(path)
    if not (path.exists() and mp.exists()):
        return None
    return json.loads(mp.read_text())


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def fetch(
    url: str,
    path: Path,
    *,
    max_age: float | None = None,
    timeout: float = 120.0,
    retries: int = 3,
) -> Fetched:
    """Download `url` to `path` unless the cached copy is still valid."""
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = read_meta(path)
    if meta and meta.get("url") != url:
        meta = None
    if meta and max_age is not None and time.time() - meta["checked"] < max_age:
        return Fetched(path, url, meta["fetched"], meta["sha256"], meta["size"], True)

    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    if meta:
        if meta.get("etag"):
            headers["If-None-Match"] = meta["etag"]
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = meta["last_modified"]

    tmp = path.with_name(path.name + ".part")
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
                # Some servers (Opendatasoft) gzip even when asked for identity.
                body = resp
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    body = gzip.GzipFile(fileobj=resp)
                shutil.copyfileobj(body, out, CHUNK)
                etag, last_mod = resp.headers.get("ETag"), resp.headers.get("Last-Modified")
            break
        except urllib.error.HTTPError as e:
            if e.code == 304 and meta:
                meta["checked"] = time.time()
                _meta_path(path).write_text(json.dumps(meta, indent=1))
                return Fetched(path, url, meta["fetched"], meta["sha256"], meta["size"], True)
            if e.code < 500 or attempt == retries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == retries - 1:
                raise
        time.sleep(2**attempt * 5)

    sha = _sha256(tmp)
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    fetched = meta["fetched"] if meta and meta["sha256"] == sha else today
    os.replace(tmp, path)
    new_meta = {
        "url": url,
        "etag": etag,
        "last_modified": last_mod,
        "fetched": fetched,
        "checked": time.time(),
        "sha256": sha,
        "size": path.stat().st_size,
    }
    _meta_path(path).write_text(json.dumps(new_meta, indent=1))
    return Fetched(path, url, fetched, sha, new_meta["size"], False)
