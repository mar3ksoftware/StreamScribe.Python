""".NET decimal (WIRE-SPEC section 2): four int32 words from
decimal.GetBits - 96-bit mantissa plus sign/scale flags.

Python adaptation: values cross the API as ``decimal.Decimal`` (the
Python analogue of .NET ``decimal``); the bit-level helpers mirror the
TypeScript port's string-based pair for exactness checks.
"""

import re
from decimal import Decimal

from .errors import ScribeFormatError

_DECIMAL_RE = re.compile(r"^(-?)(\d+)(?:\.(\d+))?$")


def _to_signed32(word):
    word &= 0xFFFFFFFF
    return word - 0x100000000 if word >= 0x80000000 else word


def decimal_from_bits(words):
    """Formats .NET decimal bits (lo, mid, hi, flags as int32 words) as a ``Decimal``.
    Flags: bit 31 = sign, bits 16-23 = scale (0-28)."""
    if len(words) != 4:
        raise ScribeFormatError("Decimal needs 4 words.")
    lo, mid, hi, flags = (int(w) & 0xFFFFFFFF for w in words)
    mantissa = (hi << 64) | (mid << 32) | lo
    scale = (flags >> 16) & 0xFF
    # Mirror the .NET decimal constructor's validation (which the .NET
    # port wraps as ScribeSerializationException): scale must be 0-28 and
    # the reserved flag bits (0-15 and 24-30) must be zero. Corrupt input
    # is rejected here instead of producing a Decimal that cannot be
    # re-encoded.
    if scale > 28 or flags & 0x7F00FFFF:
        raise ScribeFormatError("Decimal data is malformed.")
    digits = tuple(int(ch) for ch in str(mantissa))
    return Decimal((1 if flags & 0x80000000 else 0, digits, -scale))


def decimal_to_bits(value):
    """Parses an exact decimal (``Decimal``, ``int`` or string) to .NET decimal
    bits (signed int32 words). Exponent-notation strings are rejected, like
    the TypeScript port; ``Decimal`` values are taken exactly."""
    if isinstance(value, Decimal):
        sign, digits, exp = value.as_tuple()
        mantissa = 0
        for d in digits:
            mantissa = mantissa * 10 + d
        if exp >= 0:
            mantissa *= 10 ** exp
            scale = 0
        else:
            scale = -exp
        negative = bool(sign)
        text = str(value)
    else:
        text = str(value).strip()
        m = _DECIMAL_RE.match(text)
        if not m:
            raise ScribeFormatError(f"Invalid decimal string: {value}")
        frac = m.group(3) or ""
        scale = len(frac)
        mantissa = int(m.group(2) + frac)
        negative = m.group(1) == "-"
    if scale > 28:
        raise ScribeFormatError(f"Decimal scale {scale} exceeds 28: {value}")
    if mantissa > (1 << 96) - 1:
        raise ScribeFormatError(f"Decimal mantissa overflows 96 bits: {value}")
    flags = _to_signed32(((1 << 31) if negative else 0) | (scale << 16))
    return [
        _to_signed32(mantissa),
        _to_signed32(mantissa >> 32),
        _to_signed32(mantissa >> 64),
        flags,
    ]


def decimal_to_string(value):
    """Renders a decimal value exactly (no exponent), preserving scale —
    the string form the TypeScript port uses natively."""
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)
