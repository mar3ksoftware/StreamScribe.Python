"""Model definitions and the serialize/deserialize walk (WIRE-SPEC
sections 1, 6, 8, 10, 12): fields in ascending order, bit groups,
When-gated members, trailing Optionals, PadAfter, depth/length caps."""

from .bitfields import read_bit_group, validate_bit_field, write_bit_group
from .errors import DEFAULT_MAX_ARRAY_LENGTH, ScribeFormatError
from .options import resolve_options
from .primitives import default_value_for, get_member
from .reader import WireReader
from .typed import TypedEnv, read_typed, write_typed
from .types import (
    CodecContext,
    ModelDef,
    ModelHooks,
    UnionDef,
    field_from_dict,
    model_from_dict,
    resolve_endian,
    resolve_prefix,
    union_from_dict,
)
from .when import evaluate_when, get_when
from .writer import WireWriter


def sort_fields(fields):
    """Fields in wire order: by `order`, then bit offset."""
    return sorted(fields, key=lambda f: (f.order, f.bit_offset or 0))


def group_fields(fields):
    """Group consecutive same-order bit fields (every other field is its own group)."""
    groups = []
    for field in fields:
        if groups and groups[-1][0].order == field.order and field.bit_width is not None:
            groups[-1].append(field)
        else:
            groups.append([field])
    return groups


def _validate_type_ready(t, label):
    if t.type == "model":
        if t.model is None:
            raise ScribeFormatError(f"{label}: type 'model' needs a model definition.")
    elif t.type == "union":
        if t.union is None:
            raise ScribeFormatError(f"{label}: type 'union' needs a union definition.")
    elif t.type == "enum":
        if t.enum_type is None:
            raise ScribeFormatError(f"{label}: type 'enum' needs an enumType.")
    elif t.type == "array":
        if t.element is None:
            raise ScribeFormatError(f"{label}: type 'array' needs an element type.")
        _validate_type_ready(t.element, label + "[]")
        # Element dicts normalize in TypeOptions.__post_init__; a raw dict that
        # slipped through (dataclasses.replace etc.) is normalized here too.
        if isinstance(t.element, dict):
            from .types import type_options_from_dict
            t.element = type_options_from_dict(t.element)
    elif t.type == "custom":
        field = t if hasattr(t, "converter_name") else None
        if t.converter is None and not (field is not None and field.converter_name):
            raise ScribeFormatError(f"{label}: type 'custom' needs a converter.")


def define_model(definition, fields=None, default_endian=None, default_length_prefix=None):
    """Validates a model definition (member order, bit groups, When sources and
    type-specific requirements), sorts its fields, and returns the definition
    to pass to serialize/deserialize.

    Accepts a ``ModelDef``, a dict with ``name``/``fields`` keys, or the
    ``define_model(name, fields, …)`` argument form. Light-weight plain
    definitions also work without ``define_model``; this mainly fails fast
    on model mistakes.
    """
    if fields is not None or isinstance(definition, str):
        defn = ModelDef(
            name=definition,
            fields=fields or [],
            default_endian=default_endian,
            default_length_prefix=default_length_prefix,
        )
    elif isinstance(definition, dict):
        defn = model_from_dict(definition)
    elif isinstance(definition, ModelDef):
        defn = definition
    else:
        raise ScribeFormatError("define_model expects {name, fields: [...]} or a name and fields.")
    if not defn.name or defn.fields is None:
        raise ScribeFormatError("define_model expects {name, fields: [...]}.")

    sorted_model_fields = sort_fields(defn.fields)
    names = set()
    for field in sorted_model_fields:
        if field.name in names:
            raise ScribeFormatError(f"Duplicate member name '{field.name}' in model '{defn.name}'.")
        names.add(field.name)
        _validate_type_ready(field, defn.name)
        if field.when is not None:
            probe = ModelDef(name=defn.name, fields=sorted_model_fields,
                             default_endian=defn.default_endian,
                             default_length_prefix=defn.default_length_prefix)
            condition = get_when(field, probe)
            source = next(f for f in sorted_model_fields if f.name == condition.source)
            if source.order >= field.order:
                raise ScribeFormatError(
                    f"When on member '{field.name}' refers to '{condition.source}', which must have a lower order."
                )
    for group in group_fields(sorted_model_fields):
        order = group[0].order
        if len(group) > 1:
            for field in group:
                if field.bit_width is None:
                    raise ScribeFormatError(
                        f"Order {order} in model '{defn.name}' mixes bit fields with whole members."
                    )
                validate_bit_field(field, defn.name)
            endian = resolve_endian(group[0], defn)
            for field in group:
                if resolve_endian(field, defn) != endian:
                    raise ScribeFormatError(
                        f"Bit group at order {order} in model '{defn.name}' mixes endiannesses."
                    )
        elif group[0].bit_width is not None:
            validate_bit_field(group[0], defn.name)
    seen_orders = set()
    for group in group_fields(sorted_model_fields):
        if len(group) > 1 or group[0].bit_width is not None:
            continue
        if group[0].order in seen_orders:
            raise ScribeFormatError(f"Duplicate order {group[0].order} in model '{defn.name}'.")
        seen_orders.add(group[0].order)
    return ModelDef(
        name=defn.name,
        fields=sorted_model_fields,
        default_endian=defn.default_endian,
        default_length_prefix=defn.default_length_prefix,
    )


def _write_field(writer, field, value, model, ctx):
    if field.when is not None and not evaluate_when(get_when(field, model), value):
        return
    env = TypedEnv(endian=resolve_endian(field, model), prefix=resolve_prefix(field, model))
    write_typed(writer, field, get_member(value, field.name), env, ctx, value, field, _hooks)
    if (field.pad_after or 0) > 0:
        writer.write_padding(field.pad_after)


def write_model(writer, model, value, ctx):
    """Write a whole model value to a writer (depth-checked against the codec context). Most callers want `serialize` or `write_object`."""
    if ctx.depth > ctx.options.max_depth:
        raise ScribeFormatError(
            f"Model '{model.name}' exceeds the maximum nesting depth of {ctx.options.max_depth}."
        )
    for group in group_fields(sort_fields(model.fields)):
        if len(group) > 1 or group[0].bit_width is not None:
            write_bit_group(writer, group, value, model)
        else:
            _write_field(writer, group[0], value, model, ctx)


def write_object(writer, model, value, options=None):
    """Serializes a value directly into an existing writer/stream instead of
    allocating bytes — the analogue of .NET's ``ScribeStreamExtensions.WriteObject``.
    Works with a plain ``WireWriter`` (append) or a ``MutableStream`` (cursor-based)."""
    write_model(writer, _resolve_model(model), value, CodecContext(options=resolve_options(options), depth=0))


def serialize(model, value, options=None):
    """Serializes a value against a model definition to wire bytes."""
    writer = WireWriter()
    write_object(writer, model, value, options)
    return writer.to_bytes()


def serialized_size(model, value, options=None):
    """Exact wire size of a value under a model, in bytes (the analogue of .NET's
    ``ScribeSerializer.GetSerializedSize``). Note: unlike the .NET counting pass
    this serializes into a scratch buffer and measures it, so it allocates the
    payload once."""
    return len(serialize(model, value, options))


def read_model(reader, model, ctx):
    """Read a whole model value from a reader (depth-checked). Most callers want `deserialize` or `read_object`."""
    if ctx.depth > ctx.options.max_depth:
        raise ScribeFormatError(
            f"Model '{model.name}' exceeds the maximum nesting depth of {ctx.options.max_depth}."
        )
    obj = {}
    groups = group_fields(sort_fields(model.fields))
    gi = 0
    while gi < len(groups):
        group = groups[gi]
        if len(group) > 1 or group[0].bit_width is not None:
            read_bit_group(reader, group, model, obj)
            gi += 1
            continue
        field = group[0]
        if field.when is not None and not evaluate_when(get_when(field, model), obj):
            obj[field.name] = default_value_for(field)
            gi += 1
            continue
        if field.optional and reader.at_end:
            # Trailing optionals are absent: fill defaults for this and all later members.
            for rest_group in groups[gi:]:
                for rest in rest_group:
                    obj[rest.name] = default_value_for(rest)
            break
        env = TypedEnv(endian=resolve_endian(field, model), prefix=resolve_prefix(field, model))
        obj[field.name] = read_typed(reader, field, env, ctx, obj, field, _hooks)
        if (field.pad_after or 0) > 0:
            reader.skip(field.pad_after)
        gi += 1
    return obj


def _options_max_length(options):
    if options is None:
        return DEFAULT_MAX_ARRAY_LENGTH
    if isinstance(options, dict):
        value = options.get("max_array_length", options.get("maxArrayLength"))
        return DEFAULT_MAX_ARRAY_LENGTH if value is None else int(value)
    value = getattr(options, "max_array_length", None)
    if value is None:
        value = getattr(options, "maxArrayLength", None)
    return DEFAULT_MAX_ARRAY_LENGTH if value is None else int(value)


def _resolve_model(model):
    """Accepts a ModelDef/dict, or a dataclass class decorated with @scribe_model."""
    if isinstance(model, (ModelDef, dict)):
        return model_from_dict(model) if isinstance(model, dict) else model
    defn = getattr(model, "__scribe_model__", None)
    if defn is not None:
        return defn
    raise ScribeFormatError(f"Expected a model definition, got {model!r}.")


def deserialize(model, data, options=None):
    """Deserializes wire bytes against a model definition."""
    defn = _resolve_model(model)
    reader = WireReader(data, _options_max_length(options))
    value = read_object(reader, defn, options)
    if isinstance(model, type) and getattr(model, "__scribe_model__", None) is not None:
        from .dataclass_adapter import dict_to_instance
        return dict_to_instance(model, value)
    return value


def read_object(reader, model, options=None):
    """Deserializes a value from an existing reader/stream at its current cursor —
    the analogue of .NET's ``ScribeStreamExtensions.ReadObject``."""
    value = read_model(reader, _resolve_model(model), CodecContext(options=resolve_options(options), depth=0))
    return value


class _ModelHooks(ModelHooks):
    def write_model(self, writer, model, value, ctx):
        """ModelHooks bridge delegating to the module-level `write_model`."""
        write_model(writer, model, value, ctx)

    def read_model(self, reader, model, ctx):
        """ModelHooks bridge delegating to the module-level `read_model`."""
        return read_model(reader, model, ctx)


_hooks = _ModelHooks()
