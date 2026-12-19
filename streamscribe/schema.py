"""JSON-Schema and TypeScript export of a model's JSON projection (mirrors
ScribeSchema in .NET): property names and JSON/TS types, not byte layout.
Optional and When-gated members are not required / become optional (?)."""

from dataclasses import replace as _dc_replace

from .types import ModelDef, UnionDef


def _is_union_def(model):
    return isinstance(model, UnionDef)


def _short_name(full_name):
    """Short type name: the part after the last '.' (ModelDef.name.FullName -> Name)."""
    dot = full_name.rfind(".")
    return full_name[dot + 1:] if dot >= 0 else full_name


def _json_string(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _sorted_fields(model):
    return sorted(model.fields, key=lambda f: (f.order, f.bit_offset or 0))


def _sorted_cases(union):
    return [{"tag": tag, "model": m} for tag, m in sorted(union.cases.items(), key=lambda kv: kv[0])]


def _nested_model_of(t):
    if t.type == "model":
        return t.model
    if t.type == "array" and t.element is not None:
        if isinstance(t.element, dict):
            from .types import type_options_from_dict
            t = _dc_replace(t, element=type_options_from_dict(t.element))
        return _nested_model_of(t.element)
    return None


def _enum_values(enum_def):
    if not enum_def.values:
        return []
    return sorted(enum_def.values.values(), key=lambda v: int(v))


def _primitive_schema(type_name):
    if type_name == "bool":
        return '{"type":"boolean"}'
    if type_name == "char":
        return '{"type":"string"}'
    if type_name == "guid":
        return '{"type":"string","format":"uuid"}'
    if type_name in ("datetime", "datetimeoffset"):
        return '{"type":"string","format":"date-time"}'
    if type_name == "timespan":
        return '{"type":"string","format":"duration"}'
    if type_name in ("float16", "float32", "float64", "decimal"):
        return '{"type":"number"}'
    if type_name in ("byte", "uint16", "uint32", "uint64"):
        return '{"type":"integer","minimum":0}'
    return '{"type":"integer"}'


def _enum_schema(enum_def):
    values = _enum_values(enum_def)
    if not values:
        return '{"type":"integer"}'
    return '{"type":"integer","enum":[' + ",".join(str(v) for v in values) + "]}"


def _append_type_schema(t):
    if t.type == "string":
        return '{"type":"string"}'
    if t.type == "bytes":
        return '{"type":"string","contentEncoding":"base64"}'
    if t.type == "array":
        element = t.element
        if element is None:
            from .types import TypeOptions
            element = TypeOptions(type="int32")
        elif isinstance(element, dict):
            from .types import type_options_from_dict
            element = type_options_from_dict(element)
        return '{"type":"array","items":' + _append_type_schema(element) + "}"
    if t.type == "model":
        return '{"$ref":"#/$defs/' + (_short_name(t.model.name) if t.model is not None else "") + '"}'
    if t.type == "union":
        # Mirrors .NET: $ref to the union root's $defs entry (an empty object schema).
        return '{"$ref":"#/$defs/' + (_short_name(t.union.name) if t.union is not None else "") + '"}'
    if t.type == "enum":
        from .types import EnumDef
        return _enum_schema(t.enum_type if t.enum_type is not None else EnumDef(underlying="int32"))
    if t.type == "custom":
        return "{}"
    return _primitive_schema(t.type)


def _append_member_schema(field):
    # Converter members are Primitive-kind in .NET: schema follows the member type.
    if (field.converter is not None or field.converter_name is not None) and field.type != "custom":
        stripped = _dc_replace(field, converter=None, converter_name=None)
        return _append_type_schema(stripped)
    return _append_type_schema(field)


def _object_schema(model):
    fields = _sorted_fields(model)
    out = '"type":"object","properties":{'
    first = True
    for field in fields:
        if not first:
            out += ","
        first = False
        out += f"{_json_string(field.name)}:{_append_member_schema(field)}"
    out += "}"
    required = [f.name for f in fields if not f.optional and f.when is None]
    if required:
        out += ',"required":[' + ",".join(_json_string(n) for n in required) + "]"
    return out


def _collect_defs(root):
    defs = {}

    def visit_model(model):
        for field in model.fields:
            visit_type(field)

    def visit_type(t):
        if t.type == "union" and t.union is not None:
            # .NET CollectDefs adds the union plan itself, then its cases.
            if t.union.name not in defs:
                defs[t.union.name] = t.union
            for case in _sorted_cases(t.union):
                visit_case(case["model"])
            return
        nested = _nested_model_of(t)
        if nested is not None:
            visit_case(nested)

    def visit_case(model):
        if model.name not in defs:
            defs[model.name] = model
            visit_model(model)

    if _is_union_def(root):
        for case in _sorted_cases(root):
            visit_case(case["model"])
    else:
        visit_model(root)
    return defs


def _resolve_root(model):
    if isinstance(model, (ModelDef, UnionDef)):
        return model
    if isinstance(model, dict):
        from .types import model_from_dict, union_from_dict
        return union_from_dict(model) if "cases" in model else model_from_dict(model)
    raise ValueError(f"Expected a model or union definition, got {model!r}.")


def to_json_schema(model):
    """JSON Schema (draft 2020-12) of the model's JSON projection, compact form.
    Nested models land in $defs; union roots export as oneOf $refs."""
    model = _resolve_root(model)
    defs = _collect_defs(model)
    out = (
        '{"$schema":"https://json-schema.org/draft/2020-12/schema",'
        f'"$id":"https://streamscribe/{model.name}",'
        f'"title":{_json_string(_short_name(model.name))},'
    )
    if _is_union_def(model):
        out += '"oneOf":[' + ",".join(
            '{"$ref":"#/$defs/' + _short_name(c["model"].name) + '"}' for c in _sorted_cases(model)
        ) + "]"
    else:
        out += _object_schema(model)
    if defs:
        ordered = sorted(defs.values(), key=lambda m: m.name)
        defs_parts = []
        for m in ordered:
            body = '{"type":"object","properties":{}}' if _is_union_def(m) else _object_schema(m)
            defs_parts.append(f'{_json_string(_short_name(m.name))}:{{{body}}}')
        out += ',"$defs":{' + ",".join(defs_parts) + "}"
    out += "}"
    return out


# ---------------------------------------------------------------------------
# TypeScript interfaces (parity with the TS/.NET exporter).
# ---------------------------------------------------------------------------

def _primitive_ts_type(type_name):
    if type_name == "bool":
        return "boolean"
    if type_name in ("char", "guid", "datetime", "datetimeoffset", "timespan"):
        return "string"
    if type_name in ("int64", "uint64"):
        return "bigint"
    return "number"


def _ts_type_of(t):
    if t.type == "string":
        return "string"
    if t.type == "bytes":
        return "Uint8Array"
    if t.type == "array":
        element = t.element
        if element is None:
            from .types import TypeOptions
            element = TypeOptions(type="int32")
        elif isinstance(element, dict):
            from .types import type_options_from_dict
            element = type_options_from_dict(element)
        return _ts_type_of(element) + "[]"
    if t.type == "model":
        return _short_name(t.model.name) if t.model is not None else "unknown"
    if t.type == "union":
        return _short_name(t.union.name) if t.union is not None else "unknown"
    if t.type == "enum":
        return _short_name(t.enum_type.name) if (t.enum_type is not None and t.enum_type.name) else "number"
    if t.type == "custom":
        return "unknown"
    return _primitive_ts_type(t.type)


def _collect_ordered(root):
    ordered = [root]
    seen = {root.name}

    def visit_model(model):
        for field in _sorted_fields(model):
            visit_type(field)

    def visit_type(t):
        if t.type == "union" and t.union is not None:
            if t.union.name not in seen:
                seen.add(t.union.name)
                ordered.append(t.union)
                for case in _sorted_cases(t.union):
                    visit_case(case["model"])
            return
        nested = _nested_model_of(t)
        if nested is not None:
            visit_case(nested)

    def visit_case(model):
        if model.name not in seen:
            seen.add(model.name)
            ordered.append(model)
            visit_model(model)

    if _is_union_def(root):
        for case in _sorted_cases(root):
            visit_case(case["model"])
    else:
        visit_model(root)
    return ordered


def _collect_enums(models):
    by_name = {}

    def visit_type(t):
        if t.type == "enum" and t.enum_type is not None and t.enum_type.name and t.enum_type.name not in by_name:
            by_name[t.enum_type.name] = t.enum_type
        if t.type == "array" and t.element is not None:
            element = t.element
            if isinstance(element, dict):
                from .types import type_options_from_dict
                element = type_options_from_dict(element)
            visit_type(element)

    for model in models:
        if not _is_union_def(model):
            for field in model.fields:
                visit_type(field)
    return [{"name": name, "def": by_name[name]} for name in sorted(by_name)]


def to_typescript(model):
    """TypeScript source: one ``export interface`` per model, one ``export type`` per
    union root and per named enum, mirroring ScribeSchema.ToTypeScript."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    out = ""
    for entry in ordered:
        if _is_union_def(entry):
            out += f"export type {_short_name(entry.name)} = " + " | ".join(
                _short_name(c["model"].name) for c in _sorted_cases(entry)
            ) + ";\n"
            continue
        out += f"export interface {_short_name(entry.name)} {{\n"
        for field in _sorted_fields(entry):
            optional_mark = "?" if (field.optional or field.when is not None) else ""
            out += f"  {field.name}{optional_mark}: {_ts_type_of(field)};\n"
        out += "}\n"
    for entry in _collect_enums(ordered):
        values = _enum_values(entry["def"])
        if values:
            out += f"export type {_short_name(entry['name'])} = " + " | ".join(str(v) for v in values) + ";\n"
        else:
            out += f"export type {_short_name(entry['name'])} = number;\n"
    return out
