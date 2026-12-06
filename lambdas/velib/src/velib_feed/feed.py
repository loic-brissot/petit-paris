"""Pure Vélib' feed logic (docs/formats.md §6.1-6.3): no I/O, fully unit-tested."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ._formats import live
from .l93 import wgs84_to_world

STATIONS_MAX_AGE_S = 3600  # stations.json is refreshed hourly...
UNKNOWN_RETRY_S = 300  # ...or sooner when station_status has ids it does not know yet
DIFF_MAX_GAP_S = 600  # don't diff against a snapshot older than this (would invent mass events)
STALE_MAX_S = 600  # a snapshot up to this much older than the stored one is a stale CDN copy
GLITCH_FRACTION = 0.2  # normal: ~1-5 % of stations change per minute; a feed glitch: ~all of them
GLITCH_MIN_STATIONS = 20

Row = list[Any]  # [id, code, name, x, y, capacity]


def needs_station_refresh(stations: dict | None, status: dict, now: int) -> bool:
    if stations is None:
        return True
    age = now - stations["fetched"]
    if age >= STATIONS_MAX_AGE_S:
        return True
    known = {row[0] for row in stations["stations"]}
    unknown = any(str(s["station_id"]) not in known for s in status["data"]["stations"])
    return unknown and age >= UNKNOWN_RETRY_S


def merge_stations(previous: list[Row], information: dict) -> list[live.VelibStation]:
    """Append-only merge: existing indices keep their station, new stations are appended in
    feed order, stations that left the feed stay with capacity 0."""
    fresh: dict[str, live.VelibStation] = {}
    for s in information["data"]["stations"]:
        sid = str(s["station_id"])
        x, y = wgs84_to_world(float(s["lon"]), float(s["lat"]))
        fresh[sid] = (sid, str(s["stationCode"]), str(s["name"]), x, y, int(s.get("capacity") or 0))
    out: list[live.VelibStation] = []
    seen: set[str] = set()
    for row in previous:
        sid = row[0]
        seen.add(sid)
        out.append(fresh.get(sid) or (sid, row[1], row[2], row[3], row[4], 0))
    out.extend(st for sid, st in fresh.items() if sid not in seen)
    return out


def _counts(s: dict) -> list[int]:
    types: dict[str, int] = {}
    for d in s.get("num_bikes_available_types") or []:
        types.update(d)
    return [
        int(types.get("mechanical", 0)),
        int(types.get("ebike", 0)),
        int(s.get("num_docks_available", 0)),
    ]


def snapshot(
    station_ids: list[str], status: dict
) -> tuple[int | None, list[list[int] | None], list[int | None]]:
    """`(t, s, last_reported)` in stations.json order. `t` is GBFS `last_updated`, which Vélib'
    publishes as `lastUpdatedOther`."""
    by_id = {str(s["station_id"]): s for s in status["data"]["stations"]}
    t = status.get("last_updated", status.get("lastUpdatedOther"))
    s: list[list[int] | None] = []
    reported: list[int | None] = []
    for sid in station_ids:
        st = by_id.get(sid)
        s.append(_counts(st) if st else None)
        reported.append(st.get("last_reported") if st else None)
    return (int(t) if isinstance(t, int | float) else None), s, reported


def is_stale(prev: dict | None, t: int) -> bool:
    """The GBFS CDN sometimes serves an older snapshot than the one already stored. Diffing it
    would invent a +n/-n event pair per changed station, so such a run writes nothing."""
    return prev is not None and prev["t"] - STALE_MAX_S < t < prev["t"]


def is_glitch(prev: dict | None, s: list[list[int] | None], now: int) -> bool:
    """GBFS sometimes publishes a broken snapshot for a minute (e.g. every station empty) and then
    restores it. Diffing it would invent a departure/arrival pair at almost every station. Such a
    snapshot is skipped. If it persists past DIFF_MAX_GAP_S, it is accepted without events."""
    if prev is None or now - prev["fetched"] > DIFF_MAX_GAP_S:
        return False
    pairs = [(a, b) for a, b in zip(prev["s"], s, strict=False) if a is not None and b is not None]
    changed = sum(a[0] != b[0] or a[1] != b[1] for a, b in pairs)
    return len(pairs) >= GLITCH_MIN_STATIONS and changed > GLITCH_FRACTION * len(pairs)


def diff(
    prev: dict | None,
    s: list[list[int] | None],
    reported: list[int | None],
    t: int,
    now: int,
) -> list[list[int]]:
    """History events `[t, station, dMech, dEbike]` between the previous latest.json and `s`."""
    if prev is None or now - prev["fetched"] > DIFF_MAX_GAP_S:
        return []
    events = []
    for k, (a, b) in enumerate(zip(prev["s"], s, strict=False)):
        if a is None or b is None:
            continue
        dm, de = b[0] - a[0], b[1] - a[1]
        if dm or de:
            # Vélib's last_reported often lags by tens of minutes: trust it only when it falls
            # between the two snapshots.
            lr = reported[k]
            te = lr if isinstance(lr, int) and prev["t"] < lr <= t else t
            events.append([te, k, dm, de])
    events.sort(key=lambda e: (e[0], e[1]))
    return events


def hour_key(t: int) -> str:
    return live.velib_history_path(t)


def group_by_hour(events: list[list[int]], now: int) -> dict[str, list[list[int]]]:
    """History file key → new events. The current hour is always present (rewritten each run)."""
    out: dict[str, list[list[int]]] = defaultdict(list)
    out[hour_key(now)]
    for e in events:
        out[hour_key(e[0])].append(e)
    return dict(out)


def merge_history(existing: list[list[int]], new: list[list[int]]) -> list[list[int]]:
    return sorted(existing + new, key=lambda e: (e[0], e[1]))
