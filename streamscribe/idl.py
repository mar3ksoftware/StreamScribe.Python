"""Schema IDL parser (mirrors ``ScribeIdl.Parse`` in .NET): a small text
grammar —

    enum Name : underlying { A = 1, B = 2 }
    model Name { order: type name (options); ... }
    union Name { tag: CaseModel; ... }

Semicolons are optional and '#' starts a line comment. Field types are
the scalar names (bool, byte, ..., float, double, half, char, string,
bytes, guid, datetime, timespan, datetimeoffset, decimal; int32-style
aliases accepted), a declared enum/model/union name, ``T[]`` for arrays
or ``list<T>`` for lists ('bytes' may not be a collection element).
Options mirror ``FieldDef``: format, endian (little|big), prefix,
encoding, fixedLength, countFrom, when (quoted), optional, padAfter,
bitOffset, bitWidth. All failures raise ``ScribeFormatError`` with the
line number; the resulting definitions feed serialize/deserialize and
every schema exporter in ``schema.py``.
"""

import re

from .errors import ScribeFormatError
from .types import EnumDef, FieldDef, ModelDef, TypeOptions, UnionDef

_SCALARS = {
    "bool": "bool", "byte": "byte", "sbyte": "sbyte",
    "short": "int16", "int16": "int16", "ushort": "uint16", "uint16": "uint16",
    "int": "int32", "int32": "int32", "uint": "uint32", "uint32": "uint32",
    "long": "int64", "int64": "int64", "ulong": "uint64", "uint64": "uint64",
    "float": "float32", "double": "float64", "half": "float16",
    "char": "char", "string": "string", "guid": "guid",
    "datetime": "datetime", "timespan": "timespan", "datetimeoffset": "datetimeoffset",
    "decimal": "decimal",
}

_INTEGRAL = frozenset({
    "byte", "sbyte", "short", "int16", "ushort", "uint16",
    "int", "int32", "uint", "uint32", "long", "int64", "ulong", "uint64",
})

_TOKEN_RE = re.compile(r'''
    (?P<string>"(?:\\.|[^"\\])*")
  | (?P<number>[0-9]+)
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<punct>.)
''', re.VERBOSE)


def _fail(line, message):
    return ScribeFormatError(f"IDL line {line}: {message}")


class _Token:
    __slots__ = ("kind", "text", "line")

    def __init__(self, kind, text, line):
        self.kind = kind
        self.text = text
        self.line = line


def _tokenize(text):
    tokens = []
    line = 1
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue
        if ch == "#":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        match = _TOKEN_RE.match(text, i)
        if not match:
            raise _fail(line, f"unexpected character {ch!r}.")
        kind = match.lastgroup
        raw = match.group()
        if kind == "string":
            body = raw[1:-1]
            value = bytes(body, "utf-8").decode("unicode_escape")
            tokens.append(_Token("string", value, line))
        elif kind == "punct":
            tokens.append(_Token("punct", raw, line))
        else:
            tokens.append(_Token(kind, raw, line))
        if kind == "string":
            line += raw.count("\n")
        i = match.end()
    tokens.append(_Token("eof", "", line))
    return tokens


class _Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos]

    def next(self):
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def fail(self, token, message):
        raise _fail(token.line, message)

    def _describe(self, token):
        return "end of input" if token.kind == "eof" else f"'{token.text}'"

    def expect_punct(self, p):
        token = self.next()
        if token.kind != "punct" or token.text != p:
            self.fail(token, f"expected '{p}' but found {self._describe(token)}.")
        return token

    def expect_ident(self, what):
        token = self.next()
        if token.kind != "ident":
            self.fail(token, f"expected {what} but found {self._describe(token)}.")
        return token

    def expect_number(self, what):
        token = self.next()
        if token.kind != "number":
            self.fail(token, f"expected {what} but found {self._describe(token)}.")
        return token

    def skip_sep(self):
        while self.peek().kind == "punct" and self.peek().text in (";", ","):
            self.pos += 1

    def parse_document(self):
        raw_models, raw_enums, raw_unions = [], [], []
        while self.peek().kind != "eof":
            keyword = self.expect_ident("a declaration ('enum', 'model' or 'union')")
            if keyword.text == "enum":
                raw_enums.append(self._parse_enum(keyword))
            elif keyword.text == "model":
                raw_models.append(self._parse_model(keyword))
            elif keyword.text == "union":
                raw_unions.append(self._parse_union(keyword))
            else:
                self.fail(keyword, f"expected 'enum', 'model' or 'union' but found '{keyword.text}'.")
        return raw_models, raw_enums, raw_unions

    def _parse_enum(self, keyword):
        name_tok = self.expect_ident("an enum name")
        self.expect_punct(":")
        underlying_tok = self.expect_ident("an enum underlying type")
        self.expect_punct("{")
        members = []
        while not (self.peek().kind == "punct" and self.peek().text == "}"):
            if self.peek().kind == "eof":
                self.fail(self.peek(), f"enum '{name_tok.text}' is missing its closing '}}'.")
            member_tok = self.expect_ident("an enum member name")
            self.expect_punct("=")
            negative = self.peek().kind == "punct" and self.peek().text == "-"
            if negative:
                self.pos += 1
            value_tok = self.expect_number("an enum member value")
            members.append((member_tok.text, (-1 if negative else 1) * int(value_tok.text), member_tok.line))
            self.skip_sep()
        self.expect_punct("}")
        return {"name": name_tok.text, "underlying": underlying_tok.text, "members": members, "line": keyword.line}

    def _parse_model(self, keyword):
        name_tok = self.expect_ident("a model name")
        self.expect_punct("{")
        fields = []
        while not (self.peek().kind == "punct" and self.peek().text == "}"):
            if self.peek().kind == "eof":
                self.fail(self.peek(), f"model '{name_tok.text}' is missing its closing '}}'.")
            order_tok = self.expect_number("a field order")
            self.expect_punct(":")
            type_tok = self.expect_ident("a field type")
            type_text = type_tok.text
            is_list = False
            is_array = False
            if type_text == "list" and self.peek().kind == "punct" and self.peek().text == "<":
                self.pos += 1
                inner_tok = self.expect_ident("a list element type")
                type_text = inner_tok.text
                self.expect_punct(">")
                is_list = True
            if self.peek().kind == "punct" and self.peek().text == "[":
                self.pos += 1
                self.expect_punct("]")
                is_array = True
            field_name_tok = self.expect_ident("a field name")
            options = {}
            if self.peek().kind == "punct" and self.peek().text == "(":
                self.pos += 1
                while True:
                    opt_tok = self.expect_ident("an option name")
                    if self.peek().kind == "punct" and self.peek().text == "=":
                        self.pos += 1
                        value_tok = self.next()
                        if value_tok.kind not in ("ident", "string", "number"):
                            self.fail(value_tok, f"expected a value for option '{opt_tok.text}'.")
                        options[opt_tok.text] = value_tok.text
                    else:
                        options[opt_tok.text] = "true"
                    if self.peek().kind == "punct" and self.peek().text == ",":
                        self.pos += 1
                        continue
                    break
                self.expect_punct(")")
            fields.append({
                "order": int(order_tok.text), "type_text": type_text,
                "is_list": is_list, "is_array": is_array,
                "name": field_name_tok.text, "options": options, "line": order_tok.line,
            })
            self.skip_sep()
        self.expect_punct("}")
        return {"name": name_tok.text, "fields": fields, "line": keyword.line}

    def _parse_union(self, keyword):
        name_tok = self.expect_ident("a union name")
        self.expect_punct("{")
        cases = []
        while not (self.peek().kind == "punct" and self.peek().text == "}"):
            if self.peek().kind == "eof":
                self.fail(self.peek(), f"union '{name_tok.text}' is missing its closing '}}'.")
            tag_tok = self.expect_number("a union tag")
            self.expect_punct(":")
            case_tok = self.expect_ident("a union case model name")
            cases.append((int(tag_tok.text), case_tok.text, tag_tok.line))
            self.skip_sep()
        self.expect_punct("}")
        return {"name": name_tok.text, "cases": cases, "line": keyword.line}


def parse_idl(text):
    """Parses IDL text into ``{"models": [ModelDef...], "enums": [EnumDef...],
    "unions": [UnionDef...]}`` (source order per kind), usable with
    serialize/deserialize and every schema exporter in ``schema.py``.
    Raises ``ScribeFormatError`` (with the line number) on syntax errors,
    unknown types or options, duplicate declarations/orders, and invalid
    enum/union shapes."""
    if text is None:
        raise ScribeFormatError("parse_idl expects IDL text, got None.")
    raw_models, raw_enums, raw_unions = _Parser(_tokenize(text)).parse_document()

    declared = {}

    def declare(name, line):
        if name in declared:
            raise _fail(line, f"duplicate declaration '{name}'.")
        declared[name] = line

    for e in raw_enums:
        declare(e["name"], e["line"])
    for m in raw_models:
        declare(m["name"], m["line"])
    for u in raw_unions:
        declare(u["name"], u["line"])

    enums = []
    enum_by_name = {}
    for raw in raw_enums:
        if raw["underlying"] not in _INTEGRAL:
            raise _fail(raw["line"], f"enum '{raw['name']}' underlying type '{raw['underlying']}' is not an integral type.")
        values = {}
        seen_values = {}
        for member_name, member_value, member_line in raw["members"]:
            if member_name in values:
                raise _fail(member_line, f"duplicate member '{member_name}' in enum '{raw['name']}'.")
            if member_value in seen_values:
                raise _fail(member_line, f"duplicate value {member_value} in enum '{raw['name']}' ('{seen_values[member_value]}' and '{member_name}').")
            values[member_name] = member_value
            seen_values[member_value] = member_name
        defn = EnumDef(underlying=_SCALARS[raw["underlying"]], name=raw["name"], values=values)
        enums.append(defn)
        enum_by_name[raw["name"]] = defn

    models = []
    model_by_name = {}
    for raw in raw_models:
        defn = ModelDef(name=raw["name"], fields=[])
        models.append(defn)
        model_by_name[raw["name"]] = defn

    unions = []
    union_by_name = {}
    for raw in raw_unions:
        defn = UnionDef(name=raw["name"], cases={})
        unions.append(defn)
        union_by_name[raw["name"]] = defn

    def resolve_element(type_text, line, as_element):
        if type_text == "bytes":
            if as_element:
                raise _fail(line, "'bytes' cannot be a collection element type.")
            return TypeOptions(type="bytes")
        scalar = _SCALARS.get(type_text)
        if scalar is not None:
            return TypeOptions(type=scalar)
        if type_text in enum_by_name:
            return TypeOptions(type="enum", enum_type=enum_by_name[type_text])
        if type_text in model_by_name:
            return TypeOptions(type="model", model=model_by_name[type_text])
        if type_text in union_by_name:
            return TypeOptions(type="union", union=union_by_name[type_text])
        raise _fail(line, f"unknown type '{type_text}'.")

    def int_option(value, opt_name, line):
        if not re.fullmatch(r"-?[0-9]+", value):
            raise _fail(line, f"option '{opt_name}' expects an integer but found '{value}'.")
        return int(value)

    formats = {
        "default": "default", "uint24": "uint24", "int24": "int24",
        "uint48": "uint48", "int48": "int48", "varuint32": "varUInt32",
        "varint32": "varInt32", "sevenbit": "sevenBit", "sevenbitencodedint": "sevenBit",
    }
    prefixes = {"varuint32": "varUInt32", "u8": "u8", "u16": "u16", "u32": "u32", "none": "none"}
    encodings = {"utf8": "utf8", "ascii": "ascii", "latin1": "latin1", "utf16": "utf16"}

    for raw in raw_models:
        model = model_by_name[raw["name"]]
        field_names = set()
        order_groups = {}
        for field in raw["fields"]:
            if field["name"] in field_names:
                raise _fail(field["line"], f"duplicate field name '{field['name']}' in model '{raw['name']}'.")
            field_names.add(field["name"])
            order_groups.setdefault(field["order"], []).append(field)
        for order, group in order_groups.items():
            if len(group) > 1 and not all("bitWidth" in f["options"] for f in group):
                raise _fail(group[1]["line"], f"duplicate order {order} in model '{raw['name']}' (only bit fields may share an order).")

        for field in raw["fields"]:
            element = resolve_element(field["type_text"], field["line"], field["is_list"] or field["is_array"])
            defn = FieldDef(
                type=element.type, endian=element.endian, format=element.format,
                length_prefix=element.length_prefix, text_encoding=element.text_encoding,
                fixed_length=element.fixed_length, model=element.model, union=element.union,
                enum_type=element.enum_type, element=element.element, converter=element.converter,
                collection=element.collection,
                name=field["name"], order=field["order"],
            )
            if field["is_array"]:
                defn.type = "array"
                defn.element = element
                defn.collection = "array"
            if field["is_list"]:
                defn.type = "array"
                defn.element = element
                defn.collection = "list"
            for opt_name, opt_value in field["options"].items():
                if opt_name == "format":
                    fmt = formats.get(opt_value.lower())
                    if fmt is None:
                        raise _fail(field["line"], f"unknown format '{opt_value}' on member '{field['name']}'.")
                    if fmt != "default":
                        defn.format = fmt
                elif opt_name == "endian":
                    if opt_value not in ("little", "big"):
                        raise _fail(field["line"], f"option 'endian' on member '{field['name']}' must be 'little' or 'big'.")
                    defn.endian = opt_value
                elif opt_name == "prefix":
                    prefix = prefixes.get(opt_value.lower())
                    if prefix is None:
                        raise _fail(field["line"], f"unknown prefix '{opt_value}' on member '{field['name']}'.")
                    defn.length_prefix = prefix
                elif opt_name == "encoding":
                    encoding = encodings.get(opt_value.lower().replace("-", ""))
                    if encoding is None:
                        raise _fail(field["line"], f"unknown encoding '{opt_value}' on member '{field['name']}'.")
                    defn.text_encoding = encoding
                elif opt_name == "fixedLength":
                    defn.fixed_length = int_option(opt_value, opt_name, field["line"])
                elif opt_name == "padAfter":
                    defn.pad_after = int_option(opt_value, opt_name, field["line"])
                elif opt_name == "bitOffset":
                    defn.bit_offset = int_option(opt_value, opt_name, field["line"])
                elif opt_name == "bitWidth":
                    defn.bit_width = int_option(opt_value, opt_name, field["line"])
                elif opt_name == "countFrom":
                    defn.count_from = opt_value
                elif opt_name == "when":
                    defn.when = opt_value
                elif opt_name == "optional":
                    if opt_value == "true":
                        defn.optional = True
                    elif opt_value == "false":
                        defn.optional = False
                    else:
                        raise _fail(field["line"], f"option 'optional' on member '{field['name']}' must be true or false.")
                else:
                    raise _fail(field["line"], f"unknown option '{opt_name}' on member '{field['name']}'.")
            model.fields.append(defn)

    case_owner = {}
    for raw in raw_unions:
        union = union_by_name[raw["name"]]
        tags = set()
        for tag, type_name, case_line in raw["cases"]:
            case_model = model_by_name.get(type_name)
            if case_model is None:
                raise _fail(case_line, f"union '{raw['name']}' case '{type_name}' is not a declared model.")
            if tag in tags:
                raise _fail(case_line, f"duplicate tag {tag} in union '{raw['name']}'.")
            tags.add(tag)
            owner = case_owner.get(type_name)
            if owner is not None and owner != raw["name"]:
                raise _fail(case_line, f"model '{type_name}' is a case of both '{owner}' and '{raw['name']}'.")
            case_owner[type_name] = raw["name"]
            union.cases[tag] = case_model

    return {"models": models, "enums": enums, "unions": unions}
