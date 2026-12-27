"""Scalar (fixed-width and formatted-integer) member codecs, including
ScribeFormat handling (WIRE-SPEC sections 2-3) and CLR-style defaults
for absent conditional/optional members.

Python value adaptations: int64/uint64/timespan are ``int``; ``datetime``
members are timezone-aware ``datetime`` (UTC); ``guid`` members are
``uuid.UUID``; ``decimal`` members are ``decimal.Decimal``.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import NamedTuple

from .errors import ScribeFormatError

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_EPOCH_0001 = datetime(1, 1, 1)


class ScribeDateTimeOffset(NamedTuple):
    """UTC ticks (int64 since 0001-01-01) + offset minutes (int16) — WIRE-SPEC section 2."""

    ticks: int
    offset_minutes: int


def get_member(obj, name):
    """Reads a member value from a dict or an attribute object (missing -> None)."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def to_number_value(value, label):
    """Coerce a numeric (int/float) value, rejecting bool and non-numbers with `ScribeFormatError`."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScribeFormatError(f"{label} expects a number value, got {type(value).__name__}.")
    return value


def to_big_value(value, label):
    """Coerce a numeric value to int when integral (non-integral floats pass through for the writer's precise integer check)."""
    if isinstance(value, bool):
        raise ScribeFormatError(f"{label} expects a number value, got bool.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, float):
        return value  # the writer's integer check rejects it with a precise message
    raise ScribeFormatError(f"{label} expects a number value, got {type(value).__name__}.")


_SIGNED_SCALARS = frozenset({"sbyte", "int16", "int32", "int64"})


def is_signed_scalar(type_name):
    """Whether a scalar type name is a signed integer kind."""
    return type_name in _SIGNED_SCALARS


def is_integral_scalar(type_name):
    """Whether a scalar type name is an integral kind (the only kinds that accept an integer format)."""
    return type_name in ("byte", "sbyte", "int16", "uint16", "int32", "uint32", "int64", "uint64")


def underlying_of(t):
    """The scalar kind a type encodes as (the enum underlying kind for enums)."""
    return t.enum_type.underlying if t.type == "enum" and t.enum_type is not None else t.type


def _float_value(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScribeFormatError(f"{label} expects a number value, got {type(value).__name__}.")
    return float(value)


def _datetime_to_ms(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        delta = value.astimezone(timezone.utc) - EPOCH
        return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


def _ms_to_datetime(ms):
    return EPOCH + timedelta(milliseconds=int(ms))


def _ticks_from_datetime(value):
    """(UTC ticks since 0001-01-01, offset minutes) for a datetime, .NET-style."""
    if value.tzinfo is None:
        local = value
        offset_minutes = 0
    else:
        offset = value.utcoffset() or timedelta(0)
        offset_minutes = int(offset.total_seconds() // 60)
        local = value.replace(tzinfo=None)
    delta = local - _EPOCH_0001
    ticks = (delta.days * 86_400 + delta.seconds) * 10_000_000 + delta.microseconds * 10
    return ticks, offset_minutes


def write_primitive(writer, t, value, endian):
    """Write one scalar (or formatted-integer) value according to its type options."""
    scalar = underlying_of(t)
    fmt = t.format or "default"
    label = f"member of type {scalar}"

    if fmt != "default":
        if not is_integral_scalar(scalar):
            raise ScribeFormatError(f"Format '{fmt}' is only valid on integral members, not '{scalar}'.")
        num = to_number_value(value, label)
        if fmt == "uint24":
            writer.write_uint24(num, endian); return
        if fmt == "int24":
            writer.write_int24(num, endian); return
        if fmt == "uint48":
            writer.write_uint48(to_big_value(value, label), endian); return
        if fmt == "int48":
            writer.write_int48(to_big_value(value, label), endian); return
        if fmt == "varUInt32":
            if num < 0:
                raise ScribeFormatError(f"VarUInt32 {label} cannot be negative ({num}).")
            writer.write_var_uint32(num)
            return
        if fmt == "varInt32":
            writer.write_var_int32(num); return
        if fmt == "sevenBit":
            writer.write_seven_bit_encoded_int(num); return
        raise ScribeFormatError(f"Unknown integer format '{fmt}'.")

    if scalar == "bool":
        writer.write_boolean(bool(value)); return
    if scalar == "byte":
        writer.write_uint8(to_number_value(value, label)); return
    if scalar == "sbyte":
        writer.write_uint8(to_number_value(value, label) & 0xFF); return
    if scalar == "int16":
        writer.write_int16(to_number_value(value, label), endian); return
    if scalar == "uint16":
        writer.write_uint16(to_number_value(value, label), endian); return
    if scalar == "char":
        if isinstance(value, str) and len(value) > 0:
            cp = ord(value[0])
            unit = cp if cp <= 0xFFFF else 0xD800 + ((cp - 0x10000) >> 10)
        else:
            unit = to_number_value(value, label) & 0xFFFF
        writer.write_char_code_unit(unit, endian); return
    if scalar == "int32":
        writer.write_int32(to_number_value(value, label), endian); return
    if scalar == "uint32":
        writer.write_uint32(to_number_value(value, label), endian); return
    if scalar == "int64":
        writer.write_int64(to_big_value(value, label), endian); return
    if scalar == "uint64":
        writer.write_uint64(to_big_value(value, label), endian); return
    if scalar == "float16":
        writer.write_float16(_float_value(value, label), endian); return
    if scalar == "float32":
        writer.write_single(_float_value(value, label), endian); return
    if scalar == "float64":
        writer.write_double(_float_value(value, label), endian); return
    if scalar == "guid":
        writer.write_guid(value); return
    if scalar == "datetime":
        ms = _datetime_to_ms(value)
        if ms is None or (isinstance(ms, float) and ms != ms):
            raise ScribeFormatError(f"datetime expects a datetime (or Unix-ms number), got {value!r}.")
        writer.write_int64(int(ms), endian); return
    if scalar == "timespan":
        writer.write_time_span(to_big_value(value, label), endian); return
    if scalar == "datetimeoffset":
        writer.write_date_time_offset(value, endian); return
    if scalar == "decimal":
        writer.write_decimal(value, endian); return
    raise ScribeFormatError(f"Unsupported scalar type '{scalar}'.")


def read_primitive(reader, t, endian):
    """Read one scalar (or formatted-integer) value written by `write_primitive`."""
    scalar = underlying_of(t)
    fmt = t.format or "default"

    if fmt != "default":
        if not is_integral_scalar(scalar):
            raise ScribeFormatError(f"Format '{fmt}' is only valid on integral members, not '{scalar}'.")
        if fmt == "uint24":
            return reader.read_uint24(endian)
        if fmt == "int24":
            return reader.read_int24(endian)
        if fmt == "uint48":
            return reader.read_uint48(endian)
        if fmt == "int48":
            return reader.read_int48(endian)
        if fmt == "varUInt32":
            return reader.read_var_uint32()
        if fmt == "varInt32":
            return reader.read_var_int32()
        if fmt == "sevenBit":
            return reader.read_seven_bit_encoded_int()
        raise ScribeFormatError(f"Unknown integer format '{fmt}'.")

    if scalar == "bool":
        return reader.read_boolean()
    if scalar == "byte":
        return reader.read_uint8()
    if scalar == "sbyte":
        b = reader.read_uint8()
        return b if b < 128 else b - 256
    if scalar == "int16":
        return reader.read_int16(endian)
    if scalar == "uint16":
        return reader.read_uint16(endian)
    if scalar == "char":
        return chr(reader.read_char_code_unit(endian))
    if scalar == "int32":
        return reader.read_int32(endian)
    if scalar == "uint32":
        return reader.read_uint32(endian)
    if scalar == "int64":
        return reader.read_int64(endian)
    if scalar == "uint64":
        return reader.read_uint64(endian)
    if scalar == "float16":
        return reader.read_float16(endian)
    if scalar == "float32":
        return reader.read_single(endian)
    if scalar == "float64":
        return reader.read_double(endian)
    if scalar == "guid":
        return reader.read_guid()
    if scalar == "datetime":
        return reader.read_date_time(endian)
    if scalar == "timespan":
        return reader.read_time_span(endian)
    if scalar == "datetimeoffset":
        return reader.read_date_time_offset(endian)
    if scalar == "decimal":
        return reader.read_decimal(endian)
    raise ScribeFormatError(f"Unsupported scalar type '{scalar}'.")


def default_value_for(t):
    """The CLR-style default for a member type, used for absent when-gated and trailing optional members."""
    if t.type == "bool":
        return False
    if t.type in ("byte", "sbyte", "int16", "uint16", "int32", "uint32",
                  "int64", "uint64", "timespan", "float16", "float32", "float64"):
        return 0
    if t.type == "char":
        return "\0"
    if t.type == "guid":
        import uuid
        return uuid.UUID(int=0)
    if t.type == "datetime":
        return EPOCH
    if t.type == "datetimeoffset":
        return ScribeDateTimeOffset(0, 0)
    if t.type == "decimal":
        return Decimal(0)
    if t.type == "string":
        return ""
    if t.type == "bytes":
        return b""
    if t.type == "array":
        return []
    if t.type == "enum":
        return 0
    return None if t.type != "custom" else None


def to_big_int_field(value, label):
    """Coerce a bit-field value to int, raising `ScribeFormatError` for non-integers."""
    if isinstance(value, bool):
        raise ScribeFormatError(f"Bit field '{label}' expects an integer value, got {value!r}.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ScribeFormatError(f"Bit field '{label}' expects an integer value, got {value!r}.")
