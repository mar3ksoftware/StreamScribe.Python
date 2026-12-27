"""Half-precision floats (IEEE-754 binary16, WIRE-SPEC section 2)."""

import math
import struct


def float16_from_bits(bits):
    """Decodes one IEEE-754 binary16 value from its 16 bits."""
    bits &= 0xFFFF
    sign = -1 if (bits & 0x8000) else 1
    exp = (bits >> 10) & 0x1F
    frac = bits & 0x3FF
    if exp == 0:
        return sign * (frac / 1024) * 2 ** -14  # subnormal (also signed zero)
    if exp == 0x1F:
        return sign * math.inf if frac == 0 else math.nan
    return sign * (1 + frac / 1024) * 2 ** (exp - 15)


def float16_to_bits(value):
    """Encodes a number as IEEE-754 binary16 bits (round-to-nearest-even)."""
    if math.isnan(value):
        return 0x7E00
    if math.isinf(value) or abs(value) > 3.4028234663852886e38:
        # Beyond float32 range struct.pack("<f", ...) would raise
        # OverflowError; IEEE semantics saturate to Infinity (as the
        # exp >= 31 path below does for the in-range overflow band).
        return (0x8000 if math.copysign(1.0, value) < 0 else 0) | 0x7C00
    bits32 = struct.unpack("<I", struct.pack("<f", value))[0]
    sign = (bits32 >> 16) & 0x8000
    exp = (bits32 >> 23) & 0xFF
    frac = bits32 & 0x7FFFFF
    if exp == 0xFF:
        return sign | 0x7C00 | (0x0200 if frac else 0)
    exp += 15 - 127
    if exp >= 31:
        return sign | 0x7C00
    if exp <= 0:
        if exp < -10:
            return sign
        frac |= 0x800000
        shift = 14 - exp
        half = 1 << (shift - 1)
        target = frac >> shift
        remainder = frac & ((1 << shift) - 1)
        if remainder > half or (remainder == half and (target & 1) == 1):
            target += 1
        return sign | target
    half = 0x1000
    remainder = frac & 0x1FFF
    h = sign | (exp << 10) | (frac >> 13)
    if remainder > half or (remainder == half and (h & 1) == 1):
        h += 1
    return h & 0xFFFF
