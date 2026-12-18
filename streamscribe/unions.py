"""Polymorphic unions (WIRE-SPEC section 9): VarUInt32 tag + case payload.
Serialize and deserialize through the union root, never a case type."""

from .errors import DEFAULT_MAX_ARRAY_LENGTH, ScribeFormatError
from .model import _options_max_length, read_model, write_model
from .options import resolve_options
from .reader import WireReader
from .types import CodecContext, UnionDef, UnionValue, union_from_dict
from .writer import WireWriter


def _resolve_union(union):
    if isinstance(union, UnionDef):
        return union
    if isinstance(union, dict):
        return union_from_dict(union)
    raise ScribeFormatError(f"Expected a union definition, got {union!r}.")


def _unwrap(value):
    if isinstance(value, UnionValue):
        return value.tag, value.value
    if isinstance(value, dict):
        return value.get("tag"), value.get("value")
    return getattr(value, "tag", None), getattr(value, "value", None)


def serialize_union(union, value, options=None):
    """Serializes a union value ({'tag':…, 'value':…}) against a UnionDef."""
    union = _resolve_union(union)
    tag, inner = _unwrap(value)
    case_model = union.cases.get(tag)
    if case_model is None:
        raise ScribeFormatError(f"Unknown union tag {tag} for union '{union.name}'.")
    writer = WireWriter()
    writer.write_var_uint32(tag)
    write_model(writer, case_model, inner, CodecContext(options=resolve_options(options), depth=1))
    return writer.to_bytes()


def deserialize_union(union, data, options=None):
    """Deserializes a union value against a UnionDef; returns {"tag":…, "value":…}."""
    union = _resolve_union(union)
    reader = WireReader(data, _options_max_length(options))
    tag = reader.read_var_uint32()
    case_model = union.cases.get(tag)
    if case_model is None:
        raise ScribeFormatError(f"Unknown union tag {tag} for union '{union.name}'.")
    value = read_model(reader, case_model, CodecContext(options=resolve_options(options), depth=1))
    return {"tag": tag, "value": value}
