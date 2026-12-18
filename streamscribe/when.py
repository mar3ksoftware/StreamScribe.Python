"""Conditional members (WIRE-SPEC section 8): grammar is a bare member name
(bool true / integral non-zero) or "Member == literal" / "Member !=
literal", where literals are booleans, enum member names, or integers
(decimal or 0x hex)."""

import re
import weakref
from dataclasses import dataclass
from typing import Optional

from .errors import ScribeFormatError
from .primitives import get_member


@dataclass
class WhenCondition:
    """A parsed `when` condition: a source member plus truthiness or an equality/inequality test against a literal."""
    source: str
    op: str  # 'eq' | 'ne' | 'truthy'
    literal: object = None


_when_cache = {}


def _parse_when_literal(text, source):
    t = text.strip()
    if source.type == "bool":
        if t == "true":
            return True
        if t == "false":
            return False
        raise ScribeFormatError(f"When literal '{text}' is not a boolean (member '{source.name}').")
    if source.type == "enum" and source.enum_type is not None and source.enum_type.values and t in source.enum_type.values:
        return source.enum_type.values[t]
    if re.match(r"^-?0x[0-9a-fA-F]+$", t):
        negative = t.startswith("-")
        v = int(t.replace("-", ""), 16)
        return -v if negative else v
    if re.match(r"^-?\d+$", t):
        return int(t)
    if source.type == "enum":
        underlying = source.enum_type.underlying if source.enum_type is not None else "enum"
        raise ScribeFormatError(
            f"When literal '{text}' is not a known {underlying} member name or number (member '{source.name}')."
        )
    raise ScribeFormatError(f"When literal '{text}' is not an integer (member '{source.name}').")


def get_when(field, model):
    """Parse (and cache) a field's `when` condition against its model; raises `ScribeFormatError` for malformed conditions or unknown source members."""
    key = id(field)
    cached = _when_cache.get(key)
    if cached is not None and cached[0]() is field and cached[2] == field.when:
        return cached[1]
    match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:(==|!=)\s*(.+?)\s*)?$", (field.when or "").strip())
    if not match:
        raise ScribeFormatError(f"Invalid When condition '{field.when}' on member '{field.name}'.")
    source_name = match.group(1)
    source = next((f for f in model.fields if f.name == source_name), None)
    if source is None:
        raise ScribeFormatError(f"When on member '{field.name}' refers to unknown member '{source_name}'.")
    if match.group(2) is None:
        condition = WhenCondition(source=source_name, op="truthy")
    else:
        condition = WhenCondition(
            source=source_name,
            op="eq" if match.group(2) == "==" else "ne",
            literal=_parse_when_literal(match.group(3), source),
        )
    ref = weakref.ref(field, lambda _r, k=key: _when_cache.pop(k, None))
    _when_cache[key] = (ref, condition, field.when)
    return condition


def _values_equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def evaluate_when(condition, obj):
    """Evaluate a parsed `when` condition against a (partially) decoded or encoding object."""
    v = get_member(obj, condition.source)
    if condition.op == "truthy":
        if isinstance(v, bool):
            return v
        return v is not None and v != 0
    eq = _values_equal(v, condition.literal)
    return eq if condition.op == "eq" else not eq
