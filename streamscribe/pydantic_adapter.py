"""Pydantic model adapter — the ``@scribe_model`` analogue for
``pydantic.BaseModel`` classes (the Python analogue of .NET's
``[ScribeSerializable]`` + ``[ScribeField]`` attributes).

Decorate a ``BaseModel`` subclass with ``@scribe_pydantic_model`` and
each field becomes a wire member, using the same annotation mapping
and option names as the dataclass adapter (``streamscribe.dataclass_adapter``).
Per-field scribe options ride in the field's ``json_schema_extra`` dict
under the ``"streamscribe"`` key, e.g.::

    class Player(BaseModel):
        health: int = Field(json_schema_extra={"streamscribe": {"order": 1, "type": "int16"}})

Deserialization constructs instances with ``model_construct`` (no
validation re-run — the wire bytes are the validation), nested models
convert recursively, and field defaults apply to absent members.

Requires pydantic (v2 preferred; v1 ``__fields__`` is read as a
fallback). Install with the ``pydantic`` extra:
``pip install streamscribe[pydantic]``.
"""

import enum as _enum
import types as _types
import typing

from .dataclass_adapter import _convert_value, _is_optional, _type_options_from_annotation
from .errors import ScribeFormatError
from .model import deserialize as _deserialize
from .model import serialize as _serialize
from .types import FieldDef, ModelDef, TypeOptions

try:  # pragma: no cover - import guard exercised via the decorator
    import pydantic

    _BaseModel = pydantic.BaseModel
except ImportError:  # pragma: no cover
    pydantic = None
    _BaseModel = None

_MODEL_BUILDING = {}

_UNION_TYPE = getattr(_types, "UnionType", None)  # PEP 604 (Python 3.10+)


def _require_pydantic():
    if pydantic is None:
        raise ImportError(
            "streamscribe.pydantic_adapter requires pydantic "
            "(install with: pip install \"streamscribe[pydantic]\")"
        )


def _is_base_model(ann):
    return _BaseModel is not None and isinstance(ann, type) and issubclass(ann, _BaseModel)


def _field_entries(cls):
    """Yields (name, annotation, options_dict) per declared field."""
    fields = getattr(cls, "model_fields", None)  # pydantic v2
    if isinstance(fields, dict):
        for fname, finfo in fields.items():
            extra = getattr(finfo, "json_schema_extra", None)
            opts = {}
            if isinstance(extra, dict):
                raw = extra.get("streamscribe")
                if isinstance(raw, dict):
                    opts = dict(raw)
            yield fname, getattr(finfo, "annotation", None), opts
        return
    v1_fields = getattr(cls, "__fields__", {})  # pydantic v1 fallback
    if isinstance(v1_fields, dict):
        for fname, fmodel in v1_fields.items():
            extra = getattr(getattr(fmodel, "field_info", None), "extra", None) or {}
            opts = {}
            if isinstance(extra, dict) and isinstance(extra.get("streamscribe"), dict):
                opts = dict(extra["streamscribe"])
            yield fname, getattr(fmodel, "outer_type_", None), opts


def _md_get(md, snake, camel=None):
    if snake in md:
        return md[snake]
    if camel and camel in md:
        return md[camel]
    return None


def _type_options_for(ann, md):
    try:
        return _type_options_from_annotation(ann, md)
    except ScribeFormatError:
        # Nested pydantic models (directly, under Optional[...], or as
        # list/tuple elements) map to model/array type options built from
        # their own @scribe_pydantic_model definitions.
        ann_inner, is_opt = _is_optional(ann)
        overrides = {"optional": True} if is_opt else {}
        if _is_base_model(ann_inner):
            sub = getattr(ann_inner, "__scribe_model__", None) or _build_model_for_class(ann_inner)
            return TypeOptions(type="model", model=sub), overrides
        origin = typing.get_origin(ann_inner)
        if origin in (list, tuple):
            args = typing.get_args(ann_inner)
            elem_ann = args[0] if args else typing.Any
            elem_md = md.get("element") if isinstance(md, dict) else None
            elem_opts, _ = _type_options_for(elem_ann, elem_md if isinstance(elem_md, dict) else {})
            return TypeOptions(type="array", element=elem_opts), overrides
        raise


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
    _MODEL_BUILDING[key] = defn
    try:
        fields = []
        for index, (fname, ann, md) in enumerate(_field_entries(cls)):
            if ann is None:
                ann = typing.Any
            type_opts, overrides = _type_options_for(ann, md)
            element = md.get("element", type_opts.element)
            fields.append(FieldDef(
                type=md.get("type", type_opts.type),
                endian=_md_get(md, "endian"),
                format=_md_get(md, "format"),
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


def scribe_pydantic_model(cls=None, *, name=None, default_endian=None, default_length_prefix=None):
    """Class decorator for ``pydantic.BaseModel`` subclasses: builds the
    wire model from ``model_fields`` and attaches ``__scribe_model__``,
    ``to_bytes()`` and ``from_bytes()`` (mirrors ``@scribe_model``)."""
    _require_pydantic()

    def wrap(target):
        if not _is_base_model(target):
            raise ScribeFormatError(
                f"{target.__name__} is not a pydantic BaseModel subclass; "
                "use @scribe_model for dataclasses."
            )
        defn = _build_model_for_class(
            target, name=name, default_endian=default_endian,
            default_length_prefix=default_length_prefix,
        )
        target.__scribe_model__ = defn

        def to_bytes(self, options=None, _defn=defn):
            return serialize_pydantic(self, options)

        def from_bytes(cls_, data, options=None):
            return deserialize_pydantic(cls_, data, options)

        target.to_bytes = to_bytes
        target.from_bytes = classmethod(from_bytes)
        return target

    if cls is not None:
        return wrap(cls)
    return wrap


def _convert_for_field(ann, value):
    if ann is None or value is None:
        return value
    origin = typing.get_origin(ann)
    if origin is typing.Union or (_UNION_TYPE is not None and origin is _UNION_TYPE):
        args = [a for a in typing.get_args(ann) if a is not type(None)]  # noqa: E721
        if len(args) == 1:
            return _convert_for_field(args[0], value)
        for arg in args:
            try:
                return _convert_for_field(arg, value)
            except Exception:
                continue
        return value
    if _is_base_model(ann) and isinstance(value, dict):
        return _construct(ann, value)
    if origin in (list, tuple) and isinstance(value, list):
        args = typing.get_args(ann)
        elem = args[0] if args else typing.Any
        return [_convert_for_field(elem, v) for v in value]
    if isinstance(ann, type) and issubclass(ann, _enum.IntEnum) and isinstance(value, int):
        try:
            return ann(value)
        except ValueError:
            return value
    return _convert_value(ann, value)


def _construct(cls, data):
    values = {}
    for fname, ann, _md in _field_entries(cls):
        if isinstance(data, dict) and fname in data:
            values[fname] = _convert_for_field(ann, data[fname])
    model_construct = getattr(cls, "model_construct", None)
    if model_construct is not None:  # pydantic v2
        return model_construct(**values)
    instance = cls.__new__(cls)  # pydantic v1 fallback
    for fname, v in values.items():
        object.__setattr__(instance, fname, v)
    return instance


def _instance_to_row(obj):
    dump = getattr(obj, "model_dump", None)
    if dump is not None:  # pydantic v2
        return dump()
    return dict(obj.__dict__)


def serialize_pydantic(obj, options=None):
    """Serializes a ``@scribe_pydantic_model`` instance to wire bytes."""
    defn = getattr(type(obj), "__scribe_model__", None)
    if defn is None:
        raise ScribeFormatError(f"{type(obj).__name__} is not decorated with @scribe_pydantic_model.")
    return _serialize(defn, _instance_to_row(obj), options)


def deserialize_pydantic(cls, data, options=None):
    """Deserializes wire bytes into a ``@scribe_pydantic_model`` instance."""
    defn = getattr(cls, "__scribe_model__", None)
    if defn is None:
        raise ScribeFormatError(f"{cls.__name__} is not decorated with @scribe_pydantic_model.")
    return _construct(cls, _deserialize(defn, data, options))
