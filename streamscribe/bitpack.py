"""BitPack: carve small flag/value fields out of packed integers and pack them
back — the Python analogue of .NET's static ``BitPack`` class. Bit 0 is
the least significant bit of the unit; fields pack least-significant-first.
Every method validates arguments and throws ScribeFormatError on misuse,
like its .NET twin."""

from .errors import ScribeFormatError


def mask_uint32(count):
    """Mask (32-bit) with the lowest ``count`` bits set. Count must be 0..32."""
    if not isinstance(count, int) or isinstance(count, bool) or count < 0 or count > 32:
        raise ScribeFormatError(f"Count must be in 0..32, got {count}.")
    return 0xFFFFFFFF if count >= 32 else (1 << count) - 1


def mask_uint64(count):
    """Mask (64-bit) with the lowest ``count`` bits set. Count must be 0..64."""
    if not isinstance(count, int) or isinstance(count, bool) or count < 0 or count > 64:
        raise ScribeFormatError(f"Count must be in 0..64, got {count}.")
    return (1 << 64) - 1 if count >= 64 else (1 << count) - 1


def _check_range(unit_bits, offset, count):
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0 or offset > unit_bits - 1:
        raise ScribeFormatError(f"Offset must be in 0..{unit_bits - 1}, got {offset}.")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1 or offset + count > unit_bits:
        raise ScribeFormatError(
            f"Count must be >= 1 with offset + count <= {unit_bits}, got {count}."
        )


def _check_fits(field, count, mask):
    if field < 0 or (field & ~mask) != 0:
        raise ScribeFormatError(f"Value does not fit in {count} bits.")


def _check_signed_fits(field, count):
    if count >= 64:
        return
    lo = -(1 << (count - 1))
    hi = (1 << (count - 1)) - 1
    if field < lo or field > hi:
        raise ScribeFormatError(f"Value does not fit in the signed {count}-bit range [{lo}, {hi}].")


def get_bits(raw, offset, count):
    """Extracts ``count`` bits at ``offset`` from a 32-bit value, right-aligned."""
    _check_range(32, offset, count)
    return (raw >> offset) & mask_uint32(count)


def get_bits64(raw, offset, count):
    """Extracts ``count`` bits at ``offset`` from a 64-bit value, right-aligned."""
    _check_range(64, offset, count)
    return (raw >> offset) & mask_uint64(count)


def set_bits(raw, offset, count, field):
    """Replaces ``count`` bits at ``offset`` in a 32-bit value; ``field`` must fit."""
    _check_range(32, offset, count)
    _check_fits(field, count, mask_uint32(count))
    mask = mask_uint32(count) << offset
    return ((raw & ~mask) | ((field << offset) & mask)) & 0xFFFFFFFF


def set_bits64(raw, offset, count, field):
    """Replaces ``count`` bits at ``offset`` in a 64-bit value; ``field`` must fit."""
    _check_range(64, offset, count)
    _check_fits(field, count, mask_uint64(count))
    mask = mask_uint64(count) << offset
    return (raw & ~mask) | ((field << offset) & mask)


def get_signed_bits(raw, offset, count):
    """Extracts a signed (two's complement, sign-extended) field from a 32-bit value."""
    _check_range(32, offset, count)
    field = (raw >> offset) & mask_uint32(count)
    if count < 32 and (field & (1 << (count - 1))) != 0:
        field -= 1 << count
    return field


def get_signed_bits64(raw, offset, count):
    """Extracts a signed (two's complement, sign-extended) field from a 64-bit value."""
    _check_range(64, offset, count)
    field = (raw >> offset) & mask_uint64(count)
    if count < 64 and (field & (1 << (count - 1))) != 0:
        field -= 1 << count
    return field


def set_signed_bits(raw, offset, count, field):
    """Replaces a signed field in a 32-bit value; ``field`` must fit the signed range."""
    _check_range(32, offset, count)
    _check_signed_fits(field, count)
    mask = mask_uint32(count) << offset
    return ((raw & ~mask) | (((field & mask_uint32(count)) << offset) & mask)) & 0xFFFFFFFF


def set_signed_bits64(raw, offset, count, field):
    """Replaces a signed field in a 64-bit value; ``field`` must fit the signed range."""
    _check_range(64, offset, count)
    _check_signed_fits(field, count)
    mask = mask_uint64(count) << offset
    return (raw & ~mask) | (((field & mask_uint64(count)) << offset) & mask)


def pack_uint32(*fields):
    """Packs consecutive unsigned fields into a 32-bit value, first field at bit 0.
    Each field is a ``(value, width)`` pair."""
    packed = 0
    offset = 0
    for value, width in fields:
        if not isinstance(width, int) or isinstance(width, bool) or offset + width > 32:
            raise ScribeFormatError(f"Field width {width} at offset {offset} exceeds the 32-bit unit.")
        _check_fits(value, width, mask_uint32(width))
        packed |= (value << offset) & 0xFFFFFFFF
        offset += width
    return packed & 0xFFFFFFFF


def pack_uint64(*fields):
    """Packs consecutive unsigned fields into a 64-bit value, first field at bit 0.
    Each field is a ``(value, width)`` pair."""
    packed = 0
    offset = 0
    for value, width in fields:
        if not isinstance(width, int) or isinstance(width, bool) or offset + width > 64:
            raise ScribeFormatError(f"Field width {width} at offset {offset} exceeds the 64-bit unit.")
        _check_fits(value, width, mask_uint64(width))
        packed |= value << offset
        offset += width
    return packed


def unpack_uint32(raw, *widths):
    """Unpacks consecutive unsigned fields from a 32-bit value, first width at bit 0."""
    values = []
    offset = 0
    for width in widths:
        if not isinstance(width, int) or isinstance(width, bool) or offset + width > 32:
            raise ScribeFormatError(f"Field width {width} at offset {offset} exceeds the 32-bit unit.")
        values.append(0 if width == 0 else get_bits(raw, offset, width))
        offset += width
    return values


def unpack_uint64(raw, *widths):
    """Unpacks consecutive unsigned fields from a 64-bit value, first width at bit 0."""
    values = []
    offset = 0
    for width in widths:
        if not isinstance(width, int) or isinstance(width, bool) or offset + width > 64:
            raise ScribeFormatError(f"Field width {width} at offset {offset} exceeds the 64-bit unit.")
        values.append(0 if width == 0 else get_bits64(raw, offset, width))
        offset += width
    return values
