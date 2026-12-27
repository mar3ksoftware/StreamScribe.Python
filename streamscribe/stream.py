"""Unified read/write streams and their builder — the Python analogue of
.NET's IMutableStream / IImmutableStream / IStreamBuilder (StreamBuilder
.CreateMutable() / .CreateImmutable()). One cursor serves both directions:
writes overwrite at the cursor inside existing content and extend at the
end (exactly like the .NET MutableStream), reads advance the same cursor.
WireWriter (write-only) and WireReader (read-only) remain the narrower
building blocks underneath; reach for these when you work with raw bytes
directly, without defining a model."""

from .crc32 import crc32 as _crc32
from .crc32 import crc32c as _crc32c
from .errors import (
    DEFAULT_MAX_ARRAY_LENGTH,
    ContextNullError,
    PointerOverflowError,
    ScribeFormatError,
    ScribeTruncatedInputError,
)
from .reader import WireReader
from .writer import WireWriter


def _check_byte_index(index, length):
    if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= length:
        raise ScribeTruncatedInputError(f"Index {index} is outside the stream (length {length}).")


def _check_slice(offset, count, length):
    if (
        not isinstance(offset, int) or isinstance(offset, bool)
        or not isinstance(count, int) or isinstance(count, bool)
        or offset < 0 or count < 0 or offset + count > length
    ):
        raise ScribeFormatError(f"Slice [{offset},{offset + count}) outside length {length}.")


class MutableStream:
    """A growable stream you can both read and write with one cursor — the
    analogue of .NET's ``IMutableStream`` (from ``StreamBuilder.create_mutable()``).
    All primitive reads/writes mirror ``WireReader``/``WireWriter``; write methods
    return ``self`` so calls chain fluently, like the .NET contexts."""

    def __init__(self, initial=None, max_array_length=DEFAULT_MAX_ARRAY_LENGTH):
        src = b"" if initial is None else bytes(initial)
        self._backing = bytearray(max(16, len(src)))
        self._backing[:len(src)] = src
        self._len = len(src)
        self._pos = 0
        self._max_array_length = max_array_length

    @property
    def length(self):
        """Number of bytes currently stored."""
        return self._len

    @property
    def position(self):
        """Current read/write position (0..length)."""
        return self._pos

    @position.setter
    def position(self, value):
        """Move the cursor to an absolute position."""
        self.move_to(value)

    @property
    def remaining(self):
        """Bytes remaining from position to the end."""
        return self._len - self._pos

    @property
    def at_end(self):
        """Whether the cursor has reached the end."""
        return self._pos >= self._len

    def to_bytes(self):
        """A copy of all bytes currently stored."""
        return bytes(self._backing[:self._len])

    def bytes_so_far(self):
        """Bytes before the cursor (a copy) — what checksumming converters read."""
        return bytes(self._backing[:self._pos])

    def byte_at(self, index):
        """Byte at an absolute index (0..length-1), cursor-independent."""
        _check_byte_index(index, self._len)
        return self._backing[index]

    def __iter__(self):
        """Iterates over all stored bytes, from index 0."""
        return iter(self.to_bytes())

    def clone(self):
        """Deep copy: same bytes, cursor reset to 0."""
        return MutableStream(self.to_bytes(), self._max_array_length)

    def equals(self, other):
        """Byte-for-byte comparison against another stream or byte array (all bytes, any cursor)."""
        other_bytes = bytes(other) if isinstance(other, (bytes, bytearray, memoryview)) else other.to_bytes()
        return other_bytes == self.to_bytes()

    def slice(self, offset, count):
        """A new immutable stream over a copy of bytes [offset, offset+count)."""
        _check_slice(offset, count, self._len)
        return ImmutableStream(bytes(self._backing[offset:offset + count]))

    def crc32(self):
        """IEEE CRC-32 over all stored bytes."""
        return _crc32(self.to_bytes())

    def crc32_c(self):
        """CRC-32C (Castagnoli) over all stored bytes."""
        return _crc32c(self.to_bytes())

    crc32C = crc32_c

    # -- cursor movement ----------------------------------------------------

    def move_to(self, position):
        """Moves the cursor to an absolute position (0..length)."""
        if not isinstance(position, int) or isinstance(position, bool) or position < 0 or position > self._len:
            raise PointerOverflowError(
                f"Value of {self._pos} has to be contained within the range of 0..{self._len}."
            )
        self._pos = position
        return self

    def move_by(self, offset):
        """Moves the cursor by a signed offset."""
        if not isinstance(offset, int) or isinstance(offset, bool):
            raise PointerOverflowError(
                f"Value of {self._pos} has to be contained within the range of 0..{self._len}."
            )
        return self.move_to(self._pos + offset)

    def skip(self, count):
        """Skips ``count`` bytes ahead. Raises ScribeTruncatedInputError past the end."""
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ScribeFormatError(f"Cannot skip a negative number of bytes ({count}).")
        if self._pos + count > self._len:
            raise ScribeTruncatedInputError(
                f"Truncated input: wanted {count} byte(s) at offset {self._pos} (length {self._len})."
            )
        self._pos += count
        return self

    def skip_bytes(self, count):
        """Alias for :meth:`skip`."""
        return self.skip(count)

    def align_read(self, alignment):
        """Advances to the next ``alignment`` boundary; returns bytes skipped."""
        if not isinstance(alignment, int) or isinstance(alignment, bool) or alignment <= 0:
            raise ScribeFormatError(f"Alignment must be > 0, got {alignment}.")
        skipped = (alignment - (self._pos % alignment)) % alignment
        if skipped > 0:
            self.skip(skipped)
        return skipped

    def fill_with(self, value):
        """Overwrites every stored byte with ``value`` and leaves the cursor at the
        end (the .NET ``FillWith``). On an empty stream this is a no-op."""
        if not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > 0xFF:
            raise ScribeFormatError(f"byte value {value} is out of range (0..255).")
        for i in range(self._len):
            self._backing[i] = value
        self._pos = self._len
        return self

    # -- delegation plumbing --------------------------------------------------

    def _ensure_capacity(self, needed):
        if needed <= len(self._backing):
            return
        capacity = max(16, len(self._backing) * 2)
        while capacity < needed:
            capacity *= 2
        grown = bytearray(capacity)
        grown[:self._len] = self._backing[:self._len]
        self._backing = grown

    def _write_with(self, fn):
        writer = WireWriter()
        fn(writer)
        data = writer.to_bytes()
        if data:
            self._ensure_capacity(self._pos + len(data))
            self._backing[self._pos:self._pos + len(data)] = data
            self._pos += len(data)
            if self._pos > self._len:
                self._len = self._pos
        return self

    def _read_with(self, fn):
        view = bytes(self._backing[self._pos:self._len])
        reader = WireReader(view, self._max_array_length)
        value = fn(reader)
        self._pos += reader.position
        return value

    def _w(self, name, *args):
        return self._write_with(lambda w: getattr(w, name)(*args))

    def _r(self, name, *args):
        return self._read_with(lambda r: getattr(r, name)(*args))

    # -- writes (fluent: every method returns self) ----------------------------

    def write_bytes(self, data):
        """Write raw bytes at the cursor."""
        return self._w("write_bytes", data)

    def write_span(self, data):
        """Write the given bytes at the cursor."""
        return self._w("write_span", data)

    def write_fixed_bytes(self, data, fixed_length):
        """Write bytes, requiring exactly `fixed_length` of them."""
        return self._w("write_fixed_bytes", data, fixed_length)

    def write_padding(self, count, fill=0):
        """Write `count` padding bytes filled with `fill` (default 0)."""
        return self._w("write_padding", count, fill)

    def write_uint8(self, value):
        """Write an unsigned 8-bit integer (byte) at the cursor."""
        return self._w("write_uint8", value)

    def write_int8(self, value):
        """Write a signed 8-bit integer at the cursor."""
        return self._w("write_int8", value)

    def write_boolean(self, value):
        """Write a boolean at the cursor."""
        return self._w("write_boolean", value)

    def write_int16(self, value, endian="little"):
        """Write a signed 16-bit integer at the cursor."""
        return self._w("write_int16", value, endian)

    def write_uint16(self, value, endian="little"):
        """Write an unsigned 16-bit integer at the cursor."""
        return self._w("write_uint16", value, endian)

    def write_char_code_unit(self, value, endian="little"):
        """Write a UTF-16 code unit (char) at the cursor."""
        return self._w("write_char_code_unit", value, endian)

    def write_int32(self, value, endian="little"):
        """Write a signed 32-bit integer at the cursor."""
        return self._w("write_int32", value, endian)

    def write_uint32(self, value, endian="little"):
        """Write an unsigned 32-bit integer at the cursor."""
        return self._w("write_uint32", value, endian)

    def write_int64(self, value, endian="little"):
        """Write a signed 64-bit integer at the cursor."""
        return self._w("write_int64", value, endian)

    def write_uint64(self, value, endian="little"):
        """Write an unsigned 64-bit integer at the cursor."""
        return self._w("write_uint64", value, endian)

    def write_single(self, value, endian="little"):
        """Write a 32-bit float at the cursor."""
        return self._w("write_single", value, endian)

    def write_double(self, value, endian="little"):
        """Write a 64-bit float at the cursor."""
        return self._w("write_double", value, endian)

    def write_float16(self, value, endian="little"):
        """Write a half-precision float at the cursor."""
        return self._w("write_float16", value, endian)

    def write_half(self, value, endian="little"):
        """Write a half-precision float at the cursor."""
        return self._w("write_half", value, endian)

    def write_uint24(self, value, endian="little"):
        """Write an unsigned 24-bit integer at the cursor."""
        return self._w("write_uint24", value, endian)

    def write_int24(self, value, endian="little"):
        """Write a signed 24-bit integer at the cursor."""
        return self._w("write_int24", value, endian)

    def write_uint48(self, value, endian="little"):
        """Write an unsigned 48-bit integer at the cursor."""
        return self._w("write_uint48", value, endian)

    def write_int48(self, value, endian="little"):
        """Write a signed 48-bit integer at the cursor."""
        return self._w("write_int48", value, endian)

    def write_var_uint32(self, value):
        """Write an unsigned LEB128 varint (VarUInt32) at the cursor."""
        return self._w("write_var_uint32", value)

    def write_var_int32(self, value):
        """Write a zigzag varint (VarInt32) at the cursor."""
        return self._w("write_var_int32", value)

    def write_seven_bit_encoded_int(self, value):
        """Write a seven-bit-encoded integer at the cursor."""
        return self._w("write_seven_bit_encoded_int", value)

    def write_length_prefix(self, count, prefix, endian="little"):
        """Write a length prefix at the cursor."""
        return self._w("write_length_prefix", count, prefix, endian)

    def write_guid(self, value):
        """Write a GUID at the cursor."""
        return self._w("write_guid", value)

    def write_decimal(self, value, endian="little"):
        """Write a decimal value at the cursor."""
        return self._w("write_decimal", value, endian)

    def write_date_time(self, value, endian="little"):
        """Write a datetime (Unix milliseconds) at the cursor."""
        return self._w("write_date_time", value, endian)

    def write_date_time_utc(self, value, endian="little"):
        """Write a UTC datetime (Unix milliseconds) at the cursor."""
        return self._w("write_date_time_utc", value, endian)

    def write_time_span(self, ticks, endian="little"):
        """Write a timespan (in .NET ticks) at the cursor."""
        return self._w("write_time_span", ticks, endian)

    def write_date_time_offset(self, value, endian="little"):
        """Write a datetime-offset value at the cursor."""
        return self._w("write_date_time_offset", value, endian)

    def write_string_u8(self, value):
        """Write a U8-length-prefixed string at the cursor."""
        return self._w("write_string_u8", value)

    def write_string_u16(self, value, endian="little"):
        """Write a U16-length-prefixed string at the cursor."""
        return self._w("write_string_u16", value, endian)

    def write_string_u32(self, value, endian="little"):
        """Write a U32-length-prefixed string at the cursor."""
        return self._w("write_string_u32", value, endian)

    def write_int16_big_endian(self, value):
        """Write a signed 16-bit integer in big-endian byte order at the cursor."""
        return self._w("write_int16_big_endian", value)

    def write_int16_little_endian(self, value):
        """Write a signed 16-bit integer in little-endian byte order at the cursor."""
        return self._w("write_int16_little_endian", value)

    def write_uint16_big_endian(self, value):
        """Write an unsigned 16-bit integer in big-endian byte order at the cursor."""
        return self._w("write_uint16_big_endian", value)

    def write_uint16_little_endian(self, value):
        """Write an unsigned 16-bit integer in little-endian byte order at the cursor."""
        return self._w("write_uint16_little_endian", value)

    def write_int32_big_endian(self, value):
        """Write a signed 32-bit integer in big-endian byte order at the cursor."""
        return self._w("write_int32_big_endian", value)

    def write_int32_little_endian(self, value):
        """Write a signed 32-bit integer in little-endian byte order at the cursor."""
        return self._w("write_int32_little_endian", value)

    def write_uint32_big_endian(self, value):
        """Write an unsigned 32-bit integer in big-endian byte order at the cursor."""
        return self._w("write_uint32_big_endian", value)

    def write_uint32_little_endian(self, value):
        """Write an unsigned 32-bit integer in little-endian byte order at the cursor."""
        return self._w("write_uint32_little_endian", value)

    def write_int64_big_endian(self, value):
        """Write a signed 64-bit integer in big-endian byte order at the cursor."""
        return self._w("write_int64_big_endian", value)

    def write_int64_little_endian(self, value):
        """Write a signed 64-bit integer in little-endian byte order at the cursor."""
        return self._w("write_int64_little_endian", value)

    def write_uint64_big_endian(self, value):
        """Write an unsigned 64-bit integer in big-endian byte order at the cursor."""
        return self._w("write_uint64_big_endian", value)

    def write_uint64_little_endian(self, value):
        """Write an unsigned 64-bit integer in little-endian byte order at the cursor."""
        return self._w("write_uint64_little_endian", value)

    def write_single_big_endian(self, value):
        """Write a 32-bit float in big-endian byte order at the cursor."""
        return self._w("write_single_big_endian", value)

    def write_single_little_endian(self, value):
        """Write a 32-bit float in little-endian byte order at the cursor."""
        return self._w("write_single_little_endian", value)

    def write_double_big_endian(self, value):
        """Write a 64-bit float in big-endian byte order at the cursor."""
        return self._w("write_double_big_endian", value)

    def write_double_little_endian(self, value):
        """Write a 64-bit float in little-endian byte order at the cursor."""
        return self._w("write_double_little_endian", value)

    def write_int16_native(self, value):
        """Write a signed 16-bit integer in host byte order at the cursor."""
        return self._w("write_int16_native", value)

    def write_uint16_native(self, value):
        """Write an unsigned 16-bit integer in host byte order at the cursor."""
        return self._w("write_uint16_native", value)

    def write_int32_native(self, value):
        """Write a signed 32-bit integer in host byte order at the cursor."""
        return self._w("write_int32_native", value)

    def write_uint32_native(self, value):
        """Write an unsigned 32-bit integer in host byte order at the cursor."""
        return self._w("write_uint32_native", value)

    def write_int64_native(self, value):
        """Write a signed 64-bit integer in host byte order at the cursor."""
        return self._w("write_int64_native", value)

    def write_uint64_native(self, value):
        """Write an unsigned 64-bit integer in host byte order at the cursor."""
        return self._w("write_uint64_native", value)

    def write_single_native(self, value):
        """Write a 32-bit float in host byte order at the cursor."""
        return self._w("write_single_native", value)

    def write_double_native(self, value):
        """Write a 64-bit float in host byte order at the cursor."""
        return self._w("write_double_native", value)

    # -- reads ------------------------------------------------------------------

    def read_bytes(self, count):
        """Read raw bytes at the cursor."""
        return self._r("read_bytes", count)

    def read_bytes_exact(self, count):
        """Read exactly `count` bytes or raise `ScribeTruncatedInputError`."""
        return self._r("read_bytes_exact", count)

    def read_bytes_memory(self, count):
        """Read `count` bytes."""
        return self._r("read_bytes_memory", count)

    def read_fixed_bytes(self, count):
        """Read exactly `count` bytes."""
        return self._r("read_fixed_bytes", count)

    def try_read_uint8(self):
        """Try to read an unsigned 8-bit integer (byte) at the cursor; return None instead of raising when too few bytes remain."""
        return self._r("try_read_uint8")

    def try_read_bytes(self, count):
        """Try to read raw bytes at the cursor; return None instead of raising when too few bytes remain."""
        return self._r("try_read_bytes", count)

    def read_into(self, destination):
        """Read as many bytes as fit into the destination buffer, returning the count copied."""
        return self._r("read_into", destination)

    def read_exactly(self, destination):
        """Read exactly the destination buffer's length in bytes, raising `ScribeTruncatedInputError` on short input."""
        self._r("read_exactly", destination)

    def read_uint8(self):
        """Read an unsigned 8-bit integer (byte) at the cursor."""
        return self._r("read_uint8")

    def read_int8(self):
        """Read a signed 8-bit integer at the cursor."""
        return self._r("read_int8")

    def read_boolean(self):
        """Read a boolean at the cursor."""
        return self._r("read_boolean")

    def read_int16(self, endian="little"):
        """Read a signed 16-bit integer at the cursor."""
        return self._r("read_int16", endian)

    def read_uint16(self, endian="little"):
        """Read an unsigned 16-bit integer at the cursor."""
        return self._r("read_uint16", endian)

    def read_char_code_unit(self, endian="little"):
        """Read a UTF-16 code unit (char) at the cursor."""
        return self._r("read_char_code_unit", endian)

    def read_int32(self, endian="little"):
        """Read a signed 32-bit integer at the cursor."""
        return self._r("read_int32", endian)

    def read_uint32(self, endian="little"):
        """Read an unsigned 32-bit integer at the cursor."""
        return self._r("read_uint32", endian)

    def read_int64(self, endian="little"):
        """Read a signed 64-bit integer at the cursor."""
        return self._r("read_int64", endian)

    def read_uint64(self, endian="little"):
        """Read an unsigned 64-bit integer at the cursor."""
        return self._r("read_uint64", endian)

    def read_single(self, endian="little"):
        """Read a 32-bit float at the cursor."""
        return self._r("read_single", endian)

    def read_double(self, endian="little"):
        """Read a 64-bit float at the cursor."""
        return self._r("read_double", endian)

    def read_float16(self, endian="little"):
        """Read a half-precision float at the cursor."""
        return self._r("read_float16", endian)

    def read_half(self, endian="little"):
        """Read a half-precision float at the cursor."""
        return self._r("read_half", endian)

    def read_uint24(self, endian="little"):
        """Read an unsigned 24-bit integer at the cursor."""
        return self._r("read_uint24", endian)

    def read_int24(self, endian="little"):
        """Read a signed 24-bit integer at the cursor."""
        return self._r("read_int24", endian)

    def read_uint48(self, endian="little"):
        """Read an unsigned 48-bit integer at the cursor."""
        return self._r("read_uint48", endian)

    def read_int48(self, endian="little"):
        """Read a signed 48-bit integer at the cursor."""
        return self._r("read_int48", endian)

    def read_var_uint32(self):
        """Read an unsigned LEB128 varint (VarUInt32) at the cursor."""
        return self._r("read_var_uint32")

    def read_var_int32(self):
        """Read a zigzag varint (VarInt32) at the cursor."""
        return self._r("read_var_int32")

    def read_seven_bit_encoded_int(self):
        """Read a seven-bit-encoded integer at the cursor."""
        return self._r("read_seven_bit_encoded_int")

    def read_length_prefix(self, prefix, endian="little"):
        """Read a length prefix at the cursor."""
        return self._r("read_length_prefix", prefix, endian)

    def check_length(self, count):
        """Return the count after validating it against the maximum length cap (raises `ScribeFormatError` when exceeded)."""
        return self._r("check_length", count)

    def read_guid(self):
        """Read a GUID at the cursor."""
        return self._r("read_guid")

    def read_decimal(self, endian="little"):
        """Read a decimal value at the cursor."""
        return self._r("read_decimal", endian)

    def read_date_time(self, endian="little"):
        """Read a datetime (Unix milliseconds) at the cursor."""
        return self._r("read_date_time", endian)

    def read_date_time_utc(self, endian="little"):
        """Read a UTC datetime (Unix milliseconds) at the cursor."""
        return self._r("read_date_time_utc", endian)

    def read_time_span(self, endian="little"):
        """Read a timespan (in .NET ticks) at the cursor."""
        return self._r("read_time_span", endian)

    def read_date_time_offset(self, endian="little"):
        """Read a datetime-offset value at the cursor."""
        return self._r("read_date_time_offset", endian)

    def read_string_u8(self):
        """Read a U8-length-prefixed string at the cursor."""
        return self._r("read_string_u8")

    def read_string_u16(self, endian="little"):
        """Read a U16-length-prefixed string at the cursor."""
        return self._r("read_string_u16", endian)

    def read_string_u32(self, endian="little"):
        """Read a U32-length-prefixed string at the cursor."""
        return self._r("read_string_u32", endian)

    def read_int16_big_endian(self):
        """Read a signed 16-bit integer in big-endian byte order at the cursor."""
        return self._r("read_int16_big_endian")

    def read_int16_little_endian(self):
        """Read a signed 16-bit integer in little-endian byte order at the cursor."""
        return self._r("read_int16_little_endian")

    def read_uint16_big_endian(self):
        """Read an unsigned 16-bit integer in big-endian byte order at the cursor."""
        return self._r("read_uint16_big_endian")

    def read_uint16_little_endian(self):
        """Read an unsigned 16-bit integer in little-endian byte order at the cursor."""
        return self._r("read_uint16_little_endian")

    def read_int32_big_endian(self):
        """Read a signed 32-bit integer in big-endian byte order at the cursor."""
        return self._r("read_int32_big_endian")

    def read_int32_little_endian(self):
        """Read a signed 32-bit integer in little-endian byte order at the cursor."""
        return self._r("read_int32_little_endian")

    def read_uint32_big_endian(self):
        """Read an unsigned 32-bit integer in big-endian byte order at the cursor."""
        return self._r("read_uint32_big_endian")

    def read_uint32_little_endian(self):
        """Read an unsigned 32-bit integer in little-endian byte order at the cursor."""
        return self._r("read_uint32_little_endian")

    def read_int64_big_endian(self):
        """Read a signed 64-bit integer in big-endian byte order at the cursor."""
        return self._r("read_int64_big_endian")

    def read_int64_little_endian(self):
        """Read a signed 64-bit integer in little-endian byte order at the cursor."""
        return self._r("read_int64_little_endian")

    def read_uint64_big_endian(self):
        """Read an unsigned 64-bit integer in big-endian byte order at the cursor."""
        return self._r("read_uint64_big_endian")

    def read_uint64_little_endian(self):
        """Read an unsigned 64-bit integer in little-endian byte order at the cursor."""
        return self._r("read_uint64_little_endian")

    def read_single_big_endian(self):
        """Read a 32-bit float in big-endian byte order at the cursor."""
        return self._r("read_single_big_endian")

    def read_single_little_endian(self):
        """Read a 32-bit float in little-endian byte order at the cursor."""
        return self._r("read_single_little_endian")

    def read_double_big_endian(self):
        """Read a 64-bit float in big-endian byte order at the cursor."""
        return self._r("read_double_big_endian")

    def read_double_little_endian(self):
        """Read a 64-bit float in little-endian byte order at the cursor."""
        return self._r("read_double_little_endian")

    def read_int16_native(self):
        """Read a signed 16-bit integer in host byte order at the cursor."""
        return self._r("read_int16_native")

    def read_uint16_native(self):
        """Read an unsigned 16-bit integer in host byte order at the cursor."""
        return self._r("read_uint16_native")

    def read_int32_native(self):
        """Read a signed 32-bit integer in host byte order at the cursor."""
        return self._r("read_int32_native")

    def read_uint32_native(self):
        """Read an unsigned 32-bit integer in host byte order at the cursor."""
        return self._r("read_uint32_native")

    def read_int64_native(self):
        """Read a signed 64-bit integer in host byte order at the cursor."""
        return self._r("read_int64_native")

    def read_uint64_native(self):
        """Read an unsigned 64-bit integer in host byte order at the cursor."""
        return self._r("read_uint64_native")

    def read_single_native(self):
        """Read a 32-bit float in host byte order at the cursor."""
        return self._r("read_single_native")

    def read_double_native(self):
        """Read a 64-bit float in host byte order at the cursor."""
        return self._r("read_double_native")


class ImmutableStream(WireReader):
    """A read-only stream over a private copy of the given bytes — the analogue of
    .NET's ``IImmutableStream`` (from ``StreamBuilder.create_immutable(bytes)``).
    Everything readable is inherited from ``WireReader``; this adds the stream
    operations (slice/clone/equals)."""

    def __init__(self, data, max_array_length=DEFAULT_MAX_ARRAY_LENGTH):
        super().__init__(bytes(data), max_array_length)

    def slice(self, offset, count):
        """A new immutable stream over a copy of bytes [offset, offset+count)."""
        _check_slice(offset, count, self.length)
        return ImmutableStream(self.to_bytes()[offset:offset + count])

    def clone(self):
        """Copy with the cursor reset to 0."""
        return ImmutableStream(self.to_bytes())

    def equals(self, other):
        """Byte-for-byte comparison against another stream or byte array (all bytes, any cursor)."""
        other_bytes = bytes(other) if isinstance(other, (bytes, bytearray, memoryview)) else other.to_bytes()
        return other_bytes == self.to_bytes()


class StreamBuilder:
    """Factory/builder for streams — the analogue of .NET's ``StreamBuilder`` /
    ``IStreamBuilder``. The ``with_context(...).build_...( )`` form is consume-once:
    building takes the context, so a second build starts empty (mutable) or
    throws ``ContextNullError`` (immutable), exactly as in .NET."""

    def __init__(self):
        self._context = None

    @staticmethod
    def get_instance():
        """A new builder (``.NET``: ``StreamBuilder.GetInstance()``)."""
        return StreamBuilder()

    @staticmethod
    def create_mutable(initial=None):
        """A fresh empty mutable stream."""
        return MutableStream(initial)

    @staticmethod
    def create_immutable(data):
        """A read-only stream over a copy of ``data``."""
        return ImmutableStream(data)

    def with_context(self, context):
        """Sets the initial bytes for the next build; returns this builder for chaining."""
        if context is None:
            raise ScribeFormatError("context must not be null.")
        self._context = bytes(context)
        return self

    def build_mutable_stream(self):
        """Builds a mutable stream over the context bytes (consumes them), or an empty one."""
        if self._context is None:
            return MutableStream()
        context = self._context
        self._context = None
        return MutableStream(context)

    def build_immutable_stream(self):
        """Builds an immutable stream over the context bytes (consumes them). Throws when no context was set."""
        if self._context is None:
            raise ContextNullError(
                "IImmutableStream requires initial Context of bytes to be provided."
            )
        context = self._context
        self._context = None
        return ImmutableStream(context)


def create_mutable_stream(initial=None):
    """Creates an empty (or pre-filled) mutable stream — shorthand for ``StreamBuilder.create_mutable()``."""
    return MutableStream(initial)


def create_immutable_stream(data):
    """Creates a read-only stream over a copy of ``data`` — shorthand for ``StreamBuilder.create_immutable()``."""
    return ImmutableStream(data)


def create_stream_builder():
    """Creates a stream builder — shorthand for ``StreamBuilder.get_instance()``."""
    return StreamBuilder()


#: .NET interface name aliases, for discoverability when porting code.
IMutableStream = MutableStream
IImmutableStream = ImmutableStream
IStreamBuilder = StreamBuilder
