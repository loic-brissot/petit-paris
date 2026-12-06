"""JSON conventions (docs/formats.md §1.4). Stdlib only: the Lambdas vendor this module."""

from __future__ import annotations

import json
import re
from typing import Any

SCHEMA = 1
DAY_TYPES = ("weekday", "saturday", "sunday_holiday")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TILE_RE = re.compile(r"^-?\d+_-?\d+$")
BUILD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}Z-[0-9a-f]{7}$")


class FormatError(ValueError):
    """A file does not match docs/formats.md."""


def dumps(obj: Any) -> bytes:
    return (
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def loads(data: bytes | str, schemas: tuple[int, ...] = (SCHEMA,)) -> dict[str, Any]:
    """Parse a top-level object and check its `schema` is one of `schemas`."""
    obj = json.loads(data)
    o = obj_(obj, "$")
    if o.get("schema") not in schemas:
        raise FormatError(f"$.schema: unsupported {o.get('schema')!r}")
    return o


def fail(path: str, msg: str) -> FormatError:
    return FormatError(f"{path}: {msg}")


def obj_(v: Any, path: str) -> dict[str, Any]:
    if not isinstance(v, dict):
        raise fail(path, "expected object")
    return v


def list_(v: Any, path: str, length: int | None = None) -> list[Any]:
    if not isinstance(v, list):
        raise fail(path, "expected array")
    if length is not None and len(v) != length:
        raise fail(path, f"expected {length} items, got {len(v)}")
    return v


def str_(v: Any, path: str, pattern: re.Pattern[str] | None = None) -> str:
    if not isinstance(v, str):
        raise fail(path, "expected string")
    if pattern is not None and not pattern.match(v):
        raise fail(path, f"bad format {v!r}")
    return v


def num(v: Any, path: str, *, nullable: bool = False, min_: float | None = None) -> float:
    if v is None and nullable:
        return v
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise fail(path, "expected number")
    if min_ is not None and v < min_:
        raise fail(path, f"expected >= {min_}")
    return v


def int_(v: Any, path: str, *, nullable: bool = False, min_: int | None = None) -> int:
    if v is None and nullable:
        return v
    if isinstance(v, bool) or not isinstance(v, int):
        raise fail(path, "expected integer")
    if min_ is not None and v < min_:
        raise fail(path, f"expected >= {min_}")
    return v


def enum(v: Any, path: str, allowed: tuple[str, ...]) -> str:
    if v not in allowed:
        raise fail(path, f"expected one of {allowed}, got {v!r}")
    return v
