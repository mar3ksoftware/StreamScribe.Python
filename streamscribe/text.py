"""Text encodings for string members (WIRE-SPEC section 4). Lengths are
always byte counts of the encoded payload; UTF-16 uses the member
endianness (as in .NET). Unmappable characters become '?' on encode,
like the .NET fallback encoders.

The byte-at-a-time encodings iterate UTF-16 code units, matching the
JavaScript/.NET string model (astral characters are two units)."""

from .types import is_little_endian


def _utf16_units(text):
    raw = text.encode("utf-16-le", "surrogatepass")
    return [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw) - 1, 2)]


def encode_text(text, encoding, endian):
    """Encodes text to bytes in the given encoding (.NET-compatible fallbacks: '?' for unmappable)."""
    if encoding == "utf8":
        return text.encode("utf-8", "surrogatepass")
    if encoding == "ascii":
        return bytes(u if u <= 0x7F else 0x3F for u in _utf16_units(text))
    if encoding == "latin1":
        return bytes(u if u <= 0xFF else 0x3F for u in _utf16_units(text))
    if encoding == "utf16":
        return text.encode("utf-16-le" if is_little_endian(endian) else "utf-16-be", "surrogatepass")
    raise ValueError(f"Unknown text encoding '{encoding}'.")


def decode_text(data, encoding, endian):
    """Decodes bytes in the given encoding (invalid sequences are replaced, as in .NET)."""
    data = bytes(data)
    if encoding == "utf8":
        return data.decode("utf-8", "replace")
    if encoding == "ascii":
        return "".join(chr(b) if b <= 0x7F else "?" for b in data)
    if encoding == "latin1":
        return data.decode("latin1")
    if encoding == "utf16":
        even = data[:len(data) - (len(data) % 2)]
        return even.decode("utf-16-le" if is_little_endian(endian) else "utf-16-be", "surrogatepass")
    raise ValueError(f"Unknown text encoding '{encoding}'.")


def decode_fixed_text(data, encoding, endian):
    """Decodes a fixed-size string payload the way the .NET backend does: the
    payload is cut at the first NUL byte (UTF-16: first zero code unit), so
    zero padding written by the encoder is not part of the string."""
    data = bytes(data)
    if encoding == "utf16":
        end = len(data) & ~1
        for i in range(0, len(data) - 1, 2):
            if data[i] == 0 and data[i + 1] == 0:
                end = i
                break
        return "" if end == 0 else decode_text(data[:end], encoding, endian)
    cut = data.find(b"\x00")
    if cut <= 0:
        return ""
    return decode_text(data[:cut], encoding, endian)
