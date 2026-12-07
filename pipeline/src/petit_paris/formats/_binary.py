"""Shared `.bin` container (docs/formats.md §1.5): header, aligned sections, string tables."""

from __future__ import annotations

import struct
from collections.abc import Sequence

import numpy as np

from ._json import FormatError

__all__ = ["NONE_U8", "NONE_U16", "NONE_U32", "BinReader", "BinWriter", "FormatError"]

VERSION = 1
NONE_U8 = 0xFF
NONE_U16 = 0xFFFF
NONE_U32 = 0xFFFFFFFF

_DTYPES = {"u8": "<u1", "i16": "<i2", "u16": "<u2", "u32": "<u4", "i32": "<i4", "f32": "<f4"}


def _pad4(n: int) -> int:
    return (n + 3) & ~3


class BinWriter:
    def __init__(self, magic: bytes, fields: Sequence[tuple[str, int]], flags: int = 0) -> None:
        assert len(magic) == 4
        self._parts = [magic, struct.pack("<HH", VERSION, flags)]
        for kind, value in fields:
            self._parts.append(struct.pack("<I" if kind == "u32" else "<i", value))

    def array(self, dtype: str, values: object, length: int) -> None:
        arr = np.ascontiguousarray(np.asarray(values).reshape(-1), dtype=_DTYPES[dtype])
        if arr.size != length:
            raise FormatError(f"section length {arr.size}, expected {length}")
        if dtype == "f32" and not np.isfinite(arr).all():
            raise FormatError("non-finite f32")
        self._raw(arr.tobytes())

    def strings(self, strings: Sequence[str]) -> None:
        encoded = [s.encode("utf-8") for s in strings]
        if any(b"\x00" in b for b in encoded):
            raise FormatError("NUL in string")
        offsets = np.zeros(len(encoded) + 1, dtype="<u4")
        offsets[1:] = np.cumsum([len(b) for b in encoded], dtype=np.uint64)
        self._raw(struct.pack("<I", len(encoded)) + offsets.tobytes() + b"".join(encoded))

    def _raw(self, data: bytes) -> None:
        self._parts.append(data)
        self._parts.append(b"\x00" * (_pad4(len(data)) - len(data)))

    def bytes(self) -> bytes:
        return b"".join(self._parts)


class BinReader:
    """Zero-copy reader: arrays are read-only numpy views on the input buffer. `known_flags` are the
    flag bits the format defines; any other bit is rejected."""

    def __init__(
        self,
        data: bytes | bytearray | memoryview,
        magic: bytes,
        n_fields: int,
        known_flags: int = 0,
    ) -> None:
        self._buf = memoryview(data).cast("B")
        header_len = 8 + 4 * n_fields
        if len(self._buf) < header_len:
            raise FormatError("truncated header")
        if bytes(self._buf[:4]) != magic:
            raise FormatError(f"bad magic {bytes(self._buf[:4])!r}, expected {magic!r}")
        version, flags = struct.unpack_from("<HH", self._buf, 4)
        if version != VERSION:
            raise FormatError(f"unsupported version {version}")
        if flags & ~known_flags:
            raise FormatError(f"unsupported flags {flags}")
        self.flags = flags
        self._pos = header_len

    def u32(self, index: int) -> int:
        return struct.unpack_from("<I", self._buf, 8 + 4 * index)[0]

    def i32(self, index: int) -> int:
        return struct.unpack_from("<i", self._buf, 8 + 4 * index)[0]

    def array(self, dtype: str, length: int) -> np.ndarray:
        dt = np.dtype(_DTYPES[dtype])
        nbytes = dt.itemsize * length
        self._need(nbytes)
        arr = np.frombuffer(self._buf, dtype=dt, count=length, offset=self._pos)
        self._pos += _pad4(nbytes)
        return arr

    def offsets(self, n: int, total: int) -> np.ndarray:
        off = self.array("u32", n + 1)
        if off[0] != 0 or off[-1] != total or (np.diff(off.astype(np.int64)) < 0).any():
            raise FormatError("bad ragged offsets")
        return off

    def strings(self) -> list[str]:
        self._need(4)
        (n,) = struct.unpack_from("<I", self._buf, self._pos)
        self._pos += 4
        off = self.array("u32", n + 1)
        if off[0] != 0 or (np.diff(off.astype(np.int64)) < 0).any():
            raise FormatError("bad string offsets")
        size = int(off[-1])
        self._need(size)
        raw = bytes(self._buf[self._pos : self._pos + size])
        self._pos += _pad4(size)
        return [raw[off[k] : off[k + 1]].decode("utf-8") for k in range(n)]

    def end(self) -> None:
        if self._pos != len(self._buf):
            raise FormatError(f"file length {len(self._buf)}, expected {self._pos}")

    def _need(self, nbytes: int) -> None:
        if self._pos + nbytes > len(self._buf):
            raise FormatError("truncated section")
