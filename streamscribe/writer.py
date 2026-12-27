"""Accumulates wire bytes (WIRE-SPEC sections 2-5). All multi-byte writes
take an explicit endianness; lengths are byte counts for strings/blobs
and element counts for collections."""

import math
import struct
from datetime import datetime

from .crc32 import crc32 as _crc32
from .crc32 import crc32c as _crc32c
from .decimal import decimal_to_bits
from .errors import ScribeFormatError
from .float16 import float16_to_bits
from .guid import guid_to_bytes
from .primitives import _datetime_to_ms, _ticks_from_datetime
from .types import HOST_ENDIAN


def _check_int(value, minimum, maximum, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScribeFormatError(f"{label} value {value!r} is out of range ({minimum}..{maximum}).")
    if isinstance(value, float):
        if not value.is_integer():
            raise ScribeFormatError(f"{label} value {value!r} is out of range ({minimum}..{maximum}).")
        value = int(value)
    if value < minimum or value > maximum:
        raise ScribeFormatError(f"{label} value {value} is out of range ({minimum}..{maximum}).")
    return value


def _to_bigint(value, label):
    if isinstance(value, bool):
        raise ScribeFormatError(f"{label} value {value!r} is not an integer.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ScribeFormatError(f"{label} value {value!r} is not an integer.")


def _is_little(endian):
    return endian == "little"


def _fmt(endian, kind):
    return ("<" if _is_little(endian) else ">") + kind


class WireWriter:
    """Append-only wire writer (the .NET ``IWriteContext`` analogue)."""

    def __init__(self):
        self._chunks = []
        self._total_length = 0

    @property
    def length(self):
        """Total bytes written so far."""
        return self._total_length

    def bytes_so_far(self):
        """All bytes written so far (a copy). Used by checksumming converters."""
        return self.to_bytes()

    def to_bytes(self):
        """The accumulated bytes (a fresh copy)."""
        return b"".join(self._chunks)

    def _push(self, data):
        data = bytes(data)
        if data:
            self._chunks.append(data)
            self._total_length += len(data)

    def write_bytes(self, data):
        """Write raw bytes."""
        self._push(bytes(data))

    def write_span(self, data):
        """Alias for :meth:`write_bytes` (the ``WriteSpan`` extension in .NET)."""
        self.write_bytes(data)

    def fill_with(self, value):
        """Replaces every byte written so far with ``value`` (length unchanged).
        The append-only analogue of .NET's ``FillWith``."""
        value = _check_int(value, 0, 0xFF, "byte")
        if self._total_length == 0:
            return
        self._chunks = [bytes([value]) * self._total_length]

    def write_fixed_bytes(self, data, fixed_length):
        """Writes raw bytes zero-padded (or truncated) to exactly ``fixed_length``."""
        src = bytes(data)
        count = min(len(src), fixed_length)
        if count > 0:
            self._push(src[:count])
        for _ in range(count, fixed_length):
            self.write_uint8(0)

    def write_padding(self, count, fill=0):
        """Writes ``count`` copies of ``fill`` (0 by default): reserved/padding fields."""
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ScribeFormatError(f"Padding count must be >= 0, got {count}.")
        fill = _check_int(fill, 0, 0xFF, "byte")
        if count:
            self._push(bytes([fill]) * count)

    def write_uint8(self, value):
        """Write an unsigned 8-bit integer (byte)."""
        self._push(bytes([_check_int(value, 0, 0xFF, "byte")]))

    def write_int8(self, value):
        """Signed byte (sbyte), stored as its two's-complement byte."""
        value = _check_int(value, -0x80, 0x7F, "sbyte")
        self._push(bytes([value & 0xFF]))

    def write_boolean(self, value):
        """Write a boolean."""
        self.write_uint8(1 if value else 0)

    def write_int16(self, value, endian="little"):
        """Write a signed 16-bit integer."""
        value = _check_int(value, -0x8000, 0x7FFF, "int16")
        self._push(struct.pack(_fmt(endian, "h"), value))

    def write_uint16(self, value, endian="little"):
        """Write an unsigned 16-bit integer."""
        value = _check_int(value, 0, 0xFFFF, "uint16")
        self._push(struct.pack(_fmt(endian, "H"), value))

    def write_char_code_unit(self, value, endian="little"):
        """Write a UTF-16 code unit (char)."""
        self.write_uint16(value & 0xFFFF, endian)

    def write_int32(self, value, endian="little"):
        """Write a signed 32-bit integer."""
        value = _check_int(value, -0x80000000, 0x7FFFFFFF, "int32")
        self._push(struct.pack(_fmt(endian, "i"), value))

    def write_uint32(self, value, endian="little"):
        """Write an unsigned 32-bit integer."""
        value = _check_int(value, 0, 0xFFFFFFFF, "uint32")
        self._push(struct.pack(_fmt(endian, "I"), value))

    def write_int64(self, value, endian="little"):
        """Write a signed 64-bit integer."""
        v = _to_bigint(value, "int64")
        if v < -(1 << 63) or v > (1 << 63) - 1:
            raise ScribeFormatError(f"int64 value {v} is out of range.")
        self._push(v.to_bytes(8, "little" if _is_little(endian) else "big", signed=True))

    def write_uint64(self, value, endian="little"):
        """Write an unsigned 64-bit integer."""
        v = _to_bigint(value, "uint64")
        if v < 0 or v > (1 << 64) - 1:
            raise ScribeFormatError(f"uint64 value {v} is out of range.")
        self._push(v.to_bytes(8, "little" if _is_little(endian) else "big"))

    def write_single(self, value, endian="little"):
        """Write a 32-bit float.

        Overflow (a finite double too large for float32) saturates to
        +/-Infinity, matching IEEE cast semantics in the .NET/TS ports;
        ``struct.pack`` would otherwise raise ``OverflowError``.
        """
        v = float(value)
        fmt = _fmt(endian, "f")
        try:
            packed = struct.pack(fmt, v)
        except OverflowError:
            packed = struct.pack(fmt, math.copysign(math.inf, v))
        self._push(packed)

    def write_double(self, value, endian="little"):
        """Write a 64-bit float."""
        self._push(struct.pack(_fmt(endian, "d"), float(value)))

    def write_float16(self, value, endian="little"):
        """Write a half-precision float."""
        self.write_uint16(float16_to_bits(float(value)), endian)

    def write_half(self, value, endian="little"):
        """Alias for :meth:`write_float16` (the .NET ``WriteHalf`` extension)."""
        self.write_float16(value, endian)

    def write_uint24(self, value, endian="little"):
        """Write an unsigned 24-bit integer."""
        value = _check_int(value, 0, 0xFFFFFF, "uint24")
        raw = value.to_bytes(3, "little" if _is_little(endian) else "big")
        self._push(raw)

    def write_int24(self, value, endian="little"):
        """Write a signed 24-bit integer."""
        value = _check_int(value, -0x800000, 0x7FFFFF, "int24")
        self.write_uint24(value & 0xFFFFFF, endian)

    def write_uint48(self, value, endian="little"):
        """Write an unsigned 48-bit integer."""
        v = _to_bigint(value, "uint48")
        if v < 0 or v > (1 << 48) - 1:
            raise ScribeFormatError(f"uint48 value {v} is out of range.")
        self._push(v.to_bytes(6, "little" if _is_little(endian) else "big"))

    def write_int48(self, value, endian="little"):
        """Write a signed 48-bit integer."""
        v = _to_bigint(value, "int48")
        if v < -(1 << 47) or v > (1 << 47) - 1:
            raise ScribeFormatError(f"int48 value {v} is out of range.")
        self.write_uint48(v & ((1 << 48) - 1), endian)

    def write_var_uint32(self, value):
        """Unsigned LEB128 (ScribeFormat.VarUInt32 and VarUInt32 length prefixes)."""
        v = _check_int(value, 0, 0xFFFFFFFF, "varuint32") if not isinstance(value, int) or isinstance(value, bool) else (value & 0xFFFFFFFF)
        out = bytearray()
        while v >= 0x80:
            out.append((v & 0x7F) | 0x80)
            v >>= 7
        out.append(v)
        self._push(bytes(out))

    def write_var_int32(self, value):
        """ZigZag + unsigned LEB128 (ScribeFormat.VarInt32)."""
        value = _check_int(value, -0x80000000, 0x7FFFFFFF, "varint32")
        self.write_var_uint32(((value << 1) ^ (value >> 31)) & 0xFFFFFFFF)

    def write_seven_bit_encoded_int(self, value):
        """7-bit encoded int, BinaryWriter-compatible (ScribeFormat.SevenBit)."""
        self.write_var_uint32(value & 0xFFFFFFFF if isinstance(value, int) and not isinstance(value, bool) else _check_int(value, -0x80000000, 0xFFFFFFFF, "seven-bit"))

    def write_length_prefix(self, count, prefix, endian="little"):
        """Write a length prefix."""
        if prefix == "none":
            return
        if prefix == "varUInt32":
            self.write_var_uint32(count)
            return
        if prefix == "u8":
            self.write_uint8(_check_int(count, 0, 0xFF, "length (u8 prefix)"))
            return
        if prefix == "u16":
            self.write_uint16(_check_int(count, 0, 0xFFFF, "length (u16 prefix)"), endian)
            return
        if prefix == "u32":
            self.write_uint32(count, endian)
            return
        raise ScribeFormatError(f"Unknown length prefix '{prefix}'.")

    def write_guid(self, guid):
        """Write a GUID."""
        self._push(guid_to_bytes(guid))

    def write_decimal(self, value, endian="little"):
        """Write a decimal value."""
        for word in decimal_to_bits(value):
            self.write_int32(word, endian)

    def write_date_time(self, value, endian="little"):
        """Unix milliseconds as int64 (WIRE-SPEC section 2, DateTime).
        Accepts a ``datetime`` (naive treated as UTC) or a Unix-ms number."""
        ms = _datetime_to_ms(value)
        if ms is None:
            raise ScribeFormatError(f"datetime expects a datetime (or Unix-ms number), got {value!r}.")
        self.write_int64(int(ms), endian)

    def write_date_time_utc(self, value, endian="little"):
        """Alias for :meth:`write_date_time` (the .NET ``WriteDateTimeUtc`` extension)."""
        self.write_date_time(value, endian)

    def write_time_span(self, ticks, endian="little"):
        """TimeSpan ticks as int64."""
        self.write_int64(ticks, endian)

    def write_date_time_offset(self, value, endian="little"):
        """UTC ticks (int64) + offset minutes (int16), WIRE-SPEC section 2.
        Accepts a ``ScribeDateTimeOffset``, a ``{"ticks":…, "offset_minutes":…}`` dict,
        a ``(ticks, offset_minutes)`` tuple, or an aware ``datetime``."""
        if isinstance(value, datetime):
            ticks, offset_minutes = _ticks_from_datetime(value)
        elif isinstance(value, dict):
            ticks = value.get("ticks", value.get("Ticks"))
            offset_minutes = value.get("offset_minutes", value.get("offsetMinutes", value.get("OffsetMinutes")))
        elif isinstance(value, (tuple, list)) and len(value) == 2:
            ticks, offset_minutes = value
        else:
            ticks = getattr(value, "ticks", None)
            offset_minutes = getattr(value, "offset_minutes", None)
            if offset_minutes is None:
                offset_minutes = getattr(value, "offsetMinutes", None)
        if ticks is None or offset_minutes is None:
            raise ScribeFormatError("datetimeoffset expects {ticks, offsetMinutes}.")
        self.write_int64(ticks, endian)
        self.write_int16(offset_minutes, endian)

    # ---------------------------------------------------------------------
    # Direct-operation helpers (mirrors of the .NET ScribeExtensions surface).
    # ---------------------------------------------------------------------

    def _write_string_prefixed(self, text, prefix, endian):
        payload = text.encode("utf-8", "surrogatepass")
        if prefix == "u8" and len(payload) > 0xFF:
            raise ScribeFormatError(f"UTF-8 payload is {len(payload)} bytes, exceeds U8 max 255.")
        if prefix == "u16" and len(payload) > 0xFFFF:
            raise ScribeFormatError(f"UTF-8 payload is {len(payload)} bytes, exceeds U16 max.")
        self.write_length_prefix(len(payload), prefix, endian)
        self._push(payload)

    def write_string_u8(self, value):
        """Writes a UTF-8 string with a 1-byte length prefix (payload must fit in 255 bytes)."""
        self._write_string_prefixed(value, "u8", "little")

    def write_string_u16(self, value, endian="little"):
        """Writes a UTF-8 string with a 2-byte length prefix in ``endian``."""
        self._write_string_prefixed(value, "u16", endian)

    def write_string_u32(self, value, endian="little"):
        """Writes a UTF-8 string with a 4-byte length prefix in ``endian``."""
        self._write_string_prefixed(value, "u32", endian)

    def write_int16_big_endian(self, value):
        """Write a signed 16-bit integer in big-endian byte order."""
        self.write_int16(value, "big")

    def write_int16_little_endian(self, value):
        """Write a signed 16-bit integer in little-endian byte order."""
        self.write_int16(value, "little")

    def write_uint16_big_endian(self, value):
        """Write an unsigned 16-bit integer in big-endian byte order."""
        self.write_uint16(value, "big")

    def write_uint16_little_endian(self, value):
        """Write an unsigned 16-bit integer in little-endian byte order."""
        self.write_uint16(value, "little")

    def write_int32_big_endian(self, value):
        """Write a signed 32-bit integer in big-endian byte order."""
        self.write_int32(value, "big")

    def write_int32_little_endian(self, value):
        """Write a signed 32-bit integer in little-endian byte order."""
        self.write_int32(value, "little")

    def write_uint32_big_endian(self, value):
        """Write an unsigned 32-bit integer in big-endian byte order."""
        self.write_uint32(value, "big")

    def write_uint32_little_endian(self, value):
        """Write an unsigned 32-bit integer in little-endian byte order."""
        self.write_uint32(value, "little")

    def write_int64_big_endian(self, value):
        """Write a signed 64-bit integer in big-endian byte order."""
        self.write_int64(value, "big")

    def write_int64_little_endian(self, value):
        """Write a signed 64-bit integer in little-endian byte order."""
        self.write_int64(value, "little")

    def write_uint64_big_endian(self, value):
        """Write an unsigned 64-bit integer in big-endian byte order."""
        self.write_uint64(value, "big")

    def write_uint64_little_endian(self, value):
        """Write an unsigned 64-bit integer in little-endian byte order."""
        self.write_uint64(value, "little")

    def write_single_big_endian(self, value):
        """Write a 32-bit float in big-endian byte order."""
        self.write_single(value, "big")

    def write_single_little_endian(self, value):
        """Write a 32-bit float in little-endian byte order."""
        self.write_single(value, "little")

    def write_double_big_endian(self, value):
        """Write a 64-bit float in big-endian byte order."""
        self.write_double(value, "big")

    def write_double_little_endian(self, value):
        """Write a 64-bit float in little-endian byte order."""
        self.write_double(value, "little")

    def write_int16_native(self, value):
        """Write a signed 16-bit integer in host byte order."""
        self.write_int16(value, HOST_ENDIAN)

    def write_uint16_native(self, value):
        """Write an unsigned 16-bit integer in host byte order."""
        self.write_uint16(value, HOST_ENDIAN)

    def write_int32_native(self, value):
        """Write a signed 32-bit integer in host byte order."""
        self.write_int32(value, HOST_ENDIAN)

    def write_uint32_native(self, value):
        """Write an unsigned 32-bit integer in host byte order."""
        self.write_uint32(value, HOST_ENDIAN)

    def write_int64_native(self, value):
        """Write a signed 64-bit integer in host byte order."""
        self.write_int64(value, HOST_ENDIAN)

    def write_uint64_native(self, value):
        """Write an unsigned 64-bit integer in host byte order."""
        self.write_uint64(value, HOST_ENDIAN)

    def write_single_native(self, value):
        """Write a 32-bit float in host byte order."""
        self.write_single(value, HOST_ENDIAN)

    def write_double_native(self, value):
        """Write a 64-bit float in host byte order."""
        self.write_double(value, HOST_ENDIAN)

    def crc32(self):
        """IEEE CRC-32 of everything written so far (the .NET ``Crc32()`` stream extension)."""
        return _crc32(self.to_bytes())

    def crc32_c(self):
        """CRC-32C (Castagnoli) of everything written so far (the .NET ``Crc32C()`` extension)."""
        return _crc32c(self.to_bytes())

    # TS/.NET spelling alias.
    crc32C = crc32_c

    def __iter__(self):
        """Iterates over a snapshot of the bytes written so far."""
        return iter(self.to_bytes())
