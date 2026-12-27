"""LZ4 block codec for the ScribeLz4Converter wire form (WIRE-SPEC section 11):
VarUInt32 original length + VarUInt32 compressed length + raw LZ4 block.
An empty payload is two zero prefixes and no block bytes.

The decoder implements the full LZ4 block format (literals + match copies)
with bounds checks on every run, offset and output position, mirroring the
.NET decoder. The encoder is a hash-table match finder producing standard
LZ4 blocks (any StreamScribe decoder reads them; output is not required to
be byte-identical to the .NET encoder's, only decodable)."""

from .errors import ScribeFormatError
from .types import ScribeConverter


def decode_lz4_block(source, expected_length, max_output_length=1_000_000):
    """Decodes one raw LZ4 block. Raises ScribeFormatError on any bounds violation."""
    source = bytes(source)
    if expected_length < 0 or expected_length > max_output_length:
        raise ScribeFormatError(
            f"LZ4 original length {expected_length} exceeds the maximum of {max_output_length}."
        )
    out = bytearray(expected_length)
    sp = 0
    op = 0

    def read_length_extension():
        nonlocal sp
        total = 0
        while True:
            if sp >= len(source):
                raise ScribeFormatError("LZ4 block ends inside a length extension.")
            b = source[sp]
            sp += 1
            total += b
            if b != 0xFF:
                return total

    while sp < len(source):
        token = source[sp]
        sp += 1
        literal_length = token >> 4
        if literal_length == 0x0F:
            literal_length += read_length_extension()
        if literal_length > 0:
            if sp + literal_length > len(source):
                raise ScribeFormatError("LZ4 literal run overruns the block.")
            if op + literal_length > len(out):
                raise ScribeFormatError("LZ4 literal run overruns the output.")
            out[op:op + literal_length] = source[sp:sp + literal_length]
            sp += literal_length
            op += literal_length
        if sp >= len(source):
            break  # last sequence is literals-only

        if sp + 2 > len(source):
            raise ScribeFormatError("LZ4 block ends inside a match offset.")
        offset = source[sp] | (source[sp + 1] << 8)
        sp += 2
        if offset == 0 or offset > op:
            raise ScribeFormatError(f"LZ4 match offset {offset} is invalid at output position {op}.")
        match_length = token & 0x0F
        if match_length == 0x0F:
            match_length += read_length_extension()
        match_length += 4
        if op + match_length > len(out):
            raise ScribeFormatError("LZ4 match overruns the output.")
        from_pos = op - offset
        for i in range(match_length):
            out[op] = out[from_pos]
            op += 1
            from_pos += 1

    if op != len(out):
        raise ScribeFormatError(f"LZ4 decoded {op} byte(s), expected {expected_length}.")
    return bytes(out)


def encode_lz4_block(source):
    """Encodes bytes as an LZ4 block with real match compression (hash-table
    match finder, spec-conformant end conditions: matches never extend into
    the last 5 bytes and never start in the last 12 bytes)."""
    source = bytes(source)
    out = bytearray()

    def emit_last_literals(start):
        literal_length = len(source) - start
        if literal_length == 0:
            return
        if literal_length < 0x0F:
            out.append(literal_length << 4)
        else:
            out.append(0xF0)
            rest = literal_length - 0x0F
            while rest >= 0xFF:
                out.append(0xFF)
                rest -= 0xFF
            out.append(rest)
        out.extend(source[start:])

    length = len(source)
    if length < 13:
        emit_last_literals(0)
        return bytes(out)

    hash_log = 12
    table = [-1] * (1 << hash_log)

    def read32(at):
        return int.from_bytes(source[at:at + 4], "little")

    def hash32(v):
        return ((v * 2654435761) & 0xFFFFFFFF) >> (32 - hash_log)

    match_limit = length - 5
    search_limit = length - 12
    anchor = 0
    ip = 0
    while ip < search_limit:
        seq = read32(ip)
        slot = hash32(seq)
        ref = table[slot]
        table[slot] = ip
        if ref < 0 or ip - ref >= 65536 or read32(ref) != seq:
            ip += 1
            continue
        match_length = 4
        while ip + match_length < match_limit and source[ref + match_length] == source[ip + match_length]:
            match_length += 1
        literal_length = ip - anchor
        match_code = match_length - 4
        out.append((min(literal_length, 0x0F) << 4) | min(match_code, 0x0F))
        if literal_length >= 0x0F:
            rest = literal_length - 0x0F
            while rest >= 0xFF:
                out.append(0xFF)
                rest -= 0xFF
            out.append(rest)
        out.extend(source[anchor:ip])
        offset = ip - ref
        out.append(offset & 0xFF)
        out.append((offset >> 8) & 0xFF)
        if match_code >= 0x0F:
            rest = match_code - 0x0F
            while rest >= 0xFF:
                out.append(0xFF)
                rest -= 0xFF
            out.append(rest)
        ip += match_length
        anchor = ip
        if 0 <= ip - 2 < search_limit:
            table[hash32(read32(ip - 2))] = ip - 2
    emit_last_literals(anchor)
    return bytes(out)


class _Lz4Converter(ScribeConverter):
    name = "StreamScribe.Serialization.ScribeLz4Converter"

    def __init__(self, max_array_length=1_000_000):
        self._max = max_array_length

    def _check(self, length, what):
        if length > self._max:
            raise ScribeFormatError(f"LZ4 {what} {length} exceeds the maximum of {self._max}.")
        return length

    def write(self, writer, value, ctx=None):
        """Write VarUInt32 original length, VarUInt32 compressed length, then the LZ4 block (an empty payload writes two zero lengths)."""
        payload = b"" if value is None else bytes(value)
        self._check(len(payload), "original length")
        if len(payload) == 0:
            writer.write_var_uint32(0)
            writer.write_var_uint32(0)
            return
        compressed = encode_lz4_block(payload)
        writer.write_var_uint32(len(payload))
        writer.write_var_uint32(len(compressed))
        writer.write_bytes(compressed)

    def read(self, reader, ctx=None):
        """Read and decode an LZ4 payload written by `write`."""
        original_length = self._check(reader.read_var_uint32(), "original length")
        compressed_length = self._check(reader.read_var_uint32(), "compressed length")
        if original_length == 0 and compressed_length == 0:
            return b""
        compressed = reader.read_bytes_exact(compressed_length)
        return decode_lz4_block(compressed, original_length, self._max)


def make_lz4_converter(max_array_length=1_000_000):
    """The ScribeLz4Converter field converter for ``bytes`` members, mirroring the
    .NET converter: VarUInt32 original length, VarUInt32 compressed length,
    then the raw block. Lengths are capped at ``max_array_length`` (default 1e6)."""
    return _Lz4Converter(max_array_length)


#: Default LZ4 converter instance (1,000,000-length caps, like the .NET default).
lz4_converter = make_lz4_converter()
