"""Lambda petit-paris-velib (every minute): GBFS → live/velib/{stations,latest}.json + history."""

from __future__ import annotations

import gzip
import json
import os
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from . import feed
from ._formats import live

GBFS = "https://velib-metropole-opendata.smovengo.cloud/opendata/Velib_Metropole"
# Vélib' answers HTTP 403 to Python's default User-Agent.
USER_AGENT = "petit-paris/0.1 (+https://github.com/loic-brissot/petit-paris)"
CACHE_CONTROL = "public, max-age=30"

Fetch = Callable[[str], dict[str, Any]]


def http_json(url: str, timeout: float = 10) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


class Store:
    """The few S3 calls the feed needs, on one bucket."""

    def __init__(self, s3: Any, bucket: str) -> None:
        self.s3, self.bucket = s3, bucket

    def get(self, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None

    def put(self, key: str, body: bytes) -> None:
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            CacheControl=CACHE_CONTROL,
        )


def run(store: Store, fetch: Fetch, now: int, prefix: str = "live/velib/") -> dict[str, Any]:
    status = fetch(f"{GBFS}/station_status.json")

    raw = store.get(f"{prefix}stations.json")
    stations = live.load_velib_stations(raw) if raw else None
    if feed.needs_station_refresh(stations, status, now):
        info = fetch(f"{GBFS}/station_information.json")
        rows = feed.merge_stations(stations["stations"] if stations else [], info)
        store.put(f"{prefix}stations.json", live.dump_velib_stations(now, rows))
        ids = [r[0] for r in rows]
        refreshed = True
    else:
        assert stations is not None
        ids = [r[0] for r in stations["stations"]]
        refreshed = False

    t, s, reported = feed.snapshot(ids, status)
    t = t or now

    raw = store.get(f"{prefix}latest.json")
    prev = live.load_velib_latest(raw) if raw else None
    if feed.is_stale(prev, t):
        return {"t": t, "stations": len(ids), "stale": True, "stationsRefreshed": refreshed}
    if feed.is_glitch(prev, s, now):
        return {"t": t, "stations": len(ids), "glitch": True, "stationsRefreshed": refreshed}
    events = feed.diff(prev, s, reported, t, now)

    # History before latest: if a write fails, the next run diffs against the old latest again.
    for path, new in feed.group_by_hour(events, now).items():
        key = prefix + path.removeprefix("live/velib/")
        raw = store.get(key)
        old = live.load_velib_history(raw)["e"] if raw else []
        store.put(key, live.dump_velib_history(now, feed.merge_history(old, new)))

    store.put(f"{prefix}latest.json", live.dump_velib_latest(t, now, s))
    return {
        "t": t,
        "stations": len(ids),
        "present": sum(x is not None for x in s),
        "events": len(events),
        "stationsRefreshed": refreshed,
    }


def handler(event: Any = None, context: Any = None) -> dict[str, Any]:
    import boto3

    store = Store(boto3.client("s3"), os.environ["BUCKET"])
    result = run(store, http_json, int(time.time()), os.environ.get("PREFIX", "live/velib/"))
    print(json.dumps(result))
    return result
