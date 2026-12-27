"""Sequential reader over a byte array with bounds tracking and length caps
(WIRE-SPEC sections 2-5, 12). Truncated input throws ScribeTruncatedInputError;
malformed framing throws ScribeFormatError."""

import struct
from datetime import timedelta

from .crc32 import crc32 as _crc32
from .crc32 import crc32c as _crc32c
from .decimal import decimal_from_bits
from .errors import (
    DEFAULT_MAX_ARRAY_LENGTH,
    PointerOverflowError,
    ScribeFormatError,
    ScribeTruncatedInputError,
)
from .float16 import float16_from_bits
from .guid import guid_from_bytes, guid_to_uuid
from .primitives import ScribeDateTimeOffset, EPOCH
from .text import decode_text
from .types import HOST_ENDIAN


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


class WireReader:
    """Sequential reader (the .NET ``IReadContext`` analogue)."""

    def __init__(self, data, max_array_length=DEFAULT_MAX_ARRAY_LENGTH):
        if isinstance(data, (bytes, bytearray, memoryview)):
            self._bytes = bytes(data)
        else:
            self._bytes = bytes(data)
        self._pos = 0
        self._max_array_length = max_array_length

    @property
    def length(self):
        """Total bytes in the underlying buffer."""
        return len(self._bytes)

    @property
    def position(self):
        """Current read cursor position."""
        return self._pos

    @position.setter
    def position(self, value):
        """Current read cursor position."""
        self.move_to(value)

    @property
    def remaining(self):
        """Bytes remaining from the cursor to the end."""
        return len(self._bytes) - self._pos

    @property
    def at_end(self):
        """Whether the read cursor has reached the end."""
        return self._pos >= len(self._bytes)

    def bytes_so_far(self):
        """Bytes consumed so far (a copy). Used by checksumming converters."""
        return self._bytes[:self._pos]

    def _need(self, count):
        if count < 0 or self._pos + count > len(self._bytes):
            raise ScribeTruncatedInputError(
                f"Truncated input: wanted {count} byte(s) at offset {self._pos} (length {len(self._bytes)})."
            )

    def skip(self, count):
        """Advance the cursor by the given number of bytes, raising `ScribeTruncatedInputError` past the end."""
        self._need(count)
        self._pos += count

    def move_to(self, position):
        """Moves the cursor to an absolute position (0..length). Throws PointerOverflowError outside."""
        if not _is_int(position) or position < 0 or position > len(self._bytes):
            raise PointerOverflowError(
                f"Value of {self._pos} has to be contained within the range of 0..{len(self._bytes)}."
            )
        self._pos = position

    def move_by(self, offset):
        """Moves the cursor by a signed offset. Throws PointerOverflowError if the target leaves 0..length."""
        if not _is_int(offset):
            raise PointerOverflowError(
                f"Value of {self._pos} has to be contained within the range of 0..{len(self._bytes)}."
            )
        self.move_to(self._pos + offset)

    def skip_bytes(self, count):
        """Skips ``count`` bytes ahead (fluent name for forward skip/move_by)."""
        if not _is_int(count) or count < 0:
            raise ScribeFormatError(f"Cannot skip a negative number of bytes ({count}).")
        self.skip(count)

    def align_read(self, alignment):
        """Advances to the next ``alignment`` boundary; returns the number of bytes skipped."""
        if not _is_int(alignment) or alignment <= 0:
            raise ScribeFormatError(f"Alignment must be > 0, got {alignment}.")
        skipped = (alignment - (self._pos % alignment)) % alignment
        if skipped > 0:
            self.skip(skipped)
        return skipped

    def read_bytes_exact(self, count):
        """Reads exactly ``count`` bytes (a copy)."""
        self._need(count)
        out = self._bytes[self._pos:self._pos + count]
        self._pos += count
        return out

    def read_bytes(self, count):
        """Reads exactly ``count`` bytes (a copy) — the ``ReadBytes`` name from .NET.
        Throws ScribeTruncatedInputError when fewer than ``count`` bytes remain, without
        advancing the cursor."""
        if not _is_int(count) or count < 0:
            raise ScribeFormatError(f"Amount must be >= 0, got {count}.")
        return self.read_bytes_exact(count)

    def read_bytes_memory(self, count):
        """Reads exactly ``count`` bytes; the cursor advances. (Python ``bytes`` are
        immutable, so this is a slice rather than a zero-copy view.)"""
        if not _is_int(count) or count < 0:
            raise ScribeFormatError(f"Amount must be >= 0, got {count}.")
        return self.read_bytes_exact(count)

    def try_read_uint8(self):
        """Reads one byte, or returns None at end of input (never throws for short input)."""
        if self.remaining < 1:
            return None
        return self.read_uint8()

    def try_read_bytes(self, count):
        """Reads exactly ``count`` bytes, or returns None when fewer remain. The cursor
        does not move on failure (atomic)."""
        if not _is_int(count) or count < 0:
            raise ScribeFormatError(f"Amount must be >= 0, got {count}.")
        if count > self.remaining:
            return None
        return self.read_bytes_exact(count)

    def read_into(self, destination):
        """Copies up to ``len(destination)`` bytes into ``destination`` (a writable
        buffer) and returns the count copied (0 at end of input)."""
        count = min(len(destination), self.remaining)
        if count > 0:
            destination[:count] = self._bytes[self._pos:self._pos + count]
            self._pos += count
        return count

    def read_exactly(self, destination):
        """Fills ``destination`` completely or throws ScribeTruncatedInputError."""
        read = self.read_into(destination)
        if read < len(destination):
            raise ScribeTruncatedInputError(
                f"Cannot read {len(destination)} bytes at position {self._pos} (got {read})."
            )

    def byte_at(self, index):
        """Byte at an absolute index (the stream indexer in .NET)."""
        if not _is_int(index) or index < 0 or index >= len(self._bytes):
            raise ScribeTruncatedInputError(f"Index {index} is outside the stream (length {len(self._bytes)}).")
        return self._bytes[index]

    def to_bytes(self):
        """A copy of all bytes in the stream, regardless of cursor position."""
        return bytes(self._bytes)

    def crc32(self):
        """IEEE CRC-32 over all bytes in the stream (the .NET ``Crc32()`` extension)."""
        return _crc32(self._bytes)

    def crc32_c(self):
        """CRC-32C (Castagnoli) over all bytes in the stream (the .NET ``Crc32C()`` extension)."""
        return _crc32c(self._bytes)

    crc32C = crc32_c

    def __iter__(self):
        """Iterates over all bytes in the stream, from index 0."""
        return iter(self._bytes)

    def read_fixed_bytes(self, count):
        """Read exactly `count` bytes."""
        return self.read_bytes_exact(count)

    def _unpack(self, fmt, size, endian):
        self._need(size)
        value = struct.unpack_from(("<" if endian == "little" else ">") + fmt, self._bytes, self._pos)[0]
        self._pos += size
        return value

    def read_uint8(self):
        """Read an unsigned 8-bit integer (byte)."""
        self._need(1)
        value = self._bytes[self._pos]
        self._pos += 1
        return value

    def read_int8(self):
        """Signed byte (sbyte)."""
        b = self.read_uint8()
        return b if b < 0x80 else b - 0x100

    def read_boolean(self):
        """Read a boolean."""
        return self.read_uint8() != 0

    def read_int16(self, endian="little"):
        """Read a signed 16-bit integer."""
        return self._unpack("h", 2, endian)

    def read_uint16(self, endian="little"):
        """Read an unsigned 16-bit integer."""
        return self._unpack("H", 2, endian)

    def read_char_code_unit(self, endian="little"):
        """Read a UTF-16 code unit (char)."""
        return self.read_uint16(endian)

    def read_int32(self, endian="little"):
        """Read a signed 32-bit integer."""
        return self._unpack("i", 4, endian)

    def read_uint32(self, endian="little"):
        """Read an unsigned 32-bit integer."""
        return self._unpack("I", 4, endian)

    def read_int64(self, endian="little"):
        """Read a signed 64-bit integer."""
        self._need(8)
        value = int.from_bytes(self._bytes[self._pos:self._pos + 8], "little" if endian == "little" else "big", signed=True)
        self._pos += 8
        return value

    def read_uint64(self, endian="little"):
        """Read an unsigned 64-bit integer."""
        self._need(8)
        value = int.from_bytes(self._bytes[self._pos:self._pos + 8], "little" if endian == "little" else "big")
        self._pos += 8
        return value

    def read_single(self, endian="little"):
        """Read a 32-bit float."""
        return self._unpack("f", 4, endian)

    def read_double(self, endian="little"):
        """Read a 64-bit float."""
        return self._unpack("d", 8, endian)

    def read_float16(self, endian="little"):
        """Read a half-precision float."""
        return float16_from_bits(self.read_uint16(endian))

    def read_half(self, endian="little"):
        """Alias for :meth:`read_float16` (the .NET ``ReadHalf`` extension)."""
        return self.read_float16(endian)

    def read_uint24(self, endian="little"):
        """Read an unsigned 24-bit integer."""
        self._need(3)
        raw = self._bytes[self._pos:self._pos + 3]
        self._pos += 3
        return int.from_bytes(raw, "little" if endian == "little" else "big")

    def read_int24(self, endian="little"):
        """Read a signed 24-bit integer."""
        v = self.read_uint24(endian)
        return v - 0x1000000 if v & 0x800000 else v

    def read_uint48(self, endian="little"):
        """Read an unsigned 48-bit integer."""
        self._need(6)
        raw = self._bytes[self._pos:self._pos + 6]
        self._pos += 6
        return int.from_bytes(raw, "little" if endian == "little" else "big")

    def read_int48(self, endian="little"):
        """Read a signed 48-bit integer."""
        v = self.read_uint48(endian)
        return v - 2 ** 48 if v >= 2 ** 47 else v

    def read_var_uint32(self):
        """Unsigned LEB128, at most 5 bytes (ScribeFormat.VarUInt32)."""
        result = 0
        shift = 0
        while True:
            byte = self.read_uint8()
            result |= (byte & 0x7F) << shift
            if (byte & 0x80) == 0:
                return result & 0xFFFFFFFF
            shift += 7
            if shift > 28:
                raise ScribeFormatError("Malformed VarUInt32: more than 5 bytes.")

    def read_var_int32(self):
        """ZigZag + unsigned LEB128 (ScribeFormat.VarInt32)."""
        v = self.read_var_uint32()
        return (v >> 1) ^ -(v & 1)

    def read_seven_bit_encoded_int(self):
        """7-bit encoded int, BinaryReader-compatible (ScribeFormat.SevenBit)."""
        result = 0
        shift = 0
        for _ in range(5):
            byte = self.read_uint8()
            result |= (byte & 0x7F) << shift
            if (byte & 0x80) == 0:
                result &= 0xFFFFFFFF
                return result - 0x100000000 if result >= 0x80000000 else result
            shift += 7
        raise ScribeFormatError("Malformed 7-bit encoded int: more than 5 bytes.")

    def read_length_prefix(self, prefix, endian="little"):
        """Reads a length/count prefix and enforces the MaxArrayLength cap."""
        if prefix == "varUInt32":
            count = self.read_var_uint32()
        elif prefix == "u8":
            count = self.read_uint8()
        elif prefix == "u16":
            count = self.read_uint16(endian)
        elif prefix == "u32":
            count = self.read_uint32(endian)
        elif prefix == "none":
            raise ScribeFormatError("LengthPrefix.None carries no length on the wire.")
        else:
            raise ScribeFormatError(f"Unknown length prefix '{prefix}'.")
        if count > self._max_array_length:
            raise ScribeFormatError(
                f"Length {count} exceeds the maximum of {self._max_array_length} (MaxArrayLength)."
            )
        return count

    def check_length(self, count):
        """Enforces the MaxArrayLength cap on a count that came from elsewhere (CountFrom / fixed)."""
        if not _is_int(count) or count < 0 or count > self._max_array_length:
            shown = count
            raise ScribeFormatError(
                f"Length {shown} exceeds the maximum of {self._max_array_length} (MaxArrayLength)."
            )
        return count

    def read_guid(self):
        """Reads a .NET-layout guid as ``uuid.UUID``."""
        return guid_to_uuid(guid_from_bytes(self.read_bytes_exact(16)))

    def read_decimal(self, endian="little"):
        """Read a decimal value."""
        words = [self.read_int32(endian) for _ in range(4)]
        return decimal_from_bits(words)

    def read_date_time(self, endian="little"):
        """Unix milliseconds as a timezone-aware UTC ``datetime`` (WIRE-SPEC section 2, DateTime).

        Milliseconds outside the representable DateTime range
        (0001-01-01T00:00:00Z .. 9999-12-31T23:59:59.999Z, the range every
        port can represent) throw :class:`ScribeFormatError` instead of
        leaking a bare ``OverflowError`` from the datetime arithmetic.
        """
        ms = self.read_int64(endian)
        if ms < -62_135_596_800_000 or ms > 253_402_300_799_999:
            raise ScribeFormatError(
                f"datetime milliseconds {ms} are out of the supported range "
                "(0001-01-01 to 9999-12-31 UTC)."
            )
        return EPOCH + timedelta(milliseconds=ms)

    def read_date_time_utc(self, endian="little"):
        """Alias for :meth:`read_date_time` (the .NET ``ReadDateTimeUtc`` extension)."""
        return self.read_date_time(endian)

    def read_time_span(self, endian="little"):
        """TimeSpan ticks."""
        return self.read_int64(endian)

    def read_date_time_offset(self, endian="little"):
        """Read a datetime-offset value."""
        ticks = self.read_int64(endian)
        offset_minutes = self.read_int16(endian)
        return ScribeDateTimeOffset(ticks, offset_minutes)

    # ---------------------------------------------------------------------
    # Direct-operation helpers (mirrors of the .NET ScribeExtensions surface).
    # ---------------------------------------------------------------------

    def read_string_u8(self):
        """Reads a UTF-8 string with a 1-byte length prefix (pair of write_string_u8)."""
        length = self.read_uint8()
        return "" if length == 0 else decode_text(self.read_bytes_exact(length), "utf8", "little")

    def read_string_u16(self, endian="little"):
        """Reads a UTF-8 string with a 2-byte length prefix in ``endian``."""
        length = self.read_uint16(endian)
        return "" if length == 0 else decode_text(self.read_bytes_exact(length), "utf8", endian)

    def read_string_u32(self, endian="little"):
        """Reads a UTF-8 string with a 4-byte length prefix in ``endian``."""
        length = self.read_uint32(endian)
        if length > 0x7FFFFFFF:
            raise ScribeFormatError(f"String payload {length} exceeds max.")
        return "" if length == 0 else decode_text(self.read_bytes_exact(length), "utf8", endian)

    def read_int16_big_endian(self):
        """Read a signed 16-bit integer in big-endian byte order."""
        return self.read_int16("big")

    def read_int16_little_endian(self):
        """Read a signed 16-bit integer in little-endian byte order."""
        return self.read_int16("little")

    def read_uint16_big_endian(self):
        """Read an unsigned 16-bit integer in big-endian byte order."""
        return self.read_uint16("big")

    def read_uint16_little_endian(self):
        """Read an unsigned 16-bit integer in little-endian byte order."""
        return self.read_uint16("little")

    def read_int32_big_endian(self):
        """Read a signed 32-bit integer in big-endian byte order."""
        return self.read_int32("big")

    def read_int32_little_endian(self):
        """Read a signed 32-bit integer in little-endian byte order."""
        return self.read_int32("little")

    def read_uint32_big_endian(self):
        """Read an unsigned 32-bit integer in big-endian byte order."""
        return self.read_uint32("big")

    def read_uint32_little_endian(self):
        """Read an unsigned 32-bit integer in little-endian byte order."""
        return self.read_uint32("little")

    def read_int64_big_endian(self):
        """Read a signed 64-bit integer in big-endian byte order."""
        return self.read_int64("big")

    def read_int64_little_endian(self):
        """Read a signed 64-bit integer in little-endian byte order."""
        return self.read_int64("little")

    def read_uint64_big_endian(self):
        """Read an unsigned 64-bit integer in big-endian byte order."""
        return self.read_uint64("big")

    def read_uint64_little_endian(self):
        """Read an unsigned 64-bit integer in little-endian byte order."""
        return self.read_uint64("little")

    def read_single_big_endian(self):
        """Read a 32-bit float in big-endian byte order."""
        return self.read_single("big")

    def read_single_little_endian(self):
        """Read a 32-bit float in little-endian byte order."""
        return self.read_single("little")

    def read_double_big_endian(self):
        """Read a 64-bit float in big-endian byte order."""
        return self.read_double("big")

    def read_double_little_endian(self):
        """Read a 64-bit float in little-endian byte order."""
        return self.read_double("little")

    def read_int16_native(self):
        """Read a signed 16-bit integer in host byte order."""
        return self.read_int16(HOST_ENDIAN)

    def read_uint16_native(self):
        """Read an unsigned 16-bit integer in host byte order."""
        return self.read_uint16(HOST_ENDIAN)

    def read_int32_native(self):
        """Read a signed 32-bit integer in host byte order."""
        return self.read_int32(HOST_ENDIAN)

    def read_uint32_native(self):
        """Read an unsigned 32-bit integer in host byte order."""
        return self.read_uint32(HOST_ENDIAN)

    def read_int64_native(self):
        """Read a signed 64-bit integer in host byte order."""
        return self.read_int64(HOST_ENDIAN)

    def read_uint64_native(self):
        """Read an unsigned 64-bit integer in host byte order."""
        return self.read_uint64(HOST_ENDIAN)

    def read_single_native(self):
        """Read a 32-bit float in host byte order."""
        return self.read_single(HOST_ENDIAN)

    def read_double_native(self):
        """Read a 64-bit float in host byte order."""
        return self.read_double(HOST_ENDIAN)
