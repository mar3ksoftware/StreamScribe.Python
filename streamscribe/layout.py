"""Wire-layout introspection (mirrors ScribeDebug.DumpLayout / LayoutHash and
ScribeProtocol in .NET): a human-readable layout dump and a stable FNV-1a
fingerprint of everything that affects the bytes on the wire. Hash parity
with .NET holds when model/enum names are the .NET full type names and
scalar members use the CLR type names below (see README)."""

from dataclasses import dataclass
from typing import Optional

from .errors import ScribeFormatError
from .types import ModelDef, UnionDef, resolve_endian, resolve_prefix
from .when import get_when

CLR_SCALAR = {
    "bool": "System.Boolean",
    "byte": "System.Byte",
    "sbyte": "System.SByte",
    "int16": "System.Int16",
    "uint16": "System.UInt16",
    "char": "System.Char",
    "int32": "System.Int32",
    "uint32": "System.UInt32",
    "int64": "System.Int64",
    "uint64": "System.UInt64",
    "float16": "System.Half",
    "float32": "System.Single",
    "float64": "System.Double",
    "guid": "System.Guid",
    "datetime": "System.DateTime",
    "timespan": "System.TimeSpan",
    "datetimeoffset": "System.ScribeDateTimeOffset",
    "decimal": "System.Decimal",
}

OBJECT_NAME = "System.Object"

# ScribeMemberKind ordinals.
KIND_PRIMITIVE = 0
KIND_STRING = 1
KIND_BYTES = 2
KIND_ARRAY = 3
KIND_LIST = 4
KIND_NESTED = 5

FORMAT_INT = {
    "default": 0, "uint24": 1, "int24": 2, "uint48": 3, "int48": 4,
    "varUInt32": 5, "varInt32": 6, "sevenBit": 7,
}
FORMAT_NAME = {
    "default": "Default", "uint24": "UInt24", "int24": "Int24", "uint48": "UInt48",
    "int48": "Int48", "varUInt32": "VarUInt32", "varInt32": "VarInt32", "sevenBit": "SevenBit",
}

PREFIX_INT = {"none": 1, "u8": 2, "u16": 3, "u32": 4, "varUInt32": 5}
PREFIX_NAME = {1: "None", 2: "U8", 3: "U16", 4: "U32", 5: "VarUInt32"}

ENCODING_INT = {"utf8": 0, "ascii": 1, "latin1": 2, "utf16": 3}
ENCODING_NAME = {"utf8": "Utf8", "ascii": "Ascii", "latin1": "Latin1", "utf16": "Utf16"}


class ScribeHandshakeError(ScribeFormatError):
    """Thrown by ensure_compatible when a remote fingerprint differs (ScribeHandshakeException analogue)."""

    def __init__(self, model_name, local, remote):
        super().__init__(
            f"Protocol mismatch for '{model_name}': local {local}, remote {remote}. "
            "One peer runs a different model version; update both ends to the same protocol."
        )
        self.local_fingerprint = local
        self.remote_fingerprint = remote
        # TS/.NET spelling aliases.
        self.localFingerprint = local
        self.remoteFingerprint = remote


def _is_union_def(model):
    return isinstance(model, UnionDef)


def _sorted_fields(model):
    return sorted(model.fields, key=lambda f: (f.order, f.bit_offset or 0))


def _enum_stable_name(t):
    if t.enum_type is not None and t.enum_type.name:
        return t.enum_type.name
    underlying = t.enum_type.underlying if t.enum_type is not None else "int32"
    return CLR_SCALAR[underlying]


def stable_type_name(t):
    """Stable .NET-style type name of a field's element/member type (ScribeTypePlan MemberType)."""
    if t.type == "string":
        return "System.String"
    if t.type == "bytes":
        return "System.Byte[]"
    if t.type == "array":
        element = t.element
        if element is not None and isinstance(element, dict):
            from .types import type_options_from_dict
            element = type_options_from_dict(element)
        return f"{stable_type_name(element) if element is not None else 'System.Int32'}[]"
    if t.type == "model":
        return t.model.name if t.model is not None else OBJECT_NAME
    if t.type == "union":
        return t.union.name if t.union is not None else OBJECT_NAME
    if t.type == "enum":
        return _enum_stable_name(t)
    if t.type == "custom":
        return OBJECT_NAME
    return CLR_SCALAR[t.type]


def canonical_when(field, model):
    """Canonical When text (ScribeTypePlan stores the resolved/canonical form)."""
    condition = get_when(field, model)
    source = next((f for f in model.fields if f.name == condition.source), None)
    if source is not None and source.type == "bool":
        if condition.op == "truthy":
            return condition.source
        return f"{condition.source} {'==' if condition.op == 'eq' else '!='} {'true' if condition.literal else 'false'}"
    if condition.op == "truthy":
        return f"{condition.source} != 0"
    literal = condition.literal
    return f"{condition.source} {'==' if condition.op == 'eq' else '!='} {literal}"


@dataclass
class _ResolvedMember:
    field: object
    kind: int
    member_type: str
    codec_type: str
    is_enum: bool
    endian: str
    format: str
    prefix_int: int
    fixed_length: int
    bit_offset: int
    bit_width: int
    is_bit_field: bool
    count_from: Optional[str]
    when: Optional[str]
    optional: bool
    pad_after: int
    text_encoding: str
    converter_segment: str
    inline_converter: Optional[str]


def _resolve_member(field, model):
    member_type = stable_type_name(field)
    is_bit_field = field.bit_width is not None
    is_enum = field.type == "enum"
    underlying = field.enum_type.underlying if field.enum_type is not None else "int32"
    if is_bit_field:
        kind = KIND_PRIMITIVE
        codec_type = CLR_SCALAR[underlying] if is_enum else member_type
    elif field.converter is not None or field.converter_name is not None:
        kind = KIND_PRIMITIVE
        codec_type = member_type
    elif field.type == "string":
        kind, codec_type = KIND_STRING, OBJECT_NAME
    elif field.type == "bytes":
        kind, codec_type = KIND_BYTES, OBJECT_NAME
    elif field.type == "array":
        kind = KIND_LIST if field.collection == "list" else KIND_ARRAY
        codec_type = OBJECT_NAME
    elif field.type in ("model", "union"):
        kind, codec_type = KIND_NESTED, OBJECT_NAME
    elif field.type == "enum":
        kind = KIND_PRIMITIVE
        codec_type = CLR_SCALAR[underlying]
    elif field.type == "custom":
        kind, codec_type = KIND_PRIMITIVE, OBJECT_NAME
    else:
        kind, codec_type = KIND_PRIMITIVE, member_type

    fixed_length = field.fixed_length or 0
    if kind in (KIND_STRING, KIND_BYTES):
        prefix_int = PREFIX_INT["none"] if fixed_length > 0 else PREFIX_INT[resolve_prefix(field, model)]
    elif kind in (KIND_ARRAY, KIND_LIST):
        prefix_int = PREFIX_INT[resolve_prefix(field, model)]
    else:
        prefix_int = PREFIX_INT["varUInt32"]  # ScribeMemberPlan.Prefix field default.

    return _ResolvedMember(
        field=field,
        kind=kind,
        member_type=member_type,
        codec_type=codec_type,
        is_enum=is_enum,
        endian=resolve_endian(field, model),
        format=field.format or "default",
        prefix_int=prefix_int,
        fixed_length=fixed_length,
        bit_offset=field.bit_offset or 0,
        bit_width=field.bit_width or 0,
        is_bit_field=is_bit_field,
        count_from=field.count_from,
        when=canonical_when(field, model) if field.when is not None else None,
        optional=bool(field.optional),
        pad_after=field.pad_after or 0,
        text_encoding=field.text_encoding or "utf8",
        converter_segment=(
            "named:" + field.converter_name
            if field.converter_name is not None
            else (field.converter.name or "custom") if field.converter is not None else "-"
        ),
        inline_converter=field.converter_name,
    )


def _fnv1a64(text):
    result = 14695981039346656037
    prime = 1099511628211
    mask = (1 << 64) - 1
    for byte in text.encode("utf-8"):
        result = ((result ^ byte) * prime) & mask
    return format(result, "016x")


def _sorted_cases(union):
    return sorted(union.cases.items(), key=lambda kv: kv[0])


def layout_hash(model):
    """Stable 64-bit layout hash (16 lowercase hex chars) covering everything that
    affects wire bytes. Member names are excluded except CountFrom/When targets.
    For .NET-interoperable fingerprints, name models/enums with their .NET full
    type names (e.g. 'MyApp.Messages.PlayerState')."""
    if isinstance(model, dict):
        from .types import model_from_dict, union_from_dict
        model = union_from_dict(model) if "cases" in model else model_from_dict(model)
    out = f"{model.name};"
    if _is_union_def(model):
        out += "union|"
        for tag, case_model in _sorted_cases(model):
            out += f"{tag}:{case_model.name};"
        return _fnv1a64(out)
    for field in _sorted_fields(model):
        m = _resolve_member(field, model)
        out += "|".join(str(x) for x in [
            field.order,
            m.kind,
            m.member_type,
            m.codec_type,
            1 if m.is_enum else 0,
            0 if m.endian == "little" else 1,
            FORMAT_INT[m.format],
            m.prefix_int,
            m.fixed_length,
            m.bit_offset,
            m.bit_width,
            m.count_from if m.count_from is not None else "-",
            m.when if m.when is not None else "-",
            1 if m.optional else 0,
            m.pad_after,
            ENCODING_INT[m.text_encoding],
            m.converter_segment,
        ]) + ";"
    return _fnv1a64(out)


def fingerprint(model):
    """Alias matching the .NET ScribeProtocol.Fingerprint name."""
    return layout_hash(model)


def ensure_compatible(model, remote_fingerprint):
    """Raises ScribeHandshakeError when the remote fingerprint differs from the
    local model's — the peer speaks another protocol version."""
    local = layout_hash(model)
    if local != remote_fingerprint:
        raise ScribeHandshakeError(model.name, local, remote_fingerprint)


def _bit_storage_bits(members, order):
    highest = 0
    for m in members:
        if m.is_bit_field and m.field.order == order:
            highest = max(highest, m.bit_offset + m.bit_width)
    return 8 if highest <= 8 else 16 if highest <= 16 else 32 if highest <= 32 else 64


def dump_layout(model):
    """Human-readable resolved wire layout, mirroring ScribeDebug.DumpLayout:
    one line per member with order, type, endianness, framing and bit packing."""
    if isinstance(model, dict):
        from .types import model_from_dict, union_from_dict
        model = union_from_dict(model) if "cases" in model else model_from_dict(model)
    lines = []
    if _is_union_def(model):
        lines.append(f"{model.name} (0 members)")
        for tag, case_model in _sorted_cases(model):
            lines.append(f"  [tag {tag}] {case_model.name}")
        return "\n".join(lines) + "\n"
    members = [_resolve_member(f, model) for f in _sorted_fields(model)]
    lines.append(f"{model.name} ({len(members)} members)")
    for m in members:
        endian_name = "Little" if m.endian == "little" else "Big"
        details = m.member_type
        if m.is_bit_field:
            details += f", bits {m.bit_offset}+{m.bit_width} of {_bit_storage_bits(members, m.field.order)} ({endian_name})"
        elif m.kind == KIND_NESTED:
            details += f", nested ({endian_name} default)"
        else:
            details += f", {endian_name}"
        if m.format != "default":
            details += f", {FORMAT_NAME[m.format]}"
        if m.kind in (KIND_STRING, KIND_BYTES, KIND_ARRAY, KIND_LIST):
            details += f", fixed {m.fixed_length}" if m.fixed_length > 0 else f", prefix {PREFIX_NAME[m.prefix_int]}"
        if m.count_from is not None:
            details += f", count from {m.count_from}"
        if m.when is not None:
            details += f", when {m.when}"
        if m.inline_converter is not None:
            details += f", inline converter '{m.inline_converter}'"
        elif m.field.converter is not None:
            details += f", converter {m.converter_segment}"
        if m.text_encoding != "utf8":
            details += f", {ENCODING_NAME[m.text_encoding]}"
        if m.optional:
            details += ", optional"
        if m.pad_after > 0:
            details += f", pad {m.pad_after}"
        lines.append(f"  [{m.field.order}] {m.field.name} : {details}")
    return "\n".join(lines) + "\n"
