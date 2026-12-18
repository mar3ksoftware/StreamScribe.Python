"""Typed-value codec: strings/blobs framing, collections, nested models,
unions and custom converters (WIRE-SPEC sections 4-5, 7, 9, 11). Nested
model traversal is delegated back to the model engine via ModelHooks."""

from dataclasses import dataclass

from .converters import resolve_named_converter
from .errors import ScribeFormatError
from .primitives import get_member, read_primitive, write_primitive
from .text import decode_fixed_text, decode_text, encode_text
from .types import ConverterContext, UnionValue


@dataclass
class TypedEnv:
    """Defaults a member inherits when it does not specify its own: byte order and length prefix."""
    endian: str
    prefix: str


def _as_bytes(value, label):
    if value is None:
        return b""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, (list, tuple)):
        try:
            return bytes(value)
        except (ValueError, TypeError):
            raise ScribeFormatError(f"{label} expects a bytes-like value, got a list of non-bytes.")
    raise ScribeFormatError(f"{label} expects a bytes-like value, got {type(value).__name__}.")


def _resolve_converter(t, field):
    if t.converter is not None:
        return t.converter
    if field is not None and field.converter_name is not None:
        return resolve_named_converter(field.converter_name, t.type, field.name)
    return None


def write_typed(writer, t, value, env, ctx, owner, field, hooks):
    """Write one typed value (scalar, string, bytes, array, model, union, or custom-converted) according to its type options."""
    endian = t.endian or env.endian
    label = f"member '{field.name}'" if field is not None else "element"

    converter = _resolve_converter(t, field)
    if converter is not None:
        converter.write(writer, value, ConverterContext(endian=endian, options=ctx.options))
        return

    if t.type == "string":
        text = "" if value is None else str(value)
        payload = encode_text(text, t.text_encoding or "utf8", endian)
        _write_framed_payload(writer, payload, t, env, endian, owner, field, label)
        return
    if t.type == "bytes":
        payload = _as_bytes(value, label)
        _write_framed_payload(writer, payload, t, env, endian, owner, field, label)
        return
    if t.type == "array":
        arr = [] if value is None else value
        if not isinstance(arr, (list, tuple)):
            raise ScribeFormatError(f"{label} expects a list/tuple, got {type(arr).__name__}.")
        element = t.element
        effective_prefix = t.length_prefix or env.prefix
        if field is not None and (field.fixed_length or 0) > 0:
            if len(arr) != field.fixed_length:
                raise ScribeFormatError(
                    f"{label} expects exactly {field.fixed_length} elements but has {len(arr)}."
                )
        elif field is not None and field.count_from is not None:
            expected = get_member(owner, field.count_from)
            if expected != len(arr):
                raise ScribeFormatError(
                    f"{label} CountFrom '{field.count_from}' is {expected} but the array has {len(arr)} element(s)."
                )
        else:
            writer.write_length_prefix(len(arr), effective_prefix, endian)
        elem_env = TypedEnv(endian=endian, prefix=effective_prefix)
        for item in arr:
            write_typed(writer, element, item, elem_env, ctx, None, None, hooks)
        return
    if t.type == "model":
        if value is None or not isinstance(value, (dict, object)):
            raise ScribeFormatError(f"{label} expects a nested model object.")
        from .types import CodecContext
        hooks.write_model(writer, t.model, value, CodecContext(options=ctx.options, depth=ctx.depth + 1))
        return
    if t.type == "union":
        if isinstance(value, UnionValue):
            tag, inner = value.tag, value.value
        elif isinstance(value, dict):
            tag, inner = value.get("tag"), value.get("value")
        elif value is not None and hasattr(value, "tag") and hasattr(value, "value"):
            tag, inner = value.tag, value.value
        else:
            raise ScribeFormatError(f"{label} expects a union value {{'tag':…, 'value':…}}.")
        if not isinstance(tag, int) or isinstance(tag, bool):
            raise ScribeFormatError(f"{label} expects a union value {{'tag':…, 'value':…}}.")
        case_model = t.union.cases.get(tag)
        if case_model is None:
            raise ScribeFormatError(f"{label}: unknown union tag {tag} for union '{t.union.name}'.")
        writer.write_var_uint32(tag)
        from .types import CodecContext
        hooks.write_model(writer, case_model, inner, CodecContext(options=ctx.options, depth=ctx.depth + 1))
        return
    if t.type == "custom":
        raise ScribeFormatError(f"{label}: type 'custom' needs a converter.")
    write_primitive(writer, t, value, endian)


def _write_framed_payload(writer, payload, t, env, endian, owner, field, label):
    if field is not None and (field.fixed_length or 0) > 0:
        writer.write_fixed_bytes(payload, field.fixed_length)
        return
    if field is not None and field.count_from is not None:
        expected = get_member(owner, field.count_from)
        if expected != len(payload):
            raise ScribeFormatError(
                f"{label} CountFrom '{field.count_from}' is {expected} but the payload has {len(payload)} byte(s)."
            )
        writer.write_bytes(payload)
        return
    prefix = t.length_prefix or env.prefix
    writer.write_length_prefix(len(payload), prefix, endian)
    writer.write_bytes(payload)


def read_typed(reader, t, env, ctx, owner, field, hooks):
    """Read one typed value written by `write_typed`."""
    from .types import CodecContext

    endian = t.endian or env.endian
    label = f"member '{field.name}'" if field is not None else "element"

    converter = _resolve_converter(t, field)
    if converter is not None:
        return converter.read(reader, ConverterContext(endian=endian, options=ctx.options))

    if t.type == "string":
        if field is not None and (field.fixed_length or 0) > 0:
            reader.check_length(field.fixed_length)
            return decode_fixed_text(reader.read_fixed_bytes(field.fixed_length), t.text_encoding or "utf8", endian)
        count = _read_count(reader, t, env, endian, owner, field, label)
        return decode_text(reader.read_bytes_exact(count), t.text_encoding or "utf8", endian)
    if t.type == "bytes":
        if field is not None and (field.fixed_length or 0) > 0:
            reader.check_length(field.fixed_length)
            return reader.read_fixed_bytes(field.fixed_length)
        count = _read_count(reader, t, env, endian, owner, field, label)
        return reader.read_bytes_exact(count)
    if t.type == "array":
        element = t.element
        effective_prefix = t.length_prefix or env.prefix
        if field is not None and (field.fixed_length or 0) > 0:
            count = reader.check_length(field.fixed_length)
        elif field is not None and field.count_from is not None:
            count = reader.check_length(get_member(owner, field.count_from))
        else:
            count = reader.read_length_prefix(effective_prefix, endian)
        elem_env = TypedEnv(endian=endian, prefix=effective_prefix)
        return [
            read_typed(reader, element, elem_env, ctx, None, None, hooks)
            for _ in range(count)
        ]
    if t.type == "model":
        return hooks.read_model(reader, t.model, CodecContext(options=ctx.options, depth=ctx.depth + 1))
    if t.type == "union":
        tag = reader.read_var_uint32()
        case_model = t.union.cases.get(tag)
        if case_model is None:
            raise ScribeFormatError(f"Unknown union tag {tag} for union '{t.union.name}'.")
        value = hooks.read_model(reader, case_model, CodecContext(options=ctx.options, depth=ctx.depth + 1))
        return {"tag": tag, "value": value}
    if t.type == "custom":
        raise ScribeFormatError(f"{label}: type 'custom' needs a converter.")
    return read_primitive(reader, t, endian)


def _read_count(reader, t, env, endian, owner, field, label):
    if field is not None and field.count_from is not None:
        count = get_member(owner, field.count_from)
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ScribeFormatError(
                f"{label} CountFrom '{field.count_from}' is not a valid count ({count!r})."
            )
        return reader.check_length(count)
    prefix = t.length_prefix or env.prefix
    if prefix == "none":
        raise ScribeFormatError(
            f"{label} uses LengthPrefix.None without FixedLength/CountFrom; its length cannot be framed."
        )
    return reader.read_length_prefix(prefix, endian)
