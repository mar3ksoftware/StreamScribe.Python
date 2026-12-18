"""Bit-packed field groups (WIRE-SPEC section 6): members sharing one order
pack into a single 8/16/32/64-bit unit at their offsets."""

from .errors import ScribeFormatError
from .primitives import get_member, is_signed_scalar, to_big_int_field, underlying_of
from .types import resolve_endian


def _storage_bits(group):
    max_end = 0
    for f in group:
        max_end = max(max_end, (f.bit_offset or 0) + (f.bit_width or 0))
    return 8 if max_end <= 8 else 16 if max_end <= 16 else 32 if max_end <= 32 else 64


def write_bit_group(writer, group, value, model):
    """Pack a group of same-order bit fields into one 8/16/32/64-bit unit and write it, range-checking each member."""
    endian = resolve_endian(group[0], model)
    unit_bits = _storage_bits(group)
    unit = 0
    for field in group:
        width = field.bit_width or 0
        offset = field.bit_offset or 0
        if field.type == "bool":
            raw = 1 if get_member(value, field.name) else 0
        else:
            scalar = underlying_of(field)
            raw = to_big_int_field(get_member(value, field.name), field.name)
            if is_signed_scalar(scalar):
                lo = -(1 << (width - 1))
                hi = (1 << (width - 1)) - 1
                if raw < lo or raw > hi:
                    raise ScribeFormatError(
                        f"Bit field '{field.name}' value {raw} does not fit in {width} signed bit(s)."
                    )
            else:
                hi = (1 << width) - 1
                if raw < 0 or raw > hi:
                    raise ScribeFormatError(
                        f"Bit field '{field.name}' value {raw} does not fit in {width} unsigned bit(s)."
                    )
        unit |= (raw & ((1 << width) - 1)) << offset
    if unit_bits == 8:
        writer.write_uint8(unit)
    elif unit_bits == 16:
        writer.write_uint16(unit, endian)
    elif unit_bits == 32:
        writer.write_uint32(unit, endian)
    else:
        writer.write_uint64(unit, endian)


def read_bit_group(reader, group, model, obj):
    """Read one packed bit-field unit and distribute its members into the result object, sign-extending signed members."""
    endian = resolve_endian(group[0], model)
    unit_bits = _storage_bits(group)
    if unit_bits == 8:
        unit = reader.read_uint8()
    elif unit_bits == 16:
        unit = reader.read_uint16(endian)
    elif unit_bits == 32:
        unit = reader.read_uint32(endian)
    else:
        unit = reader.read_uint64(endian)
    for field in group:
        width = field.bit_width or 0
        offset = field.bit_offset or 0
        raw = (unit >> offset) & ((1 << width) - 1)
        scalar = underlying_of(field)
        if field.type != "bool" and is_signed_scalar(scalar) and width >= 1 and raw >= (1 << (width - 1)):
            raw -= 1 << width
        if field.type == "bool":
            obj[field.name] = raw != 0
        else:
            obj[field.name] = raw


def validate_bit_field(field, model_name):
    """Validate a bit-field member's offset/width and option combination, raising `ScribeFormatError` when invalid."""
    width = field.bit_width or 0
    offset = field.bit_offset or 0
    if width < 1 or offset < 0 or offset + width > 64:
        raise ScribeFormatError(
            f"Bit field '{field.name}' in model '{model_name}' has invalid offset/width ({offset}+{width})."
        )
    if field.type == "bool" and width != 1:
        raise ScribeFormatError(
            f"Bit field '{field.name}' in model '{model_name}': bool bit fields are exactly 1 bit."
        )
    if field.optional or field.count_from is not None or field.when is not None or (field.pad_after or 0) != 0:
        raise ScribeFormatError(
            f"Bit field '{field.name}' in model '{model_name}' takes no optional/CountFrom/When/PadAfter options."
        )
