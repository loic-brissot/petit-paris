"""Search index (docs/formats.md §9): `search/index.json`, and the accent fold both sides share."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Literal, NotRequired, TypedDict

from ._json import dumps, enum, fail, list_, loads, num, obj_, str_

KINDS = ("station", "velib", "landmark", "street")
SEARCH_PATH = "search/index.json"
_LIGATURES = str.maketrans({"œ": "oe", "æ": "ae", "ß": "ss"})
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def fold(s: str) -> str:
    """Search key: lowercase, ligatures split, accents dropped, anything else non-alphanumeric
    becomes one space, trimmed: `fold("Sacré-Cœur")` = `sacre coeur`."""
    s = s.lower().translate(_LIGATURES)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return _NON_ALNUM.sub(" ", s).strip()


class Entry(TypedDict):
    name: str
    kind: Literal["station", "velib", "landmark", "street"]
    x: float
    y: float
    width: NotRequired[float]
    ref: NotRequired[str]


def dump_index(entries: list[Entry]) -> bytes:
    return dumps(validate_index({"schema": 1, "entries": entries}))


def load_index(data: bytes | str) -> list[Entry]:
    return validate_index(loads(data))["entries"]


def validate_index(o: dict[str, Any]) -> dict[str, Any]:
    for k, e in enumerate(list_(o.get("entries"), "$.entries")):
        p = f"$.entries[{k}]"
        e = obj_(e, p)
        if not fold(str_(e.get("name"), f"{p}.name")):
            raise fail(f"{p}.name", "folds to an empty key")
        kind = enum(e.get("kind"), f"{p}.kind", KINDS)
        num(e.get("x"), f"{p}.x")
        num(e.get("y"), f"{p}.y")
        if "width" in e and num(e["width"], f"{p}.width") <= 0:
            raise fail(f"{p}.width", "must be > 0")
        if kind == "street":
            if "ref" in e:
                raise fail(f"{p}.ref", "streets have no ref")
        else:
            str_(e.get("ref"), f"{p}.ref")
    return o
