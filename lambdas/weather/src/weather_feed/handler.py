"""Lambda petit-paris-weather (every 15 min): Open-Meteo `current` → live/weather/latest.json
(docs/formats.md §6.4)."""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from ._formats import live

USER_AGENT = "petit-paris/0.1 (+https://github.com/loic-brissot/petit-paris)"
CACHE_CONTROL = "public, max-age=30"
URL = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(
    {
        "latitude": "48.8566",
        "longitude": "2.3522",
        "current": "temperature_2m,precipitation,cloud_cover,visibility,weather_code,is_day",
        "timeformat": "unixtime",
    },
    safe=",",
)

Fetch = Callable[[str], dict[str, Any]]


def http_json(url: str, timeout: float = 10) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def run(s3: Any, bucket: str, fetch: Fetch, now: int, prefix: str = "live/weather/") -> dict:
    current = fetch(URL)["current"]
    body = live.dump_weather(now, current)  # validates against the contract
    s3.put_object(
        Bucket=bucket,
        Key=f"{prefix}latest.json",
        Body=body,
        ContentType="application/json",
        CacheControl=CACHE_CONTROL,
    )
    return {"time": current["time"], "temperature_2m": current.get("temperature_2m")}


def handler(event: Any = None, context: Any = None) -> dict:
    import boto3

    result = run(
        boto3.client("s3"),
        os.environ["BUCKET"],
        http_json,
        int(time.time()),
        os.environ.get("PREFIX", "live/weather/"),
    )
    print(json.dumps(result))
    return result
