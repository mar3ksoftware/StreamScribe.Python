"""Shared type definitions for the StreamScribe describe-once model schema.

Runtime values and defaults (endian on members, length-prefix resolution)
follow the .NET attribute semantics (docs/WIRE-SPEC.md). Member/field
specifications are dataclasses; plain dicts (with snake_case or the
TypeScript port's camelCase keys) are accepted anywhere a spec is expected
and normalized on construction.
"""

import sys
from dataclasses import dataclass, field as dc_field
from typing import Any, Optional

#: Byte order for multi-byte members: 'little' (default) or 'big'.
Endian = str

#: Length framing for strings, blobs and collections (WIRE-SPEC section 5):
#: 'varUInt32' | 'u8' | 'u16' | 'u32' | 'none'.
LengthPrefix = str

#: Text encodings for string members (WIRE-SPEC section 4):
#: 'utf8' | 'ascii' | 'latin1' | 'utf16'.
TextEncoding = str


def is_little_endian(endian):
    """True when the byte order is little-endian (the wire default)."""
    return endian == "little"


#: Byte order of the host machine (the ``*_native`` read/write methods use this).
HOST_ENDIAN = "little" if sys.byteorder == "little" else "big"


def host_endian():
    """Returns :data:`HOST_ENDIAN`."""
    return HOST_ENDIAN


#: Integer encodings selectable per member (ScribeFormat): 'default' | 'uint24' |
#: 'int24' | 'uint48' | 'int48' | 'varUInt32' | 'varInt32' | 'sevenBit'.
IntFormat = str

#: Scalar wire types (WIRE-SPEC section 2).
ScalarType = str

SCALAR_TYPES = frozenset({
    "bool", "byte", "sbyte", "int16", "uint16", "char", "int32", "uint32",
    "int64", "uint64", "float16", "float32", "float64", "guid", "datetime",
    "timespan", "datetimeoffset", "decimal",
})


@dataclass
class EnumDef:
    """Definition of an enum member: encoded as its underlying integral type."""

    underlying: str = "int32"
    #: Stable (usually .NET full) type name used by layout hashing and schema export.
    name: Optional[str] = None
    #: Optional name -> value map, used to resolve ``When`` literals like "Mode == Fast".
    values: Optional[dict] = None


@dataclass
class ScribeOptions:
    """Runtime options mirroring ScribeSerializerOptions (only the safety caps)."""

    #: Max items/bytes per prefixed read. Default 1,000,000.
    max_array_length: Optional[int] = None
    #: Max nested-model depth. Default 64.
    max_depth: Optional[int] = None


@dataclass
class ConverterContext:
    """Context handed to custom converters."""

    endian: str
    options: Any


class ScribeConverter:
    """A member-level converter: it owns the member's bytes completely (section 11).

    Subclass or duck-type: implement ``write(writer, value, ctx)`` and
    ``read(reader, ctx)``; set ``name`` to the stable converter name used by
    layout hashing (built-ins carry their .NET type names).
    """

    name: Optional[str] = None

    def write(self, writer, value, ctx):  # pragma: no cover - interface
        """Serialize a member value (owns the member's bytes completely). Subclasses implement this."""
        raise NotImplementedError

    def read(self, reader, ctx):  # pragma: no cover - interface
        """Deserialize a member value previously written by `write`. Subclasses implement this."""
        raise NotImplementedError


@dataclass
class TypeOptions:
    """Options shared by a field and by array elements."""

    type: str
    endian: Optional[str] = None
    format: Optional[str] = None
    length_prefix: Optional[str] = None
    text_encoding: Optional[str] = None
    #: Exact byte/element count with no prefix (string/bytes/arrays at field level).
    fixed_length: Optional[int] = None
    #: Nested model definition (for type 'model').
    model: Optional["ModelDef"] = None
    #: Union definition (for type 'union').
    union: Optional["UnionDef"] = None
    #: Enum definition (for type 'enum').
    enum_type: Optional[EnumDef] = None
    #: Element type (for type 'array').
    element: Optional["TypeOptions"] = None
    #: Custom converter (for type 'custom'; also usable on scalar/string/bytes fields).
    converter: Optional[ScribeConverter] = None
    #: Collection flavor for layout hashing: 'array' (default) or 'list' (mirrors the
    #: .NET ``List<T>`` plan kind; wire bytes are identical).
    collection: Optional[str] = None

    def __post_init__(self):
        if isinstance(self.element, dict):
            self.element = type_options_from_dict(self.element)
        if isinstance(self.model, dict):
            self.model = model_from_dict(self.model)
        if isinstance(self.union, dict):
            self.union = union_from_dict(self.union)
        if isinstance(self.enum_type, dict):
            self.enum_type = enum_from_dict(self.enum_type)


@dataclass
class FieldDef(TypeOptions):
    """One model member. Members serialize in ascending ``order``."""

    name: str = ""
    order: int = 0
    #: Bit-field packing: members sharing an order with bit_width set form one unit.
    bit_offset: Optional[int] = None
    bit_width: Optional[int] = None
    #: Name of an earlier integral member supplying the byte/element count.
    count_from: Optional[str] = None
    #: Condition grammar: ``Member``, ``Member == literal``, ``Member != literal``.
    when: Optional[str] = None
    #: Trailing member that may be absent at end of input (section 10).
    optional: bool = False
    #: Zero bytes written (and skipped on read) after this member.
    pad_after: Optional[int] = None
    #: Name of a converter registered via register_converter (mirrors [ScribeConverter("name")]).
    converter_name: Optional[str] = None


@dataclass
class ModelDef:
    """A serializable model definition (the [ScribeSerializable] class analogue)."""

    name: str
    fields: list = dc_field(default_factory=list)
    default_endian: Optional[str] = None
    default_length_prefix: Optional[str] = None

    def __post_init__(self):
        self.fields = [
            field_from_dict(f) if isinstance(f, dict) else f for f in self.fields
        ]


@dataclass
class UnionDef:
    """A polymorphic union root: VarUInt32 tag + case payload (WIRE-SPEC section 9)."""

    name: str
    cases: dict = dc_field(default_factory=dict)

    def __post_init__(self):
        normalized = {}
        for tag, model in self.cases.items():
            if isinstance(model, dict):
                model = model_from_dict(model)
            normalized[int(tag)] = model
        self.cases = normalized


@dataclass
class UnionValue:
    """Runtime value of a union member (plain ``{"tag":…, "value":…}`` dicts also work)."""

    tag: int
    value: dict


@dataclass
class CodecContext:
    """Runtime context threaded through (de)serialization recursion."""

    options: Any
    depth: int = 0


class ModelHooks:
    """Hooks the typed-value codec uses for nested models, supplied by the model engine."""

    def write_model(self, writer, model, value, ctx):  # pragma: no cover - interface
        """Write a nested model value. Supplied by the model engine; subclasses implement this."""
        raise NotImplementedError

    def read_model(self, reader, model, ctx):  # pragma: no cover - interface
        """Read a nested model value. Supplied by the model engine; subclasses implement this."""
        raise NotImplementedError


def resolve_endian(t, model):
    """Resolves a member's effective endianness (member, else model default, else little)."""
    endian = getattr(t, "endian", None)
    if endian is not None:
        return endian
    default = getattr(model, "default_endian", None) if model is not None else None
    return default if default is not None else "little"


def resolve_prefix(t, model):
    """Resolves a member's effective length prefix (member, else model default, else VarUInt32)."""
    prefix = getattr(t, "length_prefix", None)
    if prefix is not None:
        return prefix
    default = getattr(model, "default_length_prefix", None) if model is not None else None
    return default if default is not None else "varUInt32"


# ---------------------------------------------------------------------------
# Dict-spec normalization (snake_case and TypeScript-style camelCase keys).
# ---------------------------------------------------------------------------

_CAMEL_KEYS = {
    "lengthPrefix": "length_prefix",
    "textEncoding": "text_encoding",
    "fixedLength": "fixed_length",
    "enumType": "enum_type",
    "bitOffset": "bit_offset",
    "bitWidth": "bit_width",
    "countFrom": "count_from",
    "padAfter": "pad_after",
    "converterName": "converter_name",
    "defaultEndian": "default_endian",
    "defaultLengthPrefix": "default_length_prefix",
}

_TYPE_OPTION_KEYS = {
    "type", "endian", "format", "length_prefix", "text_encoding", "fixed_length",
    "model", "union", "enum_type", "element", "converter", "collection",
}


def _snake_keys(d):
    return {_CAMEL_KEYS.get(k, k): v for k, v in d.items()}


def enum_from_dict(d):
    """Build an `EnumDef` from a dict with camelCase or snake_case keys."""
    d = _snake_keys(d)
    return EnumDef(
        underlying=d.get("underlying", "int32"),
        name=d.get("name"),
        values=d.get("values"),
    )


def type_options_from_dict(d):
    """Build `TypeOptions` from a dict, recursing into a nested element dict."""
    d = _snake_keys(d)
    kwargs = {k: v for k, v in d.items() if k in _TYPE_OPTION_KEYS}
    element = kwargs.get("element")
    if isinstance(element, dict):
        kwargs["element"] = type_options_from_dict(element)
    if "type" not in kwargs:
        raise ValueError("type specification dict needs a 'type' key.")
    return TypeOptions(**kwargs)


def field_from_dict(d):
    """Build a `FieldDef` from a dict (passthrough when already a `FieldDef`)."""
    if isinstance(d, FieldDef):
        return d
    d = _snake_keys(d)
    base = type_options_from_dict(d)
    return FieldDef(
        type=base.type,
        endian=base.endian,
        format=base.format,
        length_prefix=base.length_prefix,
        text_encoding=base.text_encoding,
        fixed_length=base.fixed_length,
        model=base.model,
        union=base.union,
        enum_type=base.enum_type,
        element=base.element,
        converter=base.converter,
        collection=base.collection,
        name=d.get("name", ""),
        order=d.get("order", 0),
        bit_offset=d.get("bit_offset"),
        bit_width=d.get("bit_width"),
        count_from=d.get("count_from"),
        when=d.get("when"),
        optional=bool(d.get("optional", False)),
        pad_after=d.get("pad_after"),
        converter_name=d.get("converter_name"),
    )


def model_from_dict(d):
    """Build a `ModelDef` from a dict (passthrough when already a `ModelDef`)."""
    if isinstance(d, ModelDef):
        return d
    d = _snake_keys(d)
    return ModelDef(
        name=d.get("name", ""),
        fields=[field_from_dict(f) for f in d.get("fields", [])],
        default_endian=d.get("default_endian"),
        default_length_prefix=d.get("default_length_prefix"),
    )


def union_from_dict(d):
    """Build a `UnionDef` from a dict (passthrough when already a `UnionDef`)."""
    if isinstance(d, UnionDef):
        return d
    d = _snake_keys(d)
    return UnionDef(name=d.get("name", ""), cases=d.get("cases", {}))
