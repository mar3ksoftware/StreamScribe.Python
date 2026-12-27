"""JSON projection of models (mirrors ``ScribeJson`` in .NET): member names
become property names in declaration order; when-gated members are omitted
when false; optional members are omitted when equal to the type default and
default when absent; unknown/read-missing properties are lenient (JSON is
self-describing). Unions are ``{"tag": "<CaseName>", "value": {...}}``;
bytes are base64; enums are numbers; guid/datetime/timespan/
datetimeoffset/char are strings; non-finite floats and converter members
raise ``ScribeFormatError``.

Python value shapes follow the library adaptations: ``datetime`` members
are timezone-aware UTC datetimes, ``guid`` members are ``uuid.UUID``,
``decimal`` members are ``decimal.Decimal``, ``timespan`` is int ticks and
``datetimeoffset`` is :class:`~.primitives.ScribeDateTimeOffset`. Decimals cross
as JSON numbers (integral values as integers), which is exact in CPython
for values whose decimal-text round-trips through ``float`` only when the
JSON number itself is read back as ``Decimal`` from the literal text —
``deserialize_json`` parses numbers with ``parse_float=Decimal`` so decimal
text is preserved exactly.
"""

import base64
import binascii
import json
import math
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .errors import ScribeFormatError
from .model import _resolve_model, sort_fields
from .primitives import ScribeDateTimeOffset, EPOCH, default_value_for, get_member, underlying_of
from .types import field_from_dict, type_options_from_dict, union_from_dict
from .when import evaluate_when, get_when

_EPOCH_0001 = datetime(1, 1, 1)
_REF_TYPES = ("string", "bytes", "array", "model", "union")


def _fields(model):
    return [field_from_dict(f) if isinstance(f, dict) else f for f in sort_fields(model.fields)]


def _type_of(t):
    return type_options_from_dict(t) if isinstance(t, dict) else t


def _short_name(full_name):
    return str(full_name).rsplit(".", 1)[-1]


def _throw_if_converter(t, field, label):
    if getattr(t, "converter", None) is not None or (field is not None and getattr(field, "converter_name", None) is not None) or t.type == "custom":
        raise ScribeFormatError(f"Member '{label}' uses a converter, which JSON serialization does not support.")


def _null_member(label):
    return ScribeFormatError(f"Member '{label}' is null.")


def _is_default(value, t):
    fallback = default_value_for(t)
    if value is None:
        return fallback is None
    if t.type == "bytes":
        return len(bytes(value)) == 0
    if t.type == "array":
        return isinstance(value, (list, tuple)) and len(value) == 0
    return value == fallback


# ---------------------------------------------------------------------------
# Scalar conversions to/from JSON shapes
# ---------------------------------------------------------------------------

def _format_timespan(ticks):
    """Formats .NET ticks as an invariant TimeSpan "c" string (e.g. "1.02:03:04.5")."""
    sign = "-" if ticks < 0 else ""
    rest = abs(int(ticks))
    frac, rest = rest % 10_000_000, rest // 10_000_000
    seconds, rest = rest % 60, rest // 60
    minutes, rest = rest % 60, rest // 60
    hours, days = rest % 24, rest // 24
    frac_text = "" if frac == 0 else "." + f"{frac:07d}".rstrip("0")
    day_text = f"{days}." if days else ""
    return f"{sign}{day_text}{hours:02d}:{minutes:02d}:{seconds:02d}{frac_text}"


def _parse_timespan(text, label):
    match = re.match(r"^(-)?(?:(\d+)\.)?(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d{1,7}))?$", text.strip())
    if not match:
        raise ScribeFormatError(f"Member '{label}' must be a TimeSpan string.")
    sign = -1 if match.group(1) else 1
    days = int(match.group(2) or 0)
    total_seconds = ((days * 24 + int(match.group(3))) * 60 + int(match.group(4))) * 60 + int(match.group(5))
    frac = int((match.group(6) or "").ljust(7, "0") or "0")
    return sign * (total_seconds * 10_000_000 + frac)


def _format_datetime(value):
    if isinstance(value, datetime):
        moment = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        moment = moment.astimezone(timezone.utc)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        moment = EPOCH + timedelta(milliseconds=value)
    else:
        raise ScribeFormatError("datetime member must be a datetime value.")
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}T"
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}.{moment.microsecond * 10:07d}Z"
    )


def _parse_datetime(text, label):
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        raise ScribeFormatError(f"Member '{label}' must be an ISO 8601 date-time string.")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _dto_parts(value, label):
    """(clock ticks, offset minutes) for a datetimeoffset value in any accepted shape."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            offset_minutes = 0
            local = value
        else:
            offset_minutes = int((value.utcoffset() or timedelta(0)).total_seconds() // 60)
            local = value.replace(tzinfo=None)
        delta = local - _EPOCH_0001
        return (delta.days * 86_400 + delta.seconds) * 10_000_000 + delta.microseconds * 10, offset_minutes
    if isinstance(value, dict):
        ticks = value.get("ticks", value.get("Ticks"))
        offset_minutes = value.get("offset_minutes", value.get("offsetMinutes", value.get("OffsetMinutes")))
    elif isinstance(value, (tuple, list)) and len(value) == 2:
        ticks, offset_minutes = value
    else:
        ticks = getattr(value, "ticks", None)
        offset_minutes = getattr(value, "offset_minutes", getattr(value, "offsetMinutes", None))
    if ticks is None or offset_minutes is None:
        raise ScribeFormatError(f"Member '{label}' must be a datetimeoffset value.")
    return int(ticks), int(offset_minutes)


def _format_datetimeoffset(value, label):
    ticks, offset_minutes = _dto_parts(value, label)
    sign = "-" if ticks < 0 else ""
    total_seconds, frac = divmod(abs(ticks), 10_000_000)
    local = _EPOCH_0001 + timedelta(seconds=total_seconds)
    off_sign = "-" if offset_minutes < 0 else "+"
    off_abs = abs(offset_minutes)
    return (
        f"{sign}{local.year:04d}-{local.month:02d}-{local.day:02d}T"
        f"{local.hour:02d}:{local.minute:02d}:{local.second:02d}.{frac:07d}"
        f"{off_sign}{off_abs // 60:02d}:{off_abs % 60:02d}"
    )


def _parse_datetimeoffset(text, label):
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        raise ScribeFormatError(f"Member '{label}' must be an ISO 8601 date-time string.")
    if moment.tzinfo is None:
        offset_minutes = 0
        local = moment
    else:
        offset_minutes = int((moment.utcoffset() or timedelta(0)).total_seconds() // 60)
        local = moment.replace(tzinfo=None)
    delta = local - _EPOCH_0001
    ticks = (delta.days * 86_400 + delta.seconds) * 10_000_000 + delta.microseconds * 10
    return ScribeDateTimeOffset(ticks, offset_minutes)


def _write_scalar(t, value, label):
    scalar = underlying_of(t)
    v = value
    if v is None:
        raise _null_member(label)

    if scalar == "bool":
        if not isinstance(v, bool):
            raise ScribeFormatError(f"Member '{label}' must be a boolean.")
        return v
    if scalar in ("byte", "sbyte", "int16", "uint16", "int32", "uint32", "int64", "uint64"):
        if isinstance(v, bool) or not isinstance(v, int):
            raise ScribeFormatError(f"Member '{label}' must be an integer.")
        return v
    if scalar in ("float16", "float32", "float64"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ScribeFormatError(f"Member '{label}' must be a number.")
        number = float(v)
        if not math.isfinite(number):
            raise ScribeFormatError(f"Member '{label}' has a non-finite floating-point value, which JSON cannot represent.")
        return number
    if scalar == "char":
        text = v if isinstance(v, str) else chr(int(v) & 0xFFFF)
        if len(text) != 1:
            raise ScribeFormatError(f"Member '{label}' must be a single-character string.")
        return text
    if scalar == "guid":
        try:
            return str(v if isinstance(v, uuid.UUID) else uuid.UUID(str(v)))
        except (ValueError, AttributeError, TypeError):
            raise ScribeFormatError(f"Member '{label}' must be a GUID string.")
    if scalar == "datetime":
        return _format_datetime(v)
    if scalar == "timespan":
        if isinstance(v, bool) or not isinstance(v, int):
            raise ScribeFormatError(f"Member '{label}' must be integer ticks.")
        return _format_timespan(v)
    if scalar == "datetimeoffset":
        return _format_datetimeoffset(v, label)
    if scalar == "decimal":
        if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
            raise ScribeFormatError(f"Member '{label}' must be a decimal value.")
        dec = v if isinstance(v, Decimal) else Decimal(str(v))
        if not dec.is_finite():
            raise ScribeFormatError(f"Member '{label}' has a non-finite decimal value, which JSON cannot represent.")
        return int(dec) if dec == dec.to_integral_value() else dec
    raise ScribeFormatError(f"Member '{label}' has unsupported type '{scalar}'.")


def _read_scalar(t, json_value, label):
    scalar = underlying_of(t)
    if scalar == "bool":
        if not isinstance(json_value, bool):
            raise ScribeFormatError(f"Member '{label}' must be a JSON boolean.")
        return json_value
    if scalar in ("byte", "sbyte", "int16", "uint16", "int32", "uint32", "int64", "uint64"):
        if isinstance(json_value, bool) or not isinstance(json_value, int):
            raise ScribeFormatError(f"Member '{label}' must be an integer.")
        return json_value
    if scalar in ("float16", "float32", "float64"):
        if isinstance(json_value, bool) or not isinstance(json_value, (int, float, Decimal)):
            raise ScribeFormatError(f"Member '{label}' must be a JSON number.")
        return float(json_value)
    if scalar == "char":
        if not isinstance(json_value, str) or len(json_value) != 1:
            raise ScribeFormatError(f"Member '{label}' must be a single-character string.")
        return json_value
    if scalar == "guid":
        if not isinstance(json_value, str):
            raise ScribeFormatError(f"Member '{label}' must be a GUID string.")
        try:
            return uuid.UUID(json_value)
        except ValueError:
            raise ScribeFormatError(f"Member '{label}' must be a GUID string.")
    if scalar == "datetime":
        if not isinstance(json_value, str):
            raise ScribeFormatError(f"Member '{label}' must be an ISO 8601 date-time string.")
        return _parse_datetime(json_value, label)
    if scalar == "timespan":
        if not isinstance(json_value, str):
            raise ScribeFormatError(f"Member '{label}' must be a TimeSpan string.")
        return _parse_timespan(json_value, label)
    if scalar == "datetimeoffset":
        if not isinstance(json_value, str):
            raise ScribeFormatError(f"Member '{label}' must be an ISO 8601 date-time string.")
        return _parse_datetimeoffset(json_value, label)
    if scalar == "decimal":
        if isinstance(json_value, bool) or not isinstance(json_value, (int, float, Decimal)):
            raise ScribeFormatError(f"Member '{label}' must be a JSON number in decimal range.")
        return json_value if isinstance(json_value, Decimal) else Decimal(str(json_value))
    raise ScribeFormatError(f"Member '{label}' has unsupported type '{scalar}'.")


def _read_base64(json_value, label):
    if not isinstance(json_value, str):
        raise ScribeFormatError(f"Member '{label}' must be a base64 string.")
    try:
        return base64.b64decode(json_value, validate=True)
    except (binascii.Error, ValueError):
        raise ScribeFormatError(f"Member '{label}' must be a base64 string.")


# ---------------------------------------------------------------------------
# Model walk (write)
# ---------------------------------------------------------------------------

def _write_value(t, value, label):
    t = _type_of(t)
    _throw_if_converter(t, t if hasattr(t, "converter_name") else None, label)
    v = default_value_for(t) if value is None else value
    # ``value is None`` arrives here only for absent members; explicit None in
    # the source object is indistinguishable via get_member, so treat absent
    # as default (lenient) rather than the .NET strict null. Nested models
    # are the exception below.
    if t.type == "string":
        if not isinstance(v, str):
            raise ScribeFormatError(f"Member '{label}' must be a string.")
        return v
    if t.type == "bytes":
        return base64.b64encode(bytes(v)).decode("ascii")
    if t.type == "array":
        element = _type_of(t.element)
        return [_write_element(element, item, label) for item in v]
    if t.type == "model":
        if v is None:
            raise ScribeFormatError(f"Member '{label}' is null. Nested model members must be non-null when serializing to JSON.")
        return _write_model(_resolve_model(t.model), v)
    if t.type == "union":
        if v is None:
            raise ScribeFormatError(f"Member '{label}' is null. Nested model members must be non-null when serializing to JSON.")
        return _write_union(_resolve_union(t.union), v, label)
    if t.type == "custom":
        raise ScribeFormatError(f"Member '{label}' uses a converter, which JSON serialization does not support.")
    return _write_scalar(t, v, label)


def _write_element(t, value, label):
    t = _type_of(t)
    _throw_if_converter(t, None, label)
    if value is None:
        raise _null_member(label)
    if t.type == "string":
        if not isinstance(value, str):
            raise ScribeFormatError(f"Member '{label}' must be a string.")
        return value
    if t.type == "bytes":
        return base64.b64encode(bytes(value)).decode("ascii")
    if t.type == "array":
        element = _type_of(t.element)
        return [_write_element(element, item, label) for item in value]
    if t.type == "model":
        return _write_model(_resolve_model(t.model), value)
    if t.type == "union":
        return _write_union(_resolve_union(t.union), value, label)
    if t.type == "custom":
        raise ScribeFormatError(f"Member '{label}' uses a converter, which JSON serialization does not support.")
    return _write_scalar(t, value, label)


def _write_model(model, value):
    out = {}
    for field in _fields(model):
        label = f"{model.name}.{field.name}"
        _throw_if_converter(field, field, label)
        if field.when is not None and not evaluate_when(get_when(field, model), value):
            continue
        raw = get_member(value, field.name)
        if field.optional and _is_default(raw, field):
            continue
        out[field.name] = _write_value(field, raw, label)
    return out


def _resolve_union(union):
    return union_from_dict(union) if isinstance(union, dict) else union


def _union_parts(union, value, label):
    """(tag, case_model, case_value) for a union runtime value (dict or UnionValue)."""
    if isinstance(value, dict):
        tag = value.get("tag")
        case_value = value.get("value")
    else:
        tag = getattr(value, "tag", None)
        case_value = getattr(value, "value", None)
    if not isinstance(tag, int) or isinstance(tag, bool) or tag not in union.cases:
        raise ScribeFormatError(f"Member '{label}' has unknown union tag {tag!r} for union '{union.name}'.")
    model = union.cases[tag]
    model = _resolve_model(model) if isinstance(model, dict) else model
    return tag, model, case_value if case_value is not None else {}


def _write_union(union, value, label):
    _tag, case_model, case_value = _union_parts(union, value, label)
    return {"tag": _short_name(case_model.name), "value": _write_model(case_model, case_value)}


# ---------------------------------------------------------------------------
# Model walk (read)
# ---------------------------------------------------------------------------

def _read_value(t, json_value, label):
    t = _type_of(t)
    _throw_if_converter(t, t if hasattr(t, "converter_name") else None, label)
    if json_value is None:
        if t.type in _REF_TYPES:
            return None
        raise ScribeFormatError(f"Member '{label}' must not be null.")
    if t.type == "string":
        if not isinstance(json_value, str):
            raise ScribeFormatError(f"Member '{label}' must be a string.")
        return json_value
    if t.type == "bytes":
        return _read_base64(json_value, label)
    if t.type == "array":
        if not isinstance(json_value, list):
            raise ScribeFormatError(f"Member '{label}' must be a JSON array.")
        element = _type_of(t.element)
        return [_read_element(element, item, label) for item in json_value]
    if t.type == "model":
        return _read_model(_resolve_model(t.model), _as_object(json_value, label))
    if t.type == "union":
        return _read_union(_resolve_union(t.union), _as_object(json_value, label), label)
    if t.type == "custom":
        raise ScribeFormatError(f"Member '{label}' uses a converter, which JSON serialization does not support.")
    return _read_scalar(t, json_value, label)


def _read_element(t, json_value, label):
    t = _type_of(t)
    _throw_if_converter(t, None, label)
    if json_value is None:
        if t.type in _REF_TYPES:
            return None
        raise ScribeFormatError(f"Member '{label}' must not be null.")
    if t.type == "string":
        if not isinstance(json_value, str):
            raise ScribeFormatError(f"Member '{label}' must be a string.")
        return json_value
    if t.type == "bytes":
        return _read_base64(json_value, label)
    if t.type == "array":
        if not isinstance(json_value, list):
            raise ScribeFormatError(f"Member '{label}' must be a JSON array.")
        element = _type_of(t.element)
        return [_read_element(element, item, label) for item in json_value]
    if t.type == "model":
        return _read_model(_resolve_model(t.model), _as_object(json_value, label))
    if t.type == "union":
        return _read_union(_resolve_union(t.union), _as_object(json_value, label), label)
    if t.type == "custom":
        raise ScribeFormatError(f"Member '{label}' uses a converter, which JSON serialization does not support.")
    return _read_scalar(t, json_value, label)


def _as_object(json_value, label):
    if not isinstance(json_value, dict):
        raise ScribeFormatError(f"Member '{label}' must be a JSON object.")
    return json_value


def _read_model(model, json_value):
    out = {}
    fields = _fields(model)
    for field in fields:
        out[field.name] = default_value_for(field)
    for field in fields:
        if field.name not in json_value:
            continue
        out[field.name] = _read_value(field, json_value[field.name], f"{model.name}.{field.name}")
    return out


def _read_union(union, json_value, label):
    tag = json_value.get("tag")
    if not isinstance(tag, str):
        raise ScribeFormatError(f"Union '{label}' is missing its \"tag\" property.")
    match_tag = None
    case_model = None
    for key, model in union.cases.items():
        model = _resolve_model(model) if isinstance(model, dict) else model
        if _short_name(model.name) == tag:
            match_tag = int(key)
            case_model = model
            break
    if case_model is None:
        raise ScribeFormatError(f"Unknown union case '{tag}' for '{union.name}'.")
    if "value" not in json_value:
        raise ScribeFormatError(f"Union case '{tag}' is missing its \"value\" property.")
    return {"tag": match_tag, "value": _read_model(case_model, _as_object(json_value["value"], label))}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def serialize_json(model, value, indented=False):
    """Serializes a model value to JSON text (see the module docstring for
    the mapping). ``model`` may be a ModelDef/dict or a UnionDef.
    Raises ``ScribeFormatError`` for converter members, null nested
    members, and non-finite floats/decimals."""
    if value is None:
        raise ScribeFormatError("serialize_json expects a non-null model value.")
    if isinstance(model, dict) and "cases" in model:
        projected = _write_union(_resolve_union(model), value, model.get("name", "union"))
    elif hasattr(model, "cases") and not hasattr(model, "fields"):
        projected = _write_union(_resolve_union(model), value, model.name)
    else:
        projected = _write_model(_resolve_model(model), value)

    def _default(obj):  # Decimal fallback for non-integral decimals nested in structures.
        if isinstance(obj, Decimal):
            return int(obj) if obj == obj.to_integral_value() else float(obj)
        raise TypeError(f"not JSON serializable: {type(obj).__name__}")

    return json.dumps(projected, ensure_ascii=False, indent=2 if indented else None, default=_default)


def deserialize_json(model, json_text):
    """Deserializes JSON text (or UTF-8 bytes) into a model value dict.
    Literal ``null`` JSON yields ``None``. Unknown properties are ignored;
    missing properties keep type defaults. Numbers parse with
    ``parse_float=Decimal`` so decimal members keep their exact text.
    Raises ``ScribeFormatError`` on malformed JSON or shape mismatches."""
    if isinstance(json_text, (bytes, bytearray)):
        text = bytes(json_text).decode("utf-8")
    else:
        text = json_text
    try:
        parsed = json.loads(text, parse_float=Decimal)
    except (json.JSONDecodeError, TypeError, ValueError) as ex:
        raise ScribeFormatError(f"Invalid JSON: {ex}")
    if parsed is None:
        return None
    if isinstance(model, dict) and "cases" in model:
        return _read_union(_resolve_union(model), _as_object(parsed, model.get("name", "union")), model.get("name", "union"))
    if hasattr(model, "cases") and not hasattr(model, "fields"):
        return _read_union(_resolve_union(model), _as_object(parsed, model.name), model.name)
    return _read_model(_resolve_model(model), _as_object(parsed, getattr(model, "name", "model")))
