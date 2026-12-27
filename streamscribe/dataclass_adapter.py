"""Dataclass model adapter — the Python analogue of .NET's
``[ScribeSerializable]`` + ``[ScribeField]`` attributes.

Decorate a ``@dataclass`` with ``@scribe_model`` and each field becomes a
wire member (declaration order is the wire order unless a field's metadata
sets ``order``). Field options ride in ``dataclasses.field(metadata={...})``
(or the :func:`scribe_field` helper), using the same option names as
:func:`define_model` (``endian``, ``format``, ``length_prefix``, ``when``,
``count_from``, ``optional``, ``pad_after``, ``converter``, …).

Annotation mapping: ``bool``→bool, ``int``→int32 (override with metadata
``type``), ``float``→float64, ``str``→string, ``bytes``/``bytearray``→bytes,
``Decimal``→decimal, ``uuid.UUID``→guid, ``datetime``→datetime,
``list[X]``→array of X, a nested ``@scribe_model`` dataclass→model,
``IntEnum``→enum, ``Optional[X]``→X with ``optional=True``.

``serialize()``/``deserialize()`` accept these classes directly (deserialize
returns an instance); ``to_bytes()``/``from_bytes()`` helpers are attached
to the class. The dict-based :func:`define_model` API remains the primary,
fully explicit surface (and the one the golden-vector suite exercises).
"""

import dataclasses
import enum as _enum
import types as _types
import typing
import uuid
from datetime import datetime
from decimal import Decimal

from .errors import ScribeFormatError
from .model import deserialize as _deserialize
from .model import serialize as _serialize
from .types import EnumDef, FieldDef, ModelDef, TypeOptions, UnionDef

_CLASS_BY_MODEL_ID = {}
_MODEL_BUILDING = {}


def scribe_field(default=None, **options):
    """Dataclass field helper: ``field(default=…, metadata={…})`` with scribe options
    as keywords, e.g. ``scribe_field(order=2, when="HasData")``."""
    return dataclasses.field(default=default, metadata=dict(options))


def define_union(name, cases):
    """Builds a :class:`UnionDef` from ``{tag: ModelDef | dict | @scribe_model class}``."""
    normalized = {}
    for tag, case in cases.items():
        if isinstance(case, type) and getattr(case, "__scribe_model__", None) is not None:
            case = case.__scribe_model__
        normalized[int(tag)] = case
    return UnionDef(name=name, cases=normalized)


_UNION_TYPE = getattr(_types, "UnionType", None)  # PEP 604 (Python 3.10+)


def _is_optional(ann):
    origin = typing.get_origin(ann)
    if origin is typing.Union or (_UNION_TYPE is not None and origin is _UNION_TYPE):
        args = [a for a in typing.get_args(ann) if a is not type(None)]  # noqa: E721
        if len(args) == 1 and len(typing.get_args(ann)) == 2:
            return args[0], True
    return ann, False


def _type_options_from_annotation(ann, md):
    """Returns (TypeOptions, extra_field_overrides) for an annotation."""
    ann, is_opt = _is_optional(ann)
    overrides = {}
    if is_opt:
        overrides["optional"] = True

    explicit = md.get("type")
    if explicit == "enum":
        return TypeOptions(type="enum", enum_type=_enum_def_from(md, ann)), overrides

    if isinstance(ann, str):
        ann = _resolve_string_annotation(ann, md)

    if ann is bool:
        return TypeOptions(type="bool"), overrides
    if ann is int:
        return TypeOptions(type=md.get("type", "int32")), overrides
    if ann is float:
        return TypeOptions(type=md.get("type", "float64")), overrides
    if ann is str:
        return TypeOptions(type="string"), overrides
    if ann in (bytes, bytearray):
        return TypeOptions(type="bytes"), overrides
    if ann is Decimal:
        return TypeOptions(type="decimal"), overrides
    if ann is uuid.UUID:
        return TypeOptions(type="guid"), overrides
    if ann is datetime:
        return TypeOptions(type="datetime"), overrides

    origin = typing.get_origin(ann)
    if origin in (list, tuple):
        args = typing.get_args(ann)
        elem_ann = args[0] if args else int
        elem_md = md.get("element_metadata", {})
        elem_opts, _ = _type_options_from_annotation(elem_ann, elem_md if isinstance(elem_md, dict) else {})
        return TypeOptions(type="array", element=elem_opts), overrides

    if isinstance(ann, type) and issubclass(ann, _enum.IntEnum):
        return TypeOptions(type="enum", enum_type=_enum_def_from(md, ann)), overrides

    if isinstance(ann, type) and getattr(ann, "__scribe_model__", None) is not None:
        return TypeOptions(type="model", model=ann.__scribe_model__), overrides

    if isinstance(ann, type) and dataclasses.is_dataclass(ann):
        return TypeOptions(type="model", model=_build_model_for_class(ann)), overrides

    if explicit:
        return TypeOptions(type=explicit), overrides

    raise ScribeFormatError(
        f"Cannot map annotation {ann!r} to a StreamScribe member type. "
        "Set the field's metadata 'type' explicitly (see define_model)."
    )


def _enum_def_from(md, ann):
    values = md.get("enum_values")
    if values is None and isinstance(ann, type) and issubclass(ann, _enum.IntEnum):
        values = {m.name: int(m.value) for m in ann}
    name = md.get("enum_name")
    if name is None and isinstance(ann, type):
        name = f"{ann.__module__}.{ann.__qualname__}".replace("<locals>.", "")
    return EnumDef(underlying=md.get("underlying", "int32"), name=name, values=values)


def _resolve_string_annotation(ann, md):
    simple = {
        "int": int, "float": float, "str": str, "bool": bool, "bytes": bytes,
        "bytearray": bytearray, "Decimal": Decimal, "UUID": uuid.UUID, "datetime": datetime,
    }
    if ann in simple:
        return simple[ann]
    if ann.startswith("list[") and ann.endswith("]"):
        inner = ann[5:-1].strip()
        return list[_resolve_string_annotation(inner, md)]  # type: ignore
    if ann.startswith("Optional[") and ann.endswith("]"):
        inner = ann[len("Optional["):-1].strip()
        return typing.Optional[_resolve_string_annotation(inner, md)]  # type: ignore
    if " | " in ann:
        parts = [p.strip() for p in ann.split("|")]
        non_none = [p for p in parts if p not in ("None", "NoneType")]
        if len(parts) == 2 and len(non_none) == 1:
            return typing.Optional[_resolve_string_annotation(non_none[0], md)]  # type: ignore
    return ann


def _md_get(md, snake, camel=None):
    if snake in md:
        return md[snake]
    if camel and camel in md:
        return md[camel]
    return None


def _is_classvar_or_initvar(ann, raw):
    for cand in (ann, raw):
        if cand is typing.ClassVar:
            return True
        if isinstance(cand, str):
            if cand.startswith("ClassVar") or cand.startswith("InitVar"):
                return True
            continue
        origin = typing.get_origin(cand)
        if origin is typing.ClassVar:
            return True
        r = repr(cand)
        if r.startswith("typing.ClassVar") or "InitVar" in r:
            return True
    return False


def _field_specs(cls):
    """(name, annotation, metadata, default, default_factory) per member.

    Dataclasses contribute their ``dataclasses.fields()``; plain classes
    (``@scribe_model`` applied below ``@dataclass``, before the dataclass
    processing runs) contribute their annotations, with ``scribe_field``
    Field objects (or plain defaults) read from the class attributes."""
    if dataclasses.is_dataclass(cls):
        try:
            hints = typing.get_type_hints(cls)
        except Exception:
            hints = {}
        return [
            (f.name, hints.get(f.name, f.type), dict(f.metadata or {}), f.default, f.default_factory)
            for f in dataclasses.fields(cls)
        ]
    try:
        hints = typing.get_type_hints(cls)
    except Exception:
        hints = {}
    seen = {}
    order = []
    for klass in reversed(cls.__mro__[:-1]):
        anns = klass.__dict__.get("__annotations__")
        if anns is None:
            # Python 3.14 (PEP 649): annotations are lazy and only
            # materialize on attribute access, so __dict__ has no
            # "__annotations__" entry until the descriptor runs.
            try:
                anns = getattr(klass, "__annotations__", {}) or {}
            except Exception:
                anns = {}
        for fname, raw_ann in anns.items():
            ann = hints.get(fname, raw_ann)
            if _is_classvar_or_initvar(ann, raw_ann):
                continue
            if fname not in seen:
                order.append(fname)
            seen[fname] = ann
    specs = []
    for fname in order:
        raw = getattr(cls, fname, dataclasses.MISSING)
        if isinstance(raw, dataclasses.Field):
            specs.append((fname, seen[fname], dict(raw.metadata or {}), raw.default, raw.default_factory))
        elif raw is dataclasses.MISSING:
            specs.append((fname, seen[fname], {}, dataclasses.MISSING, dataclasses.MISSING))
        else:
            specs.append((fname, seen[fname], {}, raw, dataclasses.MISSING))
    return specs


def _build_model_for_class(cls, name=None, default_endian=None, default_length_prefix=None):
    key = id(cls)
    if key in _MODEL_BUILDING:
        return _MODEL_BUILDING[key]
    defn = ModelDef(
        name=name or (f"{cls.__module__}.{cls.__qualname__}".replace("<locals>.", "")),
        fields=[],
        default_endian=default_endian,
        default_length_prefix=default_length_prefix,
    )
    # Register before recursing so self-referential models terminate.
    _MODEL_BUILDING[key] = defn
    try:
        fields = []
        for index, (fname, ann, md, _default, _factory) in enumerate(_field_specs(cls)):
            type_opts, overrides = _type_options_from_annotation(ann, md)
            element = md.get("element", type_opts.element)
            if isinstance(element, type) or (isinstance(element, str) and element not in ("int32",)):
                try:
                    elem_opts, _ = _type_options_from_annotation(element, {})
                    element = elem_opts
                except ScribeFormatError:
                    pass
            fields.append(FieldDef(
                type=md.get("type", type_opts.type),
                endian=_md_get(md, "endian", None),
                format=_md_get(md, "format", None),
                length_prefix=_md_get(md, "length_prefix", "lengthPrefix"),
                text_encoding=_md_get(md, "text_encoding", "textEncoding"),
                fixed_length=_md_get(md, "fixed_length", "fixedLength"),
                model=md.get("model", type_opts.model),
                union=md.get("union", type_opts.union),
                enum_type=md.get("enum_type", type_opts.enum_type) or type_opts.enum_type,
                element=element,
                converter=md.get("converter"),
                collection=md.get("collection"),
                name=fname,
                order=int(md.get("order", index)),
                bit_offset=_md_get(md, "bit_offset", "bitOffset"),
                bit_width=_md_get(md, "bit_width", "bitWidth"),
                count_from=_md_get(md, "count_from", "countFrom"),
                when=md.get("when"),
                optional=bool(overrides.get("optional", md.get("optional", False))),
                pad_after=_md_get(md, "pad_after", "padAfter"),
                converter_name=_md_get(md, "converter_name", "converterName"),
            ))
        defn.fields = fields
        return defn
    finally:
        _MODEL_BUILDING.pop(key, None)


def scribe_model(cls=None, *, name=None, default_endian=None, default_length_prefix=None):
    """Class decorator: builds the wire model for a ``@dataclass`` and attaches
    ``__scribe_model__``, ``to_bytes()`` and ``from_bytes()``."""

    def wrap(target):
        # Forgiving either decorator order: @scribe_model below @dataclass
        # receives a plain class. Do NOT convert it to a dataclass here —
        # the outer @dataclass(...) must generate __init__/__setattr__
        # itself (an eager non-frozen conversion would silently lose
        # frozen/slots/kw_only). _field_specs() reads plain classes from
        # their annotations until @dataclass runs.
        defn = _build_model_for_class(
            target, name=name, default_endian=default_endian,
            default_length_prefix=default_length_prefix,
        )
        target.__scribe_model__ = defn
        _CLASS_BY_MODEL_ID[id(defn)] = target

        def to_bytes(self, options=None, _defn=defn):
            return _serialize(_defn, self, options)

        def from_bytes(cls_, data, options=None):
            return deserialize_dataclass(cls_, data, options)

        target.to_bytes = to_bytes
        target.from_bytes = classmethod(from_bytes)
        return target

    if cls is not None:
        return wrap(cls)
    return wrap


def dict_to_instance(cls, data):
    """Builds a dataclass instance from a decoded dict (nested models converted
    recursively; bypasses ``__init__`` so partial reads still construct)."""
    instance = cls.__new__(cls)
    for fname, ann, _md, default, factory in _field_specs(cls):
        value = data.get(fname) if isinstance(data, dict) else None
        if value is not None:
            value = _convert_value(ann, value)
        if value is None:
            if default is not dataclasses.MISSING:
                value = default
            elif factory is not dataclasses.MISSING:  # type: ignore
                value = factory()  # type: ignore
        object.__setattr__(instance, fname, value)
    return instance


def _convert_value(ann, value):
    ann_inner, _ = _is_optional(ann)
    if isinstance(value, dict) and isinstance(ann_inner, type) and (
        dataclasses.is_dataclass(ann_inner) or getattr(ann_inner, "__scribe_model__", None) is not None
    ):
        return dict_to_instance(ann_inner, value)
    origin = typing.get_origin(ann_inner)
    if origin in (list, tuple) and isinstance(value, list):
        args = typing.get_args(ann_inner)
        elem_ann = args[0] if args else int
        return [_convert_value(elem_ann, v) for v in value]
    if isinstance(ann_inner, type) and issubclass(ann_inner, _enum.IntEnum) and isinstance(value, int):
        try:
            return ann_inner(value)
        except ValueError:
            return value
    return value


def serialize_dataclass(obj, options=None):
    """Serializes a ``@scribe_model`` dataclass instance to wire bytes."""
    defn = getattr(type(obj), "__scribe_model__", None)
    if defn is None:
        raise ScribeFormatError(f"{type(obj).__name__} is not decorated with @scribe_model.")
    return _serialize(defn, obj, options)


def deserialize_dataclass(cls, data, options=None):
    """Deserializes wire bytes into a ``@scribe_model`` dataclass instance."""
    defn = getattr(cls, "__scribe_model__", None)
    if defn is None:
        raise ScribeFormatError(f"{cls.__name__} is not decorated with @scribe_model.")
    return dict_to_instance(cls, _deserialize(defn, data, options))
