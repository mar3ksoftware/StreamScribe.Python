"""Debug tooling mirroring ScribeDebug in .NET: wire baselines
(DumpBaseline / VerifyBaseline / BaselinesMatch) and Inspect, the annotated
hex-dump that decodes bytes member by member with byte spans."""

import re
import uuid
from collections import deque
from typing import Optional
from dataclasses import dataclass, field as dc_field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .converters import resolve_named_converter
from .errors import ScribeFormatError, ScribeTruncatedInputError
from .layout import canonical_when
from .options import resolve_options
from .primitives import (
    EPOCH,
    ScribeDateTimeOffset,
    get_member,
    is_signed_scalar,
    read_primitive,
    underlying_of,
)
from .reader import WireReader
from .text import decode_fixed_text, decode_text
from .types import ModelDef, UnionDef, resolve_endian, resolve_prefix
from .when import evaluate_when, get_when


def _is_union_def(plan):
    return isinstance(plan, UnionDef)


def _short_name(full_name):
    dot = full_name.rfind(".")
    return full_name[dot + 1:] if dot >= 0 else full_name


def _sorted_fields(model):
    return sorted(model.fields, key=lambda f: (f.order, f.bit_offset or 0))


def _nested_plan_of(t):
    if t.type == "model":
        return t.model
    if t.type == "union":
        return t.union
    if t.type == "array":
        element = t.element
        if isinstance(element, dict):
            from .types import type_options_from_dict
            element = type_options_from_dict(element)
        if element is None:
            from .types import TypeOptions
            element = TypeOptions(type="int32")
        return _nested_plan_of(element)
    return None


def _resolve_plan(plan):
    if isinstance(plan, (ModelDef, UnionDef)):
        return plan
    if isinstance(plan, dict):
        from .types import model_from_dict, union_from_dict
        return union_from_dict(plan) if "cases" in plan else model_from_dict(plan)
    raise ScribeFormatError(f"Expected a model or union definition, got {plan!r}.")


# ---------------------------------------------------------------------------
# Wire baseline (ScribeDebug.DumpBaseline / VerifyBaseline / BaselinesMatch).
# ---------------------------------------------------------------------------


@dataclass
class _BaselineEntry:
    members: dict = dc_field(default_factory=dict)
    cases: list = dc_field(default_factory=list)  # [{"tag": int, "case_name": str}]


BASELINE_HEADER_1 = "# StreamScribe wire baseline v1. Lines: 'Type.Member: Order' and 'Type#tag: Case'."
BASELINE_HEADER_2 = "# Regenerate with ScribeDebug.DumpBaseline() only for intentional protocol changes and review the diff."


def _parse_baseline(text):
    result = {}
    lines = text.split("\n")

    def parse_int_strict(s):
        return int(s) if re.match(r"^[+-]?\d+$", s) else None

    for i, raw_line in enumerate(lines):
        line = raw_line.strip()
        if len(line) == 0 or line.startswith("#"):
            continue
        colon = line.rfind(":")
        if colon < 0:
            raise ScribeFormatError(f"Malformed baseline line {i + 1}: '{line}'.")
        left = line[:colon].strip()
        right = line[colon + 1:].strip()
        hash_pos = left.find("#")
        if hash_pos >= 0:
            union_type_name = left[:hash_pos]
            tag = parse_int_strict(left[hash_pos + 1:].strip())
            if tag is None or len(right) == 0:
                raise ScribeFormatError(f"Malformed baseline line {i + 1}: '{line}'.")
            entry = result.setdefault(union_type_name, _BaselineEntry())
            entry.cases.append({"tag": tag, "case_name": right})
        else:
            dot = left.rfind(".")
            order = parse_int_strict(right)
            if dot < 0 or order is None:
                raise ScribeFormatError(f"Malformed baseline line {i + 1}: '{line}'.")
            member_type_name = left[:dot]
            member_name = left[dot + 1:]
            entry = result.setdefault(member_type_name, _BaselineEntry())
            entry.members[member_name] = order
    return result


def _collect_baseline_plans(roots):
    ordered = []
    seen = set()
    queue = deque()

    def try_add(plan):
        if plan.name in seen:
            return False
        seen.add(plan.name)
        ordered.append(plan)
        queue.append(plan)
        return True

    for root in roots:
        try_add(_resolve_plan(root))
    while queue:
        current = queue.popleft()
        if _is_union_def(current):
            for case_model in current.cases.values():
                try_add(case_model)
            continue
        for field in current.fields:
            nested = _nested_plan_of(field)
            if nested is not None:
                try_add(nested)
    return ordered


def dump_baseline(roots):
    """Dumps the wire baseline for protocol entry points: one sorted line per
    member (``Type.Member: Order``) and per union case (``Type#tag: Case``), with
    nested and case types followed transitively. LF endings, no trailing newline."""
    ordered = sorted(_collect_baseline_plans(roots), key=lambda p: p.name)
    lines = [BASELINE_HEADER_1, BASELINE_HEADER_2]
    for plan in ordered:
        if _is_union_def(plan):
            for tag, case_model in sorted(plan.cases.items(), key=lambda kv: kv[0]):
                lines.append(f"{plan.name}#{tag}: {case_model.name}")
            continue
        members = sorted(_sorted_fields(plan), key=lambda f: (f.order, f.name))
        for member in members:
            lines.append(f"{plan.name}.{member.name}: {member.order}")
    return "\n".join(lines)


def _format_cases(cases):
    return ",".join(f"{tag}:{cases[tag]}" for tag in sorted(cases))


def verify_baseline(baseline_text, roots):
    """Verifies a checked-in baseline against the current models. Removing a type
    or member, renumbering, changing a union case set, or adding a required
    member throws; adding an optional member and new model types are allowed."""
    baseline = _parse_baseline(baseline_text)
    current = {plan.name: plan for plan in _collect_baseline_plans(roots)}

    problems = []
    for type_name, base_entry in baseline.items():
        plan = current.get(type_name)
        if plan is None:
            problems.append(f"Type '{type_name}' is in the baseline but no longer reachable from the protocol roots.")
            continue
        fields = [] if _is_union_def(plan) else plan.fields
        by_name = {f.name: f for f in fields}
        for member_name, base_order in base_entry.members.items():
            member = by_name.get(member_name)
            if member is None:
                problems.append(f"Member '{type_name}.{member_name}' was removed (baseline order {base_order}).")
            elif member.order != base_order:
                problems.append(
                    f"Member '{type_name}.{member_name}' moved from order {base_order} to {member.order}. "
                    "Renumbering breaks the wire format."
                )
        for member in fields:
            if member.name not in base_entry.members and not member.optional:
                problems.append(
                    f"Member '{type_name}.{member.name}' (order {member.order}) is new and required. "
                    "Only optional members may be added."
                )
        base_cases = {c["tag"]: c["case_name"] for c in base_entry.cases}
        current_cases = {}
        if _is_union_def(plan):
            for tag, case_model in plan.cases.items():
                current_cases[int(tag)] = case_model.name
        if base_cases != current_cases:
            problems.append(
                f"Union '{type_name}' changed case set (baseline [{_format_cases(base_cases)}], "
                f"now [{_format_cases(current_cases)}]). Case changes break the wire format."
            )
    if problems:
        raise ScribeFormatError("Wire baseline drift detected:\n- " + "\n- ".join(problems))


def baselines_match(expected, actual):
    """Checks whether two saved baselines record the same member orders and union case sets
    (ignores line order and comments)."""
    left = _parse_baseline(expected)
    right = _parse_baseline(actual)
    if len(left) != len(right):
        return False
    for type_name, entry in left.items():
        other = right.get(type_name)
        if other is None or len(entry.members) != len(other.members):
            return False
        for member, order in entry.members.items():
            if other.members.get(member) != order:
                return False
        a_cases = sorted(entry.cases, key=lambda c: (c["tag"], c["case_name"]))
        b_cases = sorted(other.cases, key=lambda c: (c["tag"], c["case_name"]))
        if a_cases != b_cases:
            return False
    return True


# ---------------------------------------------------------------------------
# Inspect: annotated hex-dump walk (ScribeDebug.Inspect).
# ---------------------------------------------------------------------------

MAX_INSPECT_LINES = 20000
MAX_INSPECT_HEX_BYTES = 16
MAX_INSPECT_PREVIEW_CHARS = 48

CLR_SHORT = {
    "bool": "Boolean", "byte": "Byte", "sbyte": "SByte", "int16": "Int16",
    "uint16": "UInt16", "char": "Char", "int32": "Int32", "uint32": "UInt32",
    "int64": "Int64", "uint64": "UInt64", "float16": "Half", "float32": "Single",
    "float64": "Double", "guid": "Guid", "datetime": "DateTime", "timespan": "TimeSpan",
    "datetimeoffset": "DateTimeOffset", "decimal": "Decimal",
}

FORMAT_NAME = {
    "default": "Default", "uint24": "UInt24", "int24": "Int24", "uint48": "UInt48",
    "int48": "Int48", "varUInt32": "VarUInt32", "varInt32": "VarInt32", "sevenBit": "SevenBit",
}

PREFIX_NAME = {
    "varUInt32": "VarUInt32", "u8": "U8", "u16": "U16", "u32": "U32", "none": "None",
}

ENCODING_NAME = {"utf8": "Utf8", "ascii": "Ascii", "latin1": "Latin1", "utf16": "Utf16"}


class _FatalInspectError(ScribeFormatError):
    """Errors that propagate out of inspect (unknown union tag, depth cap) instead of becoming markers."""
    pass


def _endian_name(endian):
    return "Little" if endian == "little" else "Big"


def _truncate_preview(text):
    return text[:MAX_INSPECT_PREVIEW_CHARS] + "…" if len(text) > MAX_INSPECT_PREVIEW_CHARS else text


def _hex_preview(data):
    if len(data) == 0:
        return "<empty>"
    shown = bytes(data[:8])
    hex_text = shown.hex()
    return hex_text + "…" if len(data) > 8 else hex_text


TICKS_PER_MS = 10000
EPOCH_TICKS_1970 = 621355968000000000


def _pad2(n):
    return str(n).rjust(2, "0")


def _format_fraction(ticks_remainder):
    # ticks_remainder: sub-second ticks (0..9,999,999), rendered trimmed like .NET.
    if ticks_remainder == 0:
        return ""
    return "." + str(ticks_remainder).rjust(7, "0").rstrip("0")


def _format_date_time_ticks(total_ticks):
    # Truncating (toward zero) division, like .NET BigInteger division in TS.
    ms = abs(total_ticks) // TICKS_PER_MS
    if total_ticks < 0:
        ms = -ms
    frac = total_ticks - ms * TICKS_PER_MS
    try:
        d = EPOCH + timedelta(milliseconds=ms)
    except OverflowError:
        return str(total_ticks)
    date = f"{_pad2(d.month)}/{_pad2(d.day)}/{str(d.year).rjust(4, '0')}"
    time = f"{_pad2(d.hour)}:{_pad2(d.minute)}:{_pad2(d.second)}"
    return f"{date} {time}{_format_fraction(frac if frac >= 0 else -frac)}"


def _format_time_span(ticks):
    negative = ticks < 0
    rest = -ticks if negative else ticks
    frac_ticks = rest % 10_000_000
    rest //= 10_000_000
    seconds = rest % 60
    rest //= 60
    minutes = rest % 60
    rest //= 60
    hours = rest % 24
    days = rest // 24
    hms = f"{_pad2(hours)}:{_pad2(minutes)}:{_pad2(seconds)}{_format_fraction(frac_ticks)}"
    return f"{'-' if negative else ''}{f'{days}.' if days > 0 else ''}{hms}"


def _preview_value(value, hint):
    if value is None:
        return "null"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"byte[{len(value)}] {_hex_preview(value)}"
    if isinstance(value, str):
        if hint in ("decimal", "guid", "char"):
            return _truncate_preview(value)
        return '"' + _truncate_preview(value.replace("\\", "\\\\").replace('"', '\\"')) + '"'
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, Decimal):
        return _truncate_preview(format(value, "f"))
    if isinstance(value, uuid.UUID):
        return _truncate_preview(str(value))
    if isinstance(value, int):
        return _truncate_preview(_format_time_span(value) if hint == "timespan" else str(value))
    if isinstance(value, float):
        return _truncate_preview(_format_float(value))
    if isinstance(value, datetime):
        ms = _datetime_ms(value)
        return _truncate_preview(_format_date_time_ticks(ms * TICKS_PER_MS + EPOCH_TICKS_1970))
    if isinstance(value, ScribeDateTimeOffset):
        local = _format_date_time_ticks(value.ticks + value.offset_minutes * 600_000_000)
        sign = "-" if value.offset_minutes < 0 else "+"
        abs_off = abs(value.offset_minutes)
        return _truncate_preview(f"{local}{sign}{_pad2(abs_off // 60)}:{_pad2(abs_off % 60)}")
    if isinstance(value, dict) and "ticks" in value and ("offsetMinutes" in value or "offset_minutes" in value):
        ticks = value["ticks"]
        offset_minutes = value.get("offsetMinutes", value.get("offset_minutes"))
        local = _format_date_time_ticks(int(ticks) + int(offset_minutes) * 600_000_000)
        sign = "-" if offset_minutes < 0 else "+"
        abs_off = abs(int(offset_minutes))
        return _truncate_preview(f"{local}{sign}{_pad2(abs_off // 60)}:{_pad2(abs_off % 60)}")
    return _truncate_preview(str(value))


def _format_float(value):
    # JS String(number) and Python str(float) differ in style (e.g. 1e+21 vs
    # 1e+21); keep Python's rendering — previews are diagnostic text.
    if value != value:
        return "NaN"
    if value == float("inf"):
        return "Infinity"
    if value == float("-inf"):
        return "-Infinity"
    return repr(value)


def _datetime_ms(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    delta = value.astimezone(timezone.utc) - EPOCH
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


_NON_SCALAR_TYPES = {"string", "bytes", "enum", "model", "union", "array", "custom"}


def _is_scalar_type(type_name):
    return type_name not in _NON_SCALAR_TYPES


@dataclass
class ScribeInspectEntry:
    """One structured row of an inspect walk: a decoded member (or a marker
    for absent/truncated data) with its byte span in the inspected buffer.

    The data behind ``inspect``'s text dump, for callers that render, filter,
    or navigate the decode themselves. Spans are half-open
    ``[offset, end_offset)`` ranges; nested members repeat the parent span or
    their own sub-range exactly as the text dump reports them.
    """

    offset: int
    end_offset: int
    path: str
    description: str
    preview: Optional[str] = None
    is_marker: bool = False


class _InspectWalk:
    def __init__(self, reader, data, options):
        self.output = ""
        self.entries = []
        self.lines = 0
        self.capped = False
        self._reader = reader
        self._data = bytes(data)
        self._options = options

    def _hex_span(self, start, end):
        lo = min(start, len(self._data))
        hi = min(end, len(self._data))
        if hi <= lo:
            return ""
        slice_bytes = self._data[lo:hi]
        shown = min(len(slice_bytes), MAX_INSPECT_HEX_BYTES)
        hex_text = slice_bytes[:shown].hex()
        return hex_text + "…" if len(slice_bytes) > MAX_INSPECT_HEX_BYTES else hex_text

    def line(self, start, end, path, description, preview):
        """Append one inspected member line (offset span, path, description, optional preview and hex) to the report."""
        if self.capped:
            return
        if self.lines >= MAX_INSPECT_LINES:
            self.capped = True
            self.output += "<... truncated: too many entries>\n"
            self.entries.append(ScribeInspectEntry(-1, -1, "", "truncated: too many entries", None, True))
            return
        self.lines += 1
        self.entries.append(ScribeInspectEntry(start, end, path, description, preview, False))
        text = f"{start:04x}..{end:04x}  {path} : {description}"
        if preview is not None:
            text += f" = {preview}"
        hex_text = self._hex_span(start, end)
        if len(hex_text) > 0:
            text += f"  | {hex_text}"
        self.output += text + "\n"

    def marker(self, path, note):
        """Append a marker line to the inspection report."""
        if self.capped:
            return
        if self.lines >= MAX_INSPECT_LINES:
            self.capped = True
            self.output += "<... truncated: too many entries>\n"
            self.entries.append(ScribeInspectEntry(-1, -1, "", "truncated: too many entries", None, True))
            return
        self.lines += 1
        self.entries.append(ScribeInspectEntry(-1, -1, path, note, None, True))
        self.output += f"----..----  {path} : <{note}>\n"

    def plan(self, plan, path, depth):
        """Walk a model/union plan at the current offset, appending inspected entries and advancing the cursor."""
        if depth > self._options.max_depth:
            raise _FatalInspectError(
                f"Maximum deserialization depth {self._options.max_depth} exceeded at '{path}'. "
                "The data is nested deeper than allowed."
            )
        if _is_union_def(plan):
            self._union(plan, path, depth)
            return
        model = plan
        fields = _sorted_fields(model)
        values = [None] * len(fields)
        i = 0
        while i < len(fields):
            field = fields[i]
            if field.bit_width is not None:
                group = [f for f in fields if f.order == field.order and f.bit_width is not None]
                endian = resolve_endian(group[0], model)
                storage = _bit_storage(group)
                start = self._reader.position
                packed = self._read_unit(storage, endian)
                end = self._reader.position
                for k, gf in enumerate(group):
                    value = _decode_bits(packed, gf)
                    values[i + k] = value
                    self.line(
                        start, end, f"{path}.{gf.name}",
                        f"bits {gf.bit_offset or 0}+{gf.bit_width} of {storage} ({_endian_name(endian)})",
                        _preview_value(value, underlying_of(gf)),
                    )
                i += len(group)
                continue
            if field.optional and self._reader.remaining == 0:
                self.marker(f"{path}.{field.name}", "absent: end of input")
                break
            if field.when is not None:
                condition = get_when(field, model)
                owner = {f.name: values[idx] for idx, f in enumerate(fields)}
                if not evaluate_when(condition, owner):
                    canonical = canonical_when(field, model)
                    note = (
                        f"absent: When '{canonical}' was not true"
                        if condition.op == "truthy"
                        else f"absent: condition '{canonical}' was not satisfied"
                    )
                    self.marker(f"{path}.{field.name}", note)
                    i += 1
                    continue
            values[i] = self._member(field, model, path, values, fields, depth)
            if (field.pad_after or 0) > 0:
                pad_start = self._reader.position
                self._reader.skip(field.pad_after)
                self.line(pad_start, self._reader.position, f"{path}.{field.name}", f"pad {field.pad_after}", None)
            i += 1

    def _union(self, union, path, depth):
        start = self._reader.position
        tag = self._reader.read_var_uint32()
        end = self._reader.position
        case_model = union.cases.get(tag)
        if case_model is None:
            raise _FatalInspectError(
                f"Unknown union tag {tag} for '{union.name}'. "
                "The peer speaks a newer protocol version; update this end."
            )
        self.line(start, end, path, "union tag", f"{tag} ({case_model.name})")
        self.plan(case_model, path, depth + 1)

    def _read_unit(self, storage, endian):
        if storage == 8:
            return self._reader.read_uint8()
        if storage == 16:
            return self._reader.read_uint16(endian)
        if storage == 32:
            return self._reader.read_uint32(endian)
        return self._reader.read_uint64(endian)

    def _count_from_value(self, field, fields, values):
        idx = next((k for k, f in enumerate(fields) if f.name == field.count_from), -1)
        raw = values[idx] if idx >= 0 else None
        return self._reader.check_length(raw if isinstance(raw, int) and not isinstance(raw, bool) else _bad_count(raw))

    def _framing(self, field, model):
        if (field.fixed_length or 0) > 0:
            return f"fixed {field.fixed_length}"
        if field.count_from is not None:
            return f"count from {field.count_from}"
        return f"prefix {PREFIX_NAME[resolve_prefix(field, model)]}"

    def _member(self, field, model, path, values, fields, depth):
        at = f"{path}.{field.name}"
        endian = resolve_endian(field, model)
        hint = underlying_of(field) if (field.type == "enum" or _is_scalar_type(field.type)) else None

        if field.converter_name is not None and field.converter is None:
            start = self._reader.position
            converter = resolve_named_converter(field.converter_name, field.type, field.name)
            ctx = _converter_ctx(endian, self._options)
            value = converter.read(self._reader, ctx)
            self.line(start, self._reader.position, at, f"inline converter '{field.converter_name}'", _preview_value(value, hint))
            return value
        if field.converter is not None:
            start = self._reader.position
            value = field.converter.read(self._reader, _converter_ctx(endian, self._options))
            self.line(
                start, self._reader.position, at,
                f"converter {field.converter.name or 'custom'}",
                _preview_value(value, hint),
            )
            return value

        if field.type == "string":
            start = self._reader.position
            text = self._read_string_like(field, model, fields, values, endian)
            self.line(
                start, self._reader.position, at,
                f"string ({ENCODING_NAME[field.text_encoding or 'utf8']}, {self._framing(field, model)})",
                _preview_value(text, None),
            )
            return text
        if field.type == "bytes":
            start = self._reader.position
            data = self._read_bytes_like(field, model, fields, values, endian)
            self.line(start, self._reader.position, at, f"bytes ({self._framing(field, model)})", _preview_value(data, None))
            return data
        if field.type == "array":
            if depth + 1 > self._options.max_depth:
                raise _FatalInspectError(
                    f"Maximum deserialization depth {self._options.max_depth} exceeded at '{at}'. "
                    "The data is nested deeper than allowed."
                )
            count_start = self._reader.position
            if (field.fixed_length or 0) > 0:
                count = self._reader.check_length(field.fixed_length)
            elif field.count_from is not None:
                count = self._count_from_value(field, fields, values)
            else:
                count = self._reader.read_length_prefix(resolve_prefix(field, model), endian)
            kind_name = "list" if field.collection == "list" else "array"
            self.line(count_start, self._reader.position, at, f"{kind_name} of {_describe_element(field, model)} [{count}]", None)
            for n in range(count):
                self._element(field, model, f"{at}[{n}]", depth + 1)
            return None
        if field.type == "model":
            self.line(self._reader.position, self._reader.position, at, f"nested {field.model.name}", None)
            self.plan(field.model, at, depth + 1)
            return None
        if field.type == "union":
            self.line(self._reader.position, self._reader.position, at, f"nested {field.union.name}", None)
            self.plan(field.union, at, depth + 1)
            return None

        start = self._reader.position
        value = read_primitive(self._reader, field, endian)
        self.line(start, self._reader.position, at, _describe_primitive(field, model), _preview_value(value, hint))
        return value

    def _read_string_like(self, field, model, fields, values, endian):
        encoding = field.text_encoding or "utf8"
        if (field.fixed_length or 0) > 0:
            self._reader.check_length(field.fixed_length)
            return decode_fixed_text(self._reader.read_fixed_bytes(field.fixed_length), encoding, endian)
        if field.count_from is not None:
            count = self._count_from_value(field, fields, values)
        else:
            count = self._reader.read_length_prefix(resolve_prefix(field, model), endian)
        return decode_text(self._reader.read_bytes_exact(count), encoding, endian)

    def _read_bytes_like(self, field, model, fields, values, endian):
        if (field.fixed_length or 0) > 0:
            self._reader.check_length(field.fixed_length)
            return self._reader.read_fixed_bytes(field.fixed_length)
        if field.count_from is not None:
            count = self._count_from_value(field, fields, values)
        else:
            count = self._reader.read_length_prefix(resolve_prefix(field, model), endian)
        return self._reader.read_bytes_exact(count)

    def _element(self, field, model, path, depth):
        el = field.element
        if isinstance(el, dict):
            from .types import type_options_from_dict
            el = type_options_from_dict(el)
        endian = resolve_endian(field, model)
        if el.type == "model":
            self.line(self._reader.position, self._reader.position, path, f"nested {el.model.name}", None)
            self.plan(el.model, path, depth)
            return
        if el.type == "union":
            self.line(self._reader.position, self._reader.position, path, f"nested {el.union.name}", None)
            self.plan(el.union, path, depth)
            return
        if el.type == "string":
            start = self._reader.position
            count = self._reader.read_length_prefix(resolve_prefix(field, model), endian)
            text = decode_text(self._reader.read_bytes_exact(count), el.text_encoding or "utf8", endian)
            self.line(start, self._reader.position, path, "string element", _preview_value(text, None))
            return
        start = self._reader.position
        value = read_primitive(self._reader, el, endian)
        fmt = f", {FORMAT_NAME[field.format]}" if field.format and field.format != "default" else ""
        description = f"{_describe_element(field, model)} ({_endian_name(endian)}{fmt})"
        hint = underlying_of(el) if (_is_scalar_type(el.type) or el.type == "enum") else None
        self.line(start, self._reader.position, path, description, _preview_value(value, hint))


def _bad_count(raw):
    # Mirrors TS Number(undefined) -> NaN -> checkLength throws ScribeFormatError.
    raise ScribeFormatError(f"Length {raw} exceeds the maximum of 1000000 (MaxArrayLength).")


def _converter_ctx(endian, options):
    from .types import ConverterContext
    return ConverterContext(endian=endian, options=options)


def _bit_storage(group):
    highest = 0
    for f in group:
        highest = max(highest, (f.bit_offset or 0) + (f.bit_width or 0))
    return 8 if highest <= 8 else 16 if highest <= 16 else 32 if highest <= 32 else 64


def _decode_bits(unit, field):
    width = field.bit_width or 0
    offset = field.bit_offset or 0
    raw = (unit >> offset) & ((1 << width) - 1)
    scalar = underlying_of(field)
    if field.type == "bool":
        return raw != 0
    if is_signed_scalar(scalar) and width >= 1 and raw >= (1 << (width - 1)):
        raw -= 1 << width
    return raw


def _enum_short_name(field):
    if field.enum_type is not None and field.enum_type.name:
        return _short_name(field.enum_type.name)
    underlying = field.enum_type.underlying if field.enum_type is not None else "int32"
    return CLR_SHORT[underlying]


def _describe_primitive(field, model):
    if field.type == "enum":
        underlying = field.enum_type.underlying if field.enum_type is not None else "int32"
        codec = f"enum {_enum_short_name(field)} as {CLR_SHORT[underlying]}"
    else:
        codec = CLR_SHORT[underlying_of(field)]
    fmt = f", {FORMAT_NAME[field.format]}" if field.format and field.format != "default" else ""
    return f"{codec} ({_endian_name(resolve_endian(field, model))}{fmt})"


def _describe_element(field, model):
    el = field.element
    if isinstance(el, dict):
        from .types import type_options_from_dict
        el = type_options_from_dict(el)
    if el.type == "model":
        return el.model.name
    if el.type == "union":
        return el.union.name
    if el.type == "string":
        return "string"
    if el.type == "enum":
        return f"enum {_enum_short_name(el)} as {CLR_SHORT[el.enum_type.underlying if el.enum_type is not None else 'int32']}"
    return CLR_SHORT[underlying_of(el)]


def _inspect_walk(model, data, options=None):
    """Runs the inspect walk and returns the completed walk (text + entries)."""
    model = _resolve_plan(model)
    data = bytes(data)
    opts = resolve_options(options)
    reader = WireReader(data, opts.max_array_length)
    walk = _InspectWalk(reader, data, opts)
    label = model.name
    incomplete = False
    try:
        walk.plan(model, label, 0)
    except _FatalInspectError:
        raise
    except ScribeTruncatedInputError as err:
        walk.marker(label, "truncated: " + str(err))
        incomplete = True
    except ScribeFormatError as err:
        if "exceeds the maximum" in str(err):
            raise
        walk.marker(label, "malformed: " + str(err))
        incomplete = True
    if not incomplete and not walk.capped and reader.remaining > 0:
        walk.line(reader.position, len(data), f"{label}.<end>", f"trailing {reader.remaining} byte(s) ignored", None)
    return walk


def inspect(model, data, options=None):
    """Decodes ``data`` as ``model`` and describes every member's byte span, encoding
    and decoded value (annotated hex-dump, LF endings, no trailing newline).
    Absent Optional/When members appear as ``<absent: ...>`` markers; truncated or
    malformed input ends the dump with a ``<truncated: ...>`` / ``<malformed: ...>``
    marker instead of throwing. Unknown union tags and depth-cap violations throw."""
    walk = _inspect_walk(model, data, options)
    return walk.output.rstrip("\r\n")


def inspect_entries(model, data, options=None):
    """Decodes ``data`` as ``model`` and returns the structured equivalent of
    ``inspect``: one ``ScribeInspectEntry`` per member, in stream order, with
    ``offset``/``end_offset`` byte spans (-1 for markers), ``path``,
    ``description``, ``preview`` and ``is_marker``. Text rendering and error
    behavior are identical to ``inspect``."""
    walk = _inspect_walk(model, data, options)
    return list(walk.entries)
