"""Readers and writers for every baked and live format. The spec is docs/formats.md; the TS readers
in web/src/data/formats/ must stay byte-compatible (checked by the golden fixtures in fixtures/)."""

from ._json import FormatError

__all__ = ["FormatError"]
