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
    # ScribeConverter members are Primitive-kind in .NET: schema follows the member type.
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



# ---------------------------------------------------------------------------
# Python dataclasses, Go structs, Rust serde structs, Dart classes and
# Kotlin data classes (parity with the TS/.NET exporter).


def _enum_pairs(enum_def):
    if not enum_def.values:
        return []
    return [{"name": k, "value": v} for k, v in sorted(enum_def.values.items(), key=lambda kv: int(kv[1]))]


def _is_optional(field):
    return bool(field.optional) or field.when is not None


def _resolve_element(t):
    element = t.element
    if element is None:
        from .types import TypeOptions
        return TypeOptions(type="int32")
    if isinstance(element, dict):
        from .types import type_options_from_dict
        return type_options_from_dict(element)
    return element


def _lang_primitive(lang, type_name, enum_name=None):
    if enum_name:
        return enum_name
    if lang == "python":
        if type_name == "bool":
            return "bool"
        if type_name in ("float16", "float32", "float64", "decimal"):
            return "float"
        if type_name in ("char", "guid", "datetime", "datetimeoffset", "timespan"):
            return "str"
        return "int"
    if lang == "go":
        if type_name == "bool":
            return "bool"
        if type_name in ("char", "guid", "datetime", "datetimeoffset", "timespan"):
            return "string"
        mapping = {"byte": "uint8", "sbyte": "int8", "int16": "int16", "uint16": "uint16",
                   "uint32": "uint32", "int64": "int64", "uint64": "uint64",
                   "float16": "float32", "float32": "float32", "float64": "float64", "decimal": "float64"}
        return mapping.get(type_name, "int32")
    if lang == "rust":
        if type_name == "bool":
            return "bool"
        if type_name in ("char", "guid", "datetime", "datetimeoffset", "timespan"):
            return "String"
        mapping = {"byte": "u8", "sbyte": "i8", "int16": "i16", "uint16": "u16",
                   "uint32": "u32", "int64": "i64", "uint64": "u64",
                   "float16": "f32", "float32": "f32", "float64": "f64", "decimal": "f64"}
        return mapping.get(type_name, "i32")
    if lang == "dart":
        if type_name == "bool":
            return "bool"
        if type_name in ("char", "guid", "datetime", "datetimeoffset", "timespan"):
            return "String"
        if type_name in ("float16", "float32", "float64", "decimal"):
            return "double"
        return "int"
    # kotlin
    if type_name == "bool":
        return "Boolean"
    if type_name in ("char", "guid", "datetime", "datetimeoffset", "timespan"):
        return "String"
    mapping = {"byte": "UByte", "sbyte": "Byte", "int16": "Short", "uint16": "UShort",
               "uint32": "UInt", "int64": "Long", "uint64": "ULong",
               "float16": "Float", "float32": "Float", "float64": "Double", "decimal": "Double"}
    return mapping.get(type_name, "Int")


def _lang_type(lang, t):
    if t.type == "string":
        return "str" if lang == "python" else "string" if lang == "go" else "String"
    if t.type == "bytes":
        if lang == "python":
            return "bytes"
        if lang == "go":
            return "[]byte"
        if lang == "rust":
            return "Vec<u8>"
        if lang == "dart":
            return "Uint8List"
        return "ByteArray"
    if t.type == "array":
        el = _lang_type(lang, _resolve_element(t))
        if lang == "python":
            return "list[" + el + "]"
        if lang == "go":
            return "[]" + el
        if lang == "rust":
            return "Vec<" + el + ">"
        return "List<" + el + ">"
    if t.type == "model":
        return _short_name(t.model.name) if t.model is not None else _lang_primitive(lang, "int32")
    if t.type == "union":
        return _short_name(t.union.name) if t.union is not None else _lang_primitive(lang, "int32")
    if t.type == "enum":
        if t.enum_type is not None and t.enum_type.name:
            return _short_name(t.enum_type.name)
        underlying = t.enum_type.underlying if t.enum_type is not None else "int32"
        return _lang_primitive(lang, underlying)
    if t.type == "custom":
        return _lang_primitive(lang, "int32")
    return _lang_primitive(lang, t.type)


def _dart_from_json_expr(field, expr, optional):
    if field.type == "string":
        core = expr + " as String"
    elif field.type == "bytes":
        core = "Uint8List.fromList((" + expr + " as List<dynamic>).cast<int>())"
    elif field.type == "array":
        el = _resolve_element(field)
        if el.type == "model" and el.model is not None:
            core = "(" + expr + " as List<dynamic>).map((e) => " + _short_name(el.model.name) + ".fromJson(e as Map<String, dynamic>)).toList()"
        elif el.type == "enum" and el.enum_type is not None and el.enum_type.name:
            core = "(" + expr + " as List<dynamic>).map((e) => " + _short_name(el.enum_type.name) + ".values.firstWhere((v) => v.value == e as int)).toList()"
        else:
            core = "(" + expr + " as List<dynamic>).cast<" + _lang_type("dart", el) + ">().toList()"
    elif field.type == "model" and field.model is not None:
        core = _short_name(field.model.name) + ".fromJson(" + expr + " as Map<String, dynamic>)"
    elif field.type == "enum" and field.enum_type is not None and field.enum_type.name:
        core = _short_name(field.enum_type.name) + ".values.firstWhere((v) => v.value == " + expr + " as int)"
    elif field.type in ("float16", "float32", "float64", "decimal"):
        core = "(" + expr + " as num).toDouble()"
    elif field.type == "bool":
        core = expr + " as bool"
    elif field.type in ("char", "guid", "datetime", "datetimeoffset", "timespan"):
        core = expr + " as String"
    else:
        core = expr + " as int"
    if optional:
        return expr + " == null ? null : " + core
    return core


def to_python(model):
    """Python source: one ``@dataclass`` per model, one ``IntEnum`` per enum,
    mirroring ScribeSchema.ToPython."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    needs_optional = any(
        not _is_union_def(e) and any(_is_optional(f) for f in _sorted_fields(e)) for e in ordered
    )
    needs_union = any(_is_union_def(e) for e in ordered)
    out = ""
    out += "# Generated by ScribeSchema.ToPython \u2014 describes the JSON projection, not the wire bytes.\n"
    out += "# Optional members (Optional / When) are Optional[...] with no default: pass None explicitly when constructing.\n"
    out += "from __future__ import annotations\n\n"
    if any(not _is_union_def(e) for e in ordered):
        out += "from dataclasses import dataclass\n"
    if enums:
        out += "from enum import IntEnum\n"
    typing = []
    if needs_optional:
        typing.append("Optional")
    if needs_union:
        typing.append("Union")
    if typing:
        out += "from typing import " + ", ".join(typing) + "\n"
    out += "\n"
    for entry in ordered:
        if _is_union_def(entry):
            cases = ", ".join(_short_name(c["model"].name) for c in _sorted_cases(entry))
            out += _short_name(entry.name) + " = Union[" + cases + "]\n\n"
            continue
        out += "@dataclass\n"
        out += "class " + _short_name(entry.name) + ":\n"
        fields = _sorted_fields(entry)
        if not fields:
            out += "    pass\n"
        for field in fields:
            ft = _lang_type("python", field)
            if _is_optional(field):
                ft = "Optional[" + ft + "]"
            out += "    " + field.name + ": " + ft + "\n"
        out += "\n"
    for entry in enums:
        out += "class " + _short_name(entry["name"]) + "(IntEnum):\n"
        pairs = _enum_pairs(entry["def"])
        if not pairs:
            out += "    pass\n"
        for p in pairs:
            out += "    " + p["name"] + " = " + str(p["value"]) + "\n"
        out += "\n"
    return out


def to_go(model):
    """Go source in package schema: one struct per model, typed constants per
    enum, mirroring ScribeSchema.ToGo."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    out = ""
    out += "// Code generated by ScribeSchema.ToGo \u2014 describes the JSON projection, not the wire bytes. DO NOT EDIT.\n"
    out += "package schema\n\n"
    for entry in ordered:
        if _is_union_def(entry):
            cases = ", ".join(_short_name(c["model"].name) for c in _sorted_cases(entry))
            out += "// " + _short_name(entry.name) + " is a union of: " + cases + ". On the wire it is discriminated by tag; there is no single Go type.\n"
            out += "type " + _short_name(entry.name) + " interface{}\n\n"
            continue
        out += "type " + _short_name(entry.name) + " struct {\n"
        for field in _sorted_fields(entry):
            optional = _is_optional(field)
            ft = _lang_type("go", field)
            if optional:
                ft = "*" + ft
            tag = field.name + (",omitempty" if optional else "")
            out += "\t" + field.name + " " + ft + " `json:\"" + tag + "\"`\n"
        out += "}\n\n"
    for entry in enums:
        en = _short_name(entry["name"])
        out += "type " + en + " " + _lang_primitive("go", entry["def"].underlying) + "\n"
        out += "const (\n"
        for p in _enum_pairs(entry["def"]):
            out += "\t" + en + p["name"] + " " + en + " = " + str(p["value"]) + "\n"
        out += ")\n\n"
    return out


def to_rust(model):
    """Rust source: serde structs per model, repr enums per enum,
    mirroring ScribeSchema.ToRust."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    out = ""
    out += "// Code generated by ScribeSchema.ToRust \u2014 describes the JSON projection, not the wire bytes. DO NOT EDIT.\n"
    out += "use serde::{Deserialize, Serialize};\n\n"
    for entry in ordered:
        if _is_union_def(entry):
            out += "#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]\n"
            out += "#[serde(untagged)]\n"
            out += "pub enum " + _short_name(entry.name) + " {\n"
            for c in _sorted_cases(entry):
                cn = _short_name(c["model"].name)
                out += "    " + cn + "(Box<" + cn + ">),\n"
            out += "}\n\n"
            continue
        out += "#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]\n"
        out += "#[allow(non_snake_case)]\n"
        out += "pub struct " + _short_name(entry.name) + " {\n"
        for field in _sorted_fields(entry):
            ft = _lang_type("rust", field)
            if _is_optional(field):
                ft = "Option<" + ft + ">"
            out += "    pub " + field.name + ": " + ft + ",\n"
        out += "}\n\n"
    for entry in enums:
        out += "#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]\n"
        out += "#[repr(" + _lang_primitive("rust", entry["def"].underlying) + ")]\n"
        out += "pub enum " + _short_name(entry["name"]) + " {\n"
        for p in _enum_pairs(entry["def"]):
            out += "    " + p["name"] + " = " + str(p["value"]) + ",\n"
        out += "}\n\n"
    return out


def to_dart(model):
    """Dart source: one class with fromJson/toJson per model,
    mirroring ScribeSchema.ToDart."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    out = ""
    out += "// Code generated by ScribeSchema.ToDart \u2014 describes the JSON projection, not the wire bytes. DO NOT EDIT.\n"
    needs_bytes = any(
        not _is_union_def(e) and any(f.type == "bytes" for f in _sorted_fields(e)) for e in ordered
    )
    if needs_bytes:
        out += "import 'dart:typed_data';\n"
    out += "\n"
    for entry in ordered:
        if _is_union_def(entry):
            cases = ", ".join(_short_name(c["model"].name) for c in _sorted_cases(entry))
            out += "// " + _short_name(entry.name) + " is a union of: " + cases + ". On the wire it is discriminated by tag; there is no single Dart type.\n"
            out += "typedef " + _short_name(entry.name) + " = Object;\n\n"
            continue
        name = _short_name(entry.name)
        fields = _sorted_fields(entry)
        out += "class " + name + " {\n"
        for field in fields:
            ft = _lang_type("dart", field)
            if _is_optional(field):
                ft += "?"
            out += "  final " + ft + " " + field.name + ";\n"
        params = ", ".join(("" if _is_optional(f) else "required ") + "this." + f.name for f in fields)
        out += "  const " + name + "({" + params + "});\n\n"
        out += "  factory " + name + ".fromJson(Map<String, dynamic> json) =>\n"
        args = ", ".join(
            f.name + ": " + _dart_from_json_expr(f, "json['" + f.name + "']", _is_optional(f)) for f in fields
        )
        out += "      " + name + "(" + args + ");\n\n"
        out += "  Map<String, dynamic> toJson() => <String, dynamic>{\n"
        for field in fields:
            v = field.name + ".value" if field.type == "enum" else field.name
            out += "        '" + field.name + "': " + v + ",\n"
        out += "      };\n"
        out += "}\n\n"
    for entry in enums:
        en = _short_name(entry["name"])
        pairs = _enum_pairs(entry["def"])
        out += "enum " + en + " {\n"
        for p in pairs:
            out += "  " + p["name"] + ",\n"
        out += "}\n"
        out += "extension " + en + "Value on " + en + " {\n"
        out += "  int get value => switch (this) {\n"
        for p in pairs:
            out += "        " + en + "." + p["name"] + " => " + str(p["value"]) + ",\n"
        out += "      };\n"
        out += "}\n\n"
    return out


def to_kotlin(model):
    """Kotlin source: kotlinx.serialization data classes,
    mirroring ScribeSchema.ToKotlin."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    out = ""
    out += "// Code generated by ScribeSchema.ToKotlin \u2014 describes the JSON projection, not the wire bytes. DO NOT EDIT.\n"
    out += "import kotlinx.serialization.Serializable\n\n"
    for entry in ordered:
        if _is_union_def(entry):
            cases = ", ".join(_short_name(c["model"].name) for c in _sorted_cases(entry))
            out += "// " + _short_name(entry.name) + " is a union of: " + cases + ". On the wire it is discriminated by tag; there is no single Kotlin type.\n"
            out += "typealias " + _short_name(entry.name) + " = Any\n\n"
            continue
        out += "@Serializable\n"
        out += "data class " + _short_name(entry.name) + "(\n"
        for field in _sorted_fields(entry):
            optional = _is_optional(field)
            ft = _lang_type("kotlin", field)
            suffix = ""
            if optional:
                suffix = "? = null"
            elif field.type == "array":
                suffix = " = emptyList()"
            out += "    val " + field.name + ": " + ft + suffix + ",\n"
        out += ")\n\n"
    for entry in enums:
        out += "@Serializable\n"
        out += "enum class " + _short_name(entry["name"]) + "(val value: Int) {\n"
        for p in _enum_pairs(entry["def"]):
            out += "    " + p["name"] + "(" + str(p["value"]) + "),\n"
        out += "}\n\n"
    return out


# ---------------------------------------------------------------------------
# C# model classes and proto3 schema — mirrors ScribeSchema.ToCSharp/ToProto
# in .NET (same field layout; wire attributes carried for CSharp).


def _csharp_primitive(type_name, enum_name=None):
    if enum_name:
        return enum_name
    mapping = {
        "bool": "bool", "byte": "byte", "uint8": "byte", "sbyte": "sbyte",
        "int8": "sbyte", "int16": "short", "uint16": "ushort", "int32": "int",
        "uint32": "uint", "int64": "long", "uint64": "ulong",
        "float16": "Half", "float32": "float", "float64": "double",
        "decimal": "decimal", "char": "char", "guid": "Guid",
        "datetime": "DateTime", "datetimeoffset": "DateTimeOffset",
        "timespan": "TimeSpan",
    }
    return mapping.get(type_name, "int")


def _csharp_type(t):
    if t.type == "string":
        return "string"
    if t.type == "bytes":
        return "byte[]"
    if t.type == "array":
        el = _csharp_type(_resolve_element(t))
        if getattr(t, "collection", None) == "list":
            return "List<" + el + ">"
        return el + "[]"
    if t.type == "model":
        return _short_name(t.model.name) if t.model is not None else _csharp_primitive("int32")
    if t.type == "union":
        return _short_name(t.union.name) if t.union is not None else _csharp_primitive("int32")
    if t.type == "enum":
        if t.enum_type is not None and t.enum_type.name:
            return _short_name(t.enum_type.name)
        underlying = t.enum_type.underlying if t.enum_type is not None else "int32"
        return _csharp_primitive(underlying)
    if t.type == "custom":
        return _csharp_primitive("int32")
    return _csharp_primitive(t.type)


_CSHARP_FORMATS = {
    "uint24": "UInt24", "int24": "Int24", "uint48": "UInt48", "int48": "Int48",
    "varUInt32": "VarUInt32", "varInt32": "VarInt32", "sevenBit": "SevenBit",
}
_CSHARP_PREFIXES = {
    "none": "None", "u8": "U8", "u16": "U16", "u32": "U32", "varUInt32": "VarUInt32",
}
_CSHARP_TEXT_ENCODINGS = {"ascii": "Ascii", "latin1": "Latin1", "utf16": "Utf16"}


def _csharp_field_attr(field):
    parts = [str(field.order)]
    if field.bit_width is not None:
        if field.bit_offset:
            parts.append("BitOffset = " + str(field.bit_offset))
        parts.append("BitWidth = " + str(field.bit_width))
    if field.when is not None:
        if "==" in field.when or "!=" in field.when:
            escaped = field.when.replace("\\", "\\\\").replace('"', '\\"')
            parts.append('When = "' + escaped + '"')
        else:
            parts.append("When = nameof(" + field.when + ")")
    if field.count_from is not None:
        parts.append("CountFrom = nameof(" + field.count_from + ")")
    if field.optional:
        parts.append("Optional = true")
    if field.pad_after:
        parts.append("PadAfter = " + str(field.pad_after))
    fixed = getattr(field, "fixed_length", None)
    if fixed:
        parts.append("FixedLength = " + str(fixed))
    # Format/LengthPrefix/TextEncoding: only when explicitly set on the field
    # (the resolved framing default is never stamped).
    fmt = getattr(field, "format", None)
    if fmt in _CSHARP_FORMATS:
        parts.append("Format = ScribeFormat." + _CSHARP_FORMATS[fmt])
    prefix = getattr(field, "length_prefix", None)
    if prefix in _CSHARP_PREFIXES:
        parts.append("LengthPrefix = ScribeLengthPrefix." + _CSHARP_PREFIXES[prefix])
    enc = getattr(field, "text_encoding", None)
    if enc in _CSHARP_TEXT_ENCODINGS:
        parts.append("TextEncoding = ScribeTextEncoding." + _CSHARP_TEXT_ENCODINGS[enc])
    return "[ScribeField(" + ", ".join(parts) + ")]"


def to_csharp(model):
    """C#-annotated model classes, mirroring ScribeSchema.ToCSharp."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    out = ""
    out += "// Code generated by ScribeSchema.ToCSharp \u2014 annotated model classes mirroring the StreamScribe wire layout. DO NOT EDIT.\n"
    out += "using System;\nusing System.Collections.Generic;\nusing StreamScribe.Serialization;\n\n"
    for entry in ordered:
        if _is_union_def(entry):
            out += "[ScribeSerializable]\n"
            for c in _sorted_cases(entry):
                out += "[ScribeUnionCase(" + str(c["tag"]) + ", typeof(" + _short_name(c["model"].name) + "))]\n"
            out += "public abstract partial class " + _short_name(entry.name) + "\n{\n}\n\n"
            continue
        out += "[ScribeSerializable]\n"
        out += "public sealed partial class " + _short_name(entry.name) + "\n{\n"
        for field in _sorted_fields(entry):
            init = ""
            if field.type == "string":
                init = ' = "";'
            elif field.type == "bytes":
                init = " = [];"
            elif field.type == "model":
                init = " = new();"
            elif field.type == "array":
                init = " = new();" if getattr(field, "collection", None) == "list" else " = [];"
            out += "    " + _csharp_field_attr(field) + " public " + _csharp_type(field) + " " + field.name + " { get; set; }" + init + "\n"
        out += "}\n\n"
    for entry in enums:
        out += "public enum " + _short_name(entry["name"]) + "\n{\n"
        for p in _enum_pairs(entry["def"]):
            out += "    " + p["name"] + " = " + str(p["value"]) + ",\n"
        out += "}\n\n"
    return out


def _proto_primitive(type_name, enum_name=None):
    if enum_name:
        return enum_name
    mapping = {
        "bool": "bool", "sbyte": "int32", "int8": "int32", "int16": "int32",
        "int32": "int32", "byte": "uint32", "uint8": "uint32",
        "uint16": "uint32", "uint32": "uint32", "char": "uint32",
        "int64": "int64", "uint64": "uint64", "float16": "float",
        "float32": "float", "float64": "double",
    }
    return mapping.get(type_name, "string")


def _proto_type(t):
    if t.type == "string":
        return "string"
    if t.type == "bytes":
        return "bytes"
    if t.type == "array":
        return _proto_type(_resolve_element(t))
    if t.type == "model":
        return _short_name(t.model.name) if t.model is not None else _proto_primitive("int32")
    if t.type == "union":
        return _short_name(t.union.name) if t.union is not None else _proto_primitive("int32")
    if t.type == "enum":
        if t.enum_type is not None and t.enum_type.name:
            return _short_name(t.enum_type.name)
        underlying = t.enum_type.underlying if t.enum_type is not None else "int32"
        return _proto_primitive(underlying)
    if t.type == "custom":
        return _proto_primitive("int32")
    return _proto_primitive(t.type)


def to_proto(model):
    """Proto3 schema, mirroring ScribeSchema.ToProto."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    out = ""
    out += 'syntax = "proto3";\n\n'
    out += "// Code generated by ScribeSchema.ToProto \u2014 describes the field layout, not the StreamScribe wire bytes (which are not protobuf encoding). DO NOT EDIT.\n\n"
    for entry in ordered:
        if _is_union_def(entry):
            union_name = _short_name(entry.name)
            cases = _sorted_cases(entry)
            for c in cases:
                case_name = _short_name(c["model"].name)
                out += "message " + union_name + "_" + case_name + " {\n"
                out += "  " + case_name + " " + case_name + " = 1;\n"
                out += "}\n\n"
            out += "message " + union_name + " {\n"
            out += "  oneof value {\n"
            for i, c in enumerate(cases):
                case_name = _short_name(c["model"].name)
                out += "    " + union_name + "_" + case_name + " " + case_name + " = " + str(i + 1) + ";\n"
            out += "  }\n}\n\n"
            continue
        out += "message " + _short_name(entry.name) + " {\n"
        for i, field in enumerate(_sorted_fields(entry)):
            repeated = field.type == "array"
            optional = bool(field.optional or field.when is not None) and field.type not in ("array", "model", "union")
            line = "  "
            if repeated:
                line += "repeated "
            elif optional:
                line += "optional "
            line += _proto_type(field) + " " + field.name + " = " + str(i + 1) + ";"
            if field.when is not None:
                when_name = field.when.replace("==", " ").replace("!=", " ").split()[0]
                line += " // present when " + when_name
            elif field.bit_width is not None:
                line += " // bit field at offset " + str(field.bit_offset or 0) + ", width " + str(field.bit_width) + " (packed on the StreamScribe wire)"
            out += line + "\n"
        out += "}\n\n"
    for entry in enums:
        en = _short_name(entry["name"])
        pairs = _enum_pairs(entry["def"])
        out += "enum " + en + " {\n"
        if not any(str(p["value"]) == "0" for p in pairs):
            out += "  " + en + "_UNSPECIFIED = 0;\n"
        for p in pairs:
            out += "  " + p["name"] + " = " + str(p["value"]) + ";\n"
        out += "}\n\n"
    return out


# ---------------------------------------------------------------------------
# Annotated model definitions (ScribeSchema.ToPythonModel mirror): the
# StreamScribe @scribe_model dataclass idiom, copy-paste-ready.

_PY_MODEL_DEFAULT_WIRE = {
    "bool", "string", "bytes", "int32", "float64", "decimal", "guid", "datetime",
}


def _py_model_annotation(t):
    if t is None:
        return "int"
    ty = t.type
    if ty == "string" or ty == "char":
        return "str"
    if ty == "bytes":
        return "bytes"
    if ty == "bool":
        return "bool"
    if ty == "array":
        return "list[" + _py_model_annotation(t.element) + "]"
    if ty == "model":
        return _short_name(t.model.name) if t.model is not None else "object"
    if ty == "union":
        return _short_name(t.union.name) if getattr(t, "union", None) is not None else "object"
    if ty == "enum":
        return _short_name(t.enum_type.name) if (t.enum_type is not None and t.enum_type.name) else "int"
    if ty == "guid":
        return "UUID"
    if ty == "decimal":
        return "Decimal"
    if ty in ("datetime", "datetimeoffset"):
        return "datetime"
    if ty in ("float16", "float32", "float64"):
        return "float"
    if ty == "custom":
        return "object"
    return "int"


def _py_model_type_override(t):
    # Wire type whose annotation default differs (int->int32, float->float64,
    # str->string, datetime->datetime); None means the annotation implies it.
    if t is None or t.type in _PY_MODEL_DEFAULT_WIRE:
        return None
    if t.type in ("model", "union", "enum", "array"):
        return None
    return t.type


def _py_model_field_options(field):
    options = ["order = " + str(field.order)]
    ty = field.type
    if ty == "array":
        el = field.element
        if el is not None and el.type not in ("model", "union", "enum", "array"):
            ov = _py_model_type_override(el)
            if ov:
                options.append('element_metadata = {"type": "' + ov + '"}')
        if getattr(field, "collection", None) == "list":
            options.append('collection = "list"')
    elif ty == "union":
        options.append('type = "union"')
        if getattr(field, "union", None) is not None:
            options.append("union = " + _short_name(field.union.name))
    elif ty == "custom":
        options.append('type = "custom"')
    elif ty not in ("model", "enum"):
        ov = _py_model_type_override(field)
        if ov:
            options.append('type = "' + ov + '"')
    if getattr(field, "endian", None) == "big":
        options.append('endian = "big"')
    fmt = getattr(field, "format", None)
    if fmt and fmt != "default":
        options.append('format = "' + fmt + '"')
    lp = getattr(field, "length_prefix", None)
    if lp:
        options.append('length_prefix = "' + lp + '"')
    te = getattr(field, "text_encoding", None)
    if te and te != "utf8":
        options.append('text_encoding = "' + te + '"')
    if getattr(field, "fixed_length", None):
        options.append("fixed_length = " + str(field.fixed_length))
    if field.bit_width is not None:
        if field.bit_offset:
            options.append("bit_offset = " + str(field.bit_offset))
        options.append("bit_width = " + str(field.bit_width))
    if field.count_from is not None:
        options.append('count_from = "' + field.count_from + '"')
    if field.when is not None:
        options.append('when = "' + field.when.replace("\\", "\\\\").replace('"', '\\"') + '"')
    if field.optional:
        options.append("optional = True")
    if field.pad_after:
        options.append("pad_after = " + str(field.pad_after))
    if getattr(field, "converter_name", None):
        options.append('converter_name = "' + field.converter_name + '"')
    return options


def to_python_model(model):
    """@scribe_model dataclasses mirroring the wire layout (mirrors ScribeSchema.ToPythonModel)."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    all_fields = []
    for entry in ordered:
        if not _is_union_def(entry):
            for f in _sorted_fields(entry):
                all_fields.append(f)
                if getattr(f, "element", None) is not None:
                    all_fields.append(f.element)
    needs_optional = any(f.optional or f.when is not None for f in all_fields)
    needs_union = any(_is_union_def(e) for e in ordered)
    out = ""
    out += "# Generated by ScribeSchema.ToPythonModel \u2014 StreamScribe @scribe_model dataclasses mirroring the wire layout. DO NOT EDIT.\n"
    out += "from __future__ import annotations\n"
    out += "from dataclasses import dataclass\n"
    if any(f.type == "decimal" for f in all_fields):
        out += "from decimal import Decimal\n"
    if any(f.type in ("datetime", "datetimeoffset") for f in all_fields):
        out += "from datetime import datetime\n"
    if enums:
        out += "from enum import IntEnum\n"
    if needs_optional:
        out += "from typing import Optional\n"
    if any(f.type == "guid" for f in all_fields):
        out += "from uuid import UUID\n"
    out += "from streamscribe import " + ("define_union, scribe_field, scribe_model" if needs_union else "scribe_field, scribe_model") + "\n\n"
    for entry in enums:
        out += "class " + _short_name(entry["name"]) + "(IntEnum):\n"
        pairs = _enum_pairs(entry["def"])
        if not pairs:
            out += "    pass\n"
        for p in pairs:
            out += "    " + p["name"] + " = " + str(p["value"]) + "\n"
        out += "\n"
    # Nested models first: @scribe_model resolves annotations at decoration time.
    # Unions are emitted at their reversed-order position (after their case
    # classes, before any model whose scribe_field metadata references them).
    for entry in reversed(ordered):
        if _is_union_def(entry):
            cases = ", ".join(str(c["tag"]) + ": " + _short_name(c["model"].name) for c in _sorted_cases(entry))
            out += _short_name(entry.name) + " = define_union(\"" + _short_name(entry.name) + "\", {" + cases + "})\n\n"
            continue
        out += "@scribe_model\n"
        out += "@dataclass\n"
        out += "class " + _short_name(entry.name) + ":\n"
        for field in _sorted_fields(entry):
            ft = _py_model_annotation(field)
            if field.optional or field.when is not None:
                ft = "Optional[" + ft + "]"
            out += "    " + field.name + ": " + ft + " = scribe_field(" + ", ".join(_py_model_field_options(field)) + ")\n"
        out += "\n"
    return out


# ---------------------------------------------------------------------------
# TypeScript defineModel definitions (ScribeSchema.ToTypeScriptModel mirror).


def _ts_model_enum_literal(enum_def):
    parts = []
    if enum_def.name:
        parts.append("name: '" + _short_name(enum_def.name) + "'")
    parts.append("underlying: '" + enum_def.underlying + "'")
    entries = []
    if enum_def.values:
        for k, v in sorted(enum_def.values.items(), key=lambda kv: int(kv[1])):
            entries.append(k + ": " + str(v))
    parts.append("values: { " + ", ".join(entries) + " }")
    return "{ " + ", ".join(parts) + " }"


def _ts_model_element_options(t):
    if t is None:
        return "{ type: 'int32' }"
    if isinstance(t, dict):
        from .types import type_options_from_dict
        t = type_options_from_dict(t)
    if t.type == "enum":
        inner = _ts_model_enum_literal(t.enum_type) if t.enum_type is not None else "{ underlying: 'int32' }"
        return "{ type: 'enum', enumType: " + inner + " }"
    if t.type == "model":
        return "{ type: 'model', model: " + _short_name(t.model.name) + " }" if t.model is not None else "{ type: 'model' }"
    if t.type == "union":
        return "{ type: 'union', union: " + _short_name(t.union.name) + " }" if getattr(t, "union", None) is not None else "{ type: 'union' }"
    if t.type == "array":
        return "{ type: 'array', element: " + _ts_model_element_options(t.element) + " }"
    return "{ type: '" + t.type + "' }"


def _ts_model_field_parts(field):
    parts = ["name: '" + field.name + "'", "order: " + str(field.order)]
    ty = field.type
    if ty == "array":
        parts.append("type: 'array'")
        parts.append("element: " + _ts_model_element_options(field.element))
        if getattr(field, "collection", None) == "list":
            parts.append("collection: 'list'")
    elif ty == "model":
        parts.append("type: 'model'")
        if field.model is not None:
            parts.append("model: " + _short_name(field.model.name))
    elif ty == "union":
        parts.append("type: 'union'")
        if getattr(field, "union", None) is not None:
            parts.append("union: " + _short_name(field.union.name))
    elif ty == "enum":
        parts.append("type: 'enum'")
        if field.enum_type is not None:
            parts.append("enumType: " + _ts_model_enum_literal(field.enum_type))
    else:
        parts.append("type: '" + ty + "'")
    if getattr(field, "endian", None) == "big":
        parts.append("endian: 'big'")
    fmt = getattr(field, "format", None)
    if fmt and fmt != "default":
        parts.append("format: '" + fmt + "'")
    lp = getattr(field, "length_prefix", None)
    if lp:
        parts.append("lengthPrefix: '" + lp + "'")
    te = getattr(field, "text_encoding", None)
    if te and te != "utf8":
        parts.append("textEncoding: '" + te + "'")
    if getattr(field, "fixed_length", None):
        parts.append("fixedLength: " + str(field.fixed_length))
    if getattr(field, "converter_name", None):
        parts.append("converterName: '" + field.converter_name + "'")
    if field.bit_width is not None:
        if field.bit_offset:
            parts.append("bitOffset: " + str(field.bit_offset))
        parts.append("bitWidth: " + str(field.bit_width))
    if field.count_from is not None:
        parts.append("countFrom: '" + field.count_from + "'")
    if field.when is not None:
        parts.append("when: '" + field.when.replace("\\", "\\\\").replace("'", "\\'") + "'")
    if field.optional:
        parts.append("optional: true")
    if field.pad_after:
        parts.append("padAfter: " + str(field.pad_after))
    return parts


def to_typescript_model(model):
    """TypeScript defineModel definitions (mirrors ScribeSchema.ToTypeScriptModel)."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    out = ""
    out += "// Code generated by ScribeSchema.ToTypeScriptModel \u2014 StreamScribe defineModel definitions mirroring the wire layout. DO NOT EDIT.\n"
    out += "import { defineModel } from '@mar3ksoftware/streamscribe';\n\n"
    for entry in reversed(ordered):
        if _is_union_def(entry):
            cases = ", ".join(str(c["tag"]) + ": " + _short_name(c["model"].name) for c in _sorted_cases(entry))
            out += "export const " + _short_name(entry.name) + " = {\n"
            out += "  name: '" + _short_name(entry.name) + "',\n"
            out += "  cases: { " + cases + " },\n"
            out += "};\n\n"
            continue
        out += "export const " + _short_name(entry.name) + " = defineModel({\n"
        out += "  name: '" + _short_name(entry.name) + "',\n"
        out += "  fields: [\n"
        for field in _sorted_fields(entry):
            out += "    { " + ", ".join(_ts_model_field_parts(field)) + " },\n"
        out += "  ],\n});\n\n"
    return out


# ---------------------------------------------------------------------------
# Go structs with scribe tags (ScribeSchema.ToGoModel mirror).


def _go_model_tag(field):
    tokens = [str(field.order)]
    if field.bit_width:
        if field.bit_offset:
            tokens.append("bitoffset=" + str(field.bit_offset))
        tokens.append("bitwidth=" + str(field.bit_width))
    if field.when is not None:
        tokens.append("when=" + field.when)
    if field.count_from is not None:
        tokens.append("countfrom=" + field.count_from)
    if field.optional:
        tokens.append("optional")
    if field.pad_after:
        tokens.append("pad=" + str(field.pad_after))
    if field.fixed_length:
        tokens.append("fixed=" + str(field.fixed_length))
    fmt = getattr(field, "format", None)
    if fmt and fmt != "default":
        tokens.append("format=" + fmt.lower())
    lp = getattr(field, "length_prefix", None)
    if lp:
        tokens.append("prefix=" + lp.lower())
    te = getattr(field, "text_encoding", None)
    if te and te != "utf8":
        tokens.append("encoding=" + te.lower())
    if getattr(field, "endian", None) == "big":
        tokens.append("endian=big")
    if getattr(field, "converter_name", None):
        tokens.append("converter=" + field.converter_name)
    if field.type == "union" and getattr(field, "union", None) is not None:
        tokens.append("union=" + _short_name(field.union.name))
    if field.type == "array" and getattr(field, "collection", None) == "list":
        tokens.append("collection=list")
    if field.type == "char":
        tokens.append("kind=char")
    return ",".join(tokens)


def to_go_model(model):
    """Go structs with scribe tags mirroring the wire layout (mirrors ScribeSchema.ToGoModel)."""
    model = _resolve_root(model)
    ordered = _collect_ordered(model)
    enums = _collect_enums(ordered)
    out = ""
    out += "// Code generated by ScribeSchema.ToGoModel \u2014 StreamScribe structs with scribe tags mirroring the wire layout. DO NOT EDIT.\n"
    out += "package schema\n\n"
    for entry in ordered:
        if _is_union_def(entry):
            names = ", ".join(_short_name(c["model"].name) for c in _sorted_cases(entry))
            out += "// " + _short_name(entry.name) + " is a union of: " + names + ". On the wire it is discriminated by tag; there is no single Go struct (register the case structs with the streamscribe package's union registry).\n\n"
            continue
        out += "type " + _short_name(entry.name) + " struct {\n"
        for field in _sorted_fields(entry):
            ft = _lang_type("go", field)
            if _is_optional(field):
                ft = "*" + ft
            out += "\t" + field.name + " " + ft + " `scribe:\"" + _go_model_tag(field) + "\"`\n"
        out += "}\n\n"
    for entry in enums:
        en = _short_name(entry["name"])
        out += "type " + en + " " + _lang_primitive("go", entry["def"].underlying) + "\n"
        out += "const (\n"
        for p in _enum_pairs(entry["def"]):
            out += "\t" + en + p["name"] + " " + en + " = " + str(p["value"]) + "\n"
        out += ")\n\n"
    return out
