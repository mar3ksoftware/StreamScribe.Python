# StreamScribe for Python

[![CI](https://github.com/mar3ksoftware/StreamScribe.Python/actions/workflows/test.yml/badge.svg)](https://github.com/mar3ksoftware/StreamScribe.Python/actions/workflows/test.yml)
[![PyPI](https://img.shields.io/pypi/v/streamscribe)](https://pypi.org/project/streamscribe/)
[![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)](LICENSE.txt)

**Schema-driven binary serialization for Python — byte-compatible with the .NET implementation.**

Define a model once, then serialize plain dicts (or dataclasses) to compact `bytes` and back.
The wire format is shared with [StreamScribe](https://github.com/mar3ksoftware/StreamScribe) (.NET):
a Python service and a .NET service speaking the same model exchange identical bytes in both
directions. The format contract is [WIRE-SPEC](https://github.com/mar3ksoftware/StreamScribe/blob/master/docs/WIRE-SPEC.md),
locked by frozen golden vectors (`fixtures/golden/`) that this package decodes and re-encodes
byte-identically. Zero runtime dependencies (Brotli compression is an optional extra);
runs on Python ≥ 3.9.

```sh
pip install streamscribe             # core package (no runtime dependencies)
pip install "streamscribe[brotli]"   # add Brotli compression support
```

To install from a source checkout instead (e.g. for development), clone
[StreamScribe.Python](https://github.com/mar3ksoftware/StreamScribe.Python) and see
[Build and test](#build-and-test). Everything below imports from `streamscribe`.

## Contents

- [Quick start](#quick-start)
- [Defining models with your classes](#defining-models-with-your-classes)
  - [Decorating the class](#decorating-the-class)
  - [Declaring fields](#declaring-fields)
  - [Type mapping](#type-mapping)
  - [Unions](#unions)
  - [Construction, defaults and absent members](#construction-defaults-and-absent-members)
  - [Pydantic models (optional extra)](#pydantic-models-optional-extra)
  - [Evolving a protocol safely](#evolving-a-protocol-safely)
  - [Entry points](#entry-points)
- [Advanced: `define_model` rows](#advanced-define_model-rows)
- [Member encoding details](#member-encoding-details)
  - [Supported member types](#supported-member-types)
  - [Member options](#member-options)
  - [Integer formats](#integer-formats)
  - [Length framing, fixed size and padding](#length-framing-fixed-size-and-padding)
  - [Bit fields](#bit-fields)
  - [Counts from another field](#counts-from-another-field)
  - [Conditional members with `when`](#conditional-members-with-when)
  - [Protocol versioning with `optional`](#protocol-versioning-with-optional)
  - [Polymorphism with unions](#polymorphism-with-unions)
  - [Protocol handshake with layouts](#protocol-handshake-with-layouts)
  - [String encodings](#string-encodings)
  - [Custom converters](#custom-converters)
  - [Serializing into existing streams](#serializing-into-existing-streams)
  - [Framing a message stream](#framing-a-message-stream)
  - [Tagged envelopes (opt-in)](#tagged-envelopes-opt-in)
  - [Safety limits](#safety-limits)
  - [Diagnostics: baselines and inspection](#diagnostics-baselines-and-inspection)
  - [Exporting schemas](#exporting-schemas)
  - [Error handling](#error-handling)
- [Direct stream operations (no models)](#direct-stream-operations-no-models)
  - [Two-object style: `WireWriter` / `WireReader`](#two-object-style-wirewriter--wirereader)
  - [One-object style: `MutableStream` / `ImmutableStream` / `StreamBuilder`](#one-object-style-mutablestream--immutablestream--streambuilder)
  - [Endianness](#endianness)
  - [Cursor movement, bounds and try-reads](#cursor-movement-bounds-and-try-reads)
  - [Length-prefixed strings](#length-prefixed-strings)
  - [Checksums](#checksums)
  - [Bit packing and bitwise helpers](#bit-packing-and-bitwise-helpers)
  - [Chunking buffers](#chunking-buffers)
  - [The interactive pointer](#the-interactive-pointer)
  - [Name mapping from .NET](#name-mapping-from-net)
- [Parity with the .NET implementation](#parity-with-the-net-implementation)
- [API summary](#api-summary)
- [3.3.0 additions](#330-additions)
- [Build and test](#build-and-test)
- [Project layout](#project-layout)
- [Part of the StreamScribe family](#part-of-the-streamscribe-family)
- [License](#license)

## Quick start

The Python-idiomatic model is a dataclass: decorate it with `@scribe_model`, mark fields
with `scribe_field(...)` when they need wire options, and serialize instances directly:

```python
from dataclasses import dataclass, field

from streamscribe import scribe_field, scribe_model


@dataclass
@scribe_model
class Player:
    health: int = scribe_field(order=0, type="int16", endian="big")
    name: str = scribe_field(order=1)
    scores: list[int] = scribe_field(order=2)
    active: bool = scribe_field(order=3, default=True)
    nickname: str | None = scribe_field(order=4, default=None)


player = Player(health=87, name="Nova", scores=[1, 2, 3])
data = player.to_bytes()                 # or serialize_dataclass(player)
back = Player.from_bytes(data)           # or deserialize_dataclass(Player, data)
assert back == player
```

In .NET the same model is a `[ScribeSerializable]` class — the bytes are interchangeable.
See the cross-language sample in the main repo (`samples/CrossLanguage/`).

## Defining models with your classes

### Decorating the class

`@scribe_model` builds the wire model from a dataclass's fields and attaches
`__scribe_model__`, `to_bytes()` and `from_bytes()` to the class. It composes with
`@dataclass` in either order (above or below it) — the options that matter
(`slots=True`, `frozen=True`, `kw_only=True`) work unchanged, because the outer
`@dataclass` still generates `__init__`/`__setattr__` itself:

```python
@dataclass(slots=True, frozen=True)
@scribe_model(name="Player", default_endian="big")
class Player:
    ...
```

Decorator arguments: `name` (wire type name; defaults to the qualified class name),
`default_endian`, `default_length_prefix` — the model-wide defaults every field inherits
unless it overrides them.

### Declaring fields

Each dataclass field becomes a wire member. Wire order is declaration order unless a
field's metadata sets `order`; orders must be unique (outside bit-field groups) and
`>= 0`. Field options ride in `scribe_field(...)` keywords or, equivalently, in
`dataclasses.field(metadata={...})` — same names as `define_model` (`endian`, `format`,
`length_prefix`, `when`, `count_from`, `optional`, `pad_after`, `converter`, …; full table
in [Member options](#member-options)):

```python
@dataclass
@scribe_model
class Packet:
    kind: int = scribe_field(order=0, type="uint32", bit_width=2)
    flags: int = scribe_field(order=0, bit_offset=2, bit_width=3)
    count: int = scribe_field(order=1)
    items: list[int] = scribe_field(order=2, count_from="count")
    tail: int = scribe_field(order=3, pad_after=2)
    note: str | None = scribe_field(order=4, default=None)
```

Rules that matter in practice:

- **Undecorated fields are still members.** Unlike .NET, every dataclass field participates
  unless it is a `ClassVar`/`InitVar` (never wire members) — exclude a field by not making
  it a dataclass field, or by giving it a `ClassVar` annotation.
- **Defaults are read defaults.** A field's `default`/`default_factory` is used when the
  member is absent on the wire (`when`-gated off, or trailing-optional truncation). Fields
  without defaults read absent members as `None`.
- **`Optional[X]` / `X | None` means trailing optional.** The annotation maps to wire type
  `X` with `optional=True` (both `typing.Optional[X]` and PEP 604 `X | None` spellings).
- **`int` is `int32` by default.** Wider/narrower integers need metadata
  (`type="int16"`, `type="uint64"`, …) — Python has one integer type, the wire has several.

### Type mapping

Annotations map to wire types automatically:

| Annotation | Wire type | Notes |
|---|---|---|
| `bool` | `bool` | |
| `int` | `int32` | Override with metadata `type="int16"`/`"uint64"`/… |
| `float` | `float64` | Override with `type="float16"`/`"float32"` |
| `str` | `string` | |
| `bytes`, `bytearray` | `bytes` | |
| `Decimal` | `decimal` | Scale preserved |
| `uuid.UUID` | `guid` | .NET mixed-endian layout |
| `datetime` | `datetime` | Aware UTC datetimes; naive treated as UTC on write |
| `list[X]`, `tuple[X, ...]` | `array` of `X` | Element options via metadata `element`/`element_metadata` |
| nested `@scribe_model` dataclass | `model` | Recurses; plain dataclasses are also auto-detected |
| `IntEnum` | `enum` | Values from the enum members; `underlying` metadata overrides the scalar |
| `Optional[X]`, `X \| None` | `X` + `optional=True` | Trailing-optional semantics |

Anything unmapped fails fast with a clear `ScribeFormatError` telling you to set the field's
metadata `type` explicitly — see [Supported member types](#supported-member-types) for the
full wire-type matrix (including `datetimeoffset`, `timespan`, `char`, and custom
converters).

```python
import enum
from dataclasses import dataclass
from streamscribe import scribe_field, scribe_model


class Mode(enum.IntEnum):
    OFF = 0
    FAST = 5


@dataclass
@scribe_model
class ModePacket:
    mode: Mode = scribe_field(order=0)
    extra: str = scribe_field(order=1, when="mode == FAST", default="")

```

### Unions

Polymorphic payloads use `define_union`, which accepts `@scribe_model` case classes
directly, and a field whose metadata carries the resulting `UnionDef`:

```python
from dataclasses import dataclass
from streamscribe import define_union, scribe_field, scribe_model


@dataclass
@scribe_model
class Circle:
    radius: float = scribe_field(order=0)


@dataclass
@scribe_model
class Square:
    side: float = scribe_field(order=0)


Shape = define_union("Shape", {1: Circle, 2: Square})


@dataclass
@scribe_model
class Drawing:
    title: str = scribe_field(order=0)
    shape: dict = scribe_field(order=1, type="union", union=Shape)
```

Union values on the wire are `{"tag": int, "value": {...}}`; through the dataclass adapter
the nested `value` converts to the case class named by the tag. The standalone
`serialize_union`/`deserialize_union` functions cover union payloads without an enclosing
model. Full rules are in [Polymorphism with unions](#polymorphism-with-unions).

### Construction, defaults and absent members

Deserialization builds instances **without calling `__init__`** (via `cls.__new__` +
`object.__setattr__`), then converts nested dicts to nested dataclass instances
recursively. Consequences worth knowing:

- `__post_init__` does **not** run on read. Keep wire-facing invariants in the bytes, not in
  `__post_init__`, or re-establish them after `from_bytes`.
- `slots=True`, `frozen=True` and `kw_only=True` dataclasses deserialize unchanged (the
  bypass is what makes frozen/slots possible).
- Absent members (`when`-gated off, or truncated trailing optionals) take the field's
  `default`/`default_factory` when one exists, otherwise `None`. Absence is
  indistinguishable from an explicit `None`/default — design accordingly.
- `dict_to_instance(cls, row_dict)` exposes the same construction from an already-decoded
  dict (e.g. when bridging `define_model` rows into classes).

### Pydantic models (optional extra)

With the `pydantic` extra installed (`pip install streamscribe[pydantic]`), pydantic v2
`BaseModel` classes get the same treatment via `@scribe_pydantic_model`. Field options ride
in each field's `json_schema_extra["streamscribe"]` dict; nested models convert recursively
and instances are built with `model_construct` (the wire bytes are the validation):

```python
from pydantic import BaseModel, Field

from streamscribe import scribe_pydantic_model


@scribe_pydantic_model
class Player(BaseModel):
    name: str = Field(json_schema_extra={"streamscribe": {"order": 0}})
    health: int = Field(json_schema_extra={"streamscribe": {"order": 1, "type": "int16", "endian": "big"}})


back = Player.from_bytes(Player(name="Nova", health=87).to_bytes())
```

Dataclasses remain the zero-dependency default; reach for pydantic when validation at your
API boundary is the reason the class exists.

### Evolving a protocol safely

- **Append, never renumber.** `order` values are the wire contract. Declaration order in
  the class is irrelevant once `order` is set explicitly; changing a `type` or framing is a
  breaking change.
- **New fields go last**, declared `order` highest, as `X | None` (trailing optional) or
  behind a `when` gate, so old payloads still read.
- **Lock the format in tests** with a baseline — see
  [Diagnostics: baselines and inspection](#diagnostics-baselines-and-inspection).

### Entry points

| Call | Returns | Notes |
|---|---|---|
| `player.to_bytes(options=None)` | `bytes` | Attached by `@scribe_model` |
| `Player.from_bytes(data, options=None)` | `Player` | Attached classmethod; builds without `__init__` |
| `serialize_dataclass(player)` / `deserialize_dataclass(Player, data)` | `bytes` / instance | Same operations as free functions |
| `serialize(Player, player)` / `deserialize(Player, data)` | `bytes` / instance | The generic row API also accepts decorated classes directly |
| `player.__scribe_model__` | `ModelDef` | The derived wire model, for schema/layout tooling |
| `dict_to_instance(Player, row)` | instance | Construct from an already-decoded dict |

## Advanced: `define_model` rows

The schema-as-data API remains the fully explicit surface — and the one the golden-vector
suite exercises. It is the right tool for dynamic or generated schemas (IDL-parsed specs,
persisted schema documents, bridges) and for working with raw dicts:

```python
from streamscribe import define_model, serialize, deserialize

Player = define_model("Player", [
    {"name": "Health", "order": 0, "type": "int32"},
    {"name": "Name", "order": 1, "type": "string"},
    {"name": "Scores", "order": 2, "type": "array", "element": {"type": "int32"}},
])

data = serialize(Player, {"Health": 87, "Name": "Nova", "Scores": [1, 2, 3]})
back = deserialize(Player, data)  # dict, members in wire order
```

Dict specs accept the TypeScript port's camelCase spellings (`lengthPrefix`, `countFrom`,
`bitWidth`, `converterName`, …) as well as snake_case. `define_model` validates the spec
(duplicate orders outside bit groups, `when`/`count_from` sources, converter shapes) and
raises `ScribeFormatError` instead of producing a broken plan. On write, model values may
be dicts or attribute objects (including dataclass instances); on read they are always
dicts — except through the dataclass/pydantic adapters, which construct instances. For
hand-written domain models, the dataclass API above is the better default.

## Member encoding details

### Supported member types

| `type` | Python value | Notes |
|---|---|---|
| `bool`, `byte`, `sbyte`, `int16`, `uint16`, `int32`, `uint32` | `int` (`bool` is `bool`) | fixed width, member `endian` |
| `char` | 1-char `str` (read) | one UTF-16 code unit, member `endian` |
| `int64`, `uint64`, `timespan` | `int` (timespan = ticks) | |
| `float16`, `float32`, `float64` | `float` | `float32` reads return the exact binary32 value as a Python float |
| `guid` | `uuid.UUID` | .NET mixed-endian byte layout (`UUID.bytes_le`); strings accepted on write |
| `datetime` | aware `datetime` (UTC) | Unix milliseconds, int64; naive datetimes are treated as UTC on write, ms numbers accepted |
| `datetimeoffset` | `ScribeDateTimeOffset(ticks, offset_minutes)` | UTC ticks + offset, int64 + int16; dicts/tuples/aware datetimes accepted on write |
| `decimal` | `decimal.Decimal` | exact; scale preserved (strings/ints accepted on write) |
| `string` | `str` | byte-length prefixed (or fixed/countFrom) |
| `bytes` | `bytes` | byte-length prefixed (or fixed/countFrom) |
| `enum` | `int` (or the `IntEnum` member via the dataclass adapter) | needs `enum_type: {"underlying": …, "name"?, "values"?}` |
| `model` | nested `dict` (or nested dataclass instance) | needs `model` |
| `union` | `{"tag": int, "value": {...}}` | needs `union` (see below) |
| `array` | `list` | needs `element` (any of the above, recursively) |
| `custom` | converter-defined | needs `converter` or `converter_name` |

On write, model values may be dicts or attribute objects (including dataclass
instances); on read they are always dicts (except through the dataclass adapter,
which constructs instances).

### Member options

All options live on the field spec (the `[ScribeField]` analogue):

| Option | Applies to | Default | Meaning |
|---|---|---|---|
| `name`, `order` | all | required | Wire position; ascending order defines the layout |
| `endian` | multi-byte members | model `default_endian` (`"little"`) | `"little"` / `"big"`; also selects U16/U32 prefix order and UTF-16 byte order |
| `format` | integrals + enums | `"default"` | 24/48-bit packing or varints (see below) |
| `length_prefix` | `string`, `bytes`, collections | model `default_length_prefix` (`"varUInt32"`) | How the length/count is framed (see below) |
| `fixed_length` | `string`, `bytes`, collections | absent (prefixed mode) | Exact byte count (`string`/`bytes`) or element count (collections); no prefix written |
| `bit_offset` / `bit_width` | bit-capable types | absent (whole member) | Packs the member into a shared bit unit (see below) |
| `count_from` | `string`, `bytes`, collections | absent | Takes the count from an earlier integral member instead of a prefix |
| `when` | whole members | absent | Present only when the condition over the named earlier bool/enum/integral member holds |
| `optional` | whole members | `False` | Trailing members may be absent; see versioning |
| `pad_after` | whole members | `0` | Zero bytes written after the member, skipped on read |
| `text_encoding` | `string` (+ string elements) | `"utf8"` | `"utf8"`, `"ascii"`, `"latin1"`, `"utf16"` |
| `converter` / `converter_name` | any member | absent | Custom converter instance, or a name registered via `register_converter` |
| `collection` | arrays | `"array"` | `"list"` fingerprint-matches a .NET `List<T>` twin (wire bytes identical) |

Dict specs accept the TypeScript port's camelCase spellings (`lengthPrefix`,
`countFrom`, `bitWidth`, `converterName`, …) as well as snake_case.

### Integer formats

`format` on integral (and enum) members — the `ScribeFormat` analogue. Formats are only
valid on integral types; anything else is a model error:

| `format` | Encoding |
|---|---|
| `"default"` | the type's fixed width |
| `"uint24"` / `"int24"` | 3 bytes, member endian |
| `"uint48"` / `"int48"` | 6 bytes, member endian |
| `"varUInt32"` | unsigned LEB128 |
| `"varInt32"` | zigzag + LEB128 |
| `"sevenBit"` | 7-bit encoded int, `BinaryWriter`-compatible |

```python
{"name": "Port", "order": 0, "type": "uint32", "format": "uint24", "endian": "big"}
{"name": "Delta", "order": 1, "type": "int32", "format": "varInt32"}
```

### Length framing, fixed size and padding

For `string`, `bytes` and collections, exactly one framing mode applies:

- **Length prefix** (default): `length_prefix: "varUInt32" | "u8" | "u16" | "u32" | "none"`.
  Lengths are byte counts for strings/blobs and element counts for collections.
  `"none"` only makes sense with `count_from`/`fixed_length`.
- **Fixed size**: `fixed_length: n` — no prefix; strings/blobs are zero-padded (or, for
  fixed text, cut at the first NUL on read) to exactly `n` bytes; collections must have
  exactly `n` elements.
- **`count_from`**: the count comes from an earlier integral member (see below).

### Bit fields

Members sharing one `order` with `bit_width` set pack into a single 8/16/32/64-bit unit
at their `bit_offset`s (least-significant-bit first), written in the group's endianness.
Signed members sign-extend on read; values are range-checked on write.

### Counts from another field

`count_from="Length"` takes the byte/element count of a `string`/`bytes`/collection
member from an earlier integral member instead of a length prefix — the
`[ScribeField(CountFrom = …)]` analogue. Writes are validated against the count.

### Conditional members with `when`

`when="Armed"` (a bool member, true) or `when="Mode == On"` / `when="Count != 0"`
(enum member names and integer literals, decimal or `0x` hex) makes a member present
only when the condition over an earlier member holds. Absent members read back as the
type default.

### Protocol versioning with `optional`

Trailing `optional=True` members may be absent at end of input (older peers); they read
back as their type default. This is also the only kind of member that may be *added*
without breaking a checked-in wire baseline (see Diagnostics).

### Polymorphism with unions

A union root is a `UnionDef` (`name` + `cases` mapping VarUInt32 tags to case models);
values are `{"tag": int, "value": {...}}` (or a `UnionValue`). Serialize/deserialize
through the union root (`serialize_union`/`deserialize_union`, or a `type="union"`
member), never a case type alone:

```python
from streamscribe import UnionDef, define_model, serialize_union, deserialize_union

Circle = define_model("Circle", [{"name": "Radius", "order": 0, "type": "float64"}])
Label = define_model("Label", [{"name": "Text", "order": 0, "type": "string"}])
Shape = UnionDef(name="Shape", cases={1: Circle, 2: Label})

data = serialize_union(Shape, {"tag": 2, "value": {"Text": "hi"}})
back = deserialize_union(Shape, data)   # {"tag": 2, "value": {"Text": "hi"}}
```

(Use `define_union("Shape", {1: Circle, 2: Label})` from the dataclass adapter for the
same thing with class/dict cases.)

### Protocol handshake with layouts

`layout_hash(model)` is a stable 64-bit fingerprint (16 lowercase hex chars) of
everything that affects wire bytes. For .NET-interoperable fingerprints, name models,
enums and unions with their .NET full type names and use the CLR scalar names implied
by `type`. `ensure_compatible(model, remote_fingerprint)` raises `ScribeHandshakeError`
on mismatch — the peer speaks another protocol version. `dump_layout(model)` renders
the resolved layout for humans/logs.

### String encodings

`text_encoding`: `"utf8"` (default; invalid sequences decode with replacement, like
.NET), `"ascii"` and `"latin1"` (unmappable characters become `?` on encode, bytes
above the range decode as `?` for ascii), and `"utf16"` in the member's endianness.

### Custom converters

A converter owns its member's bytes completely. Implement `write(writer, value, ctx)`
and `read(reader, ctx)` (subclass `ScribeConverter` or duck-type; `ctx` carries `endian` and
the resolved `options`):

```python
class AddOneConverter:
    name = "MyApp.AddOneConverter"
    def write(self, writer, value, ctx):
        writer.write_uint32(value + 1, "little")
    def read(self, reader, ctx):
        return reader.read_uint32("little") - 1
```

Built-ins: `crc32_converter` (IEEE CRC32 of all preceding bytes — checksumming
converters read `writer.bytes_so_far()` / `reader.bytes_so_far()`, which also works on
`MutableStream`), `lz4_converter` / `make_lz4_converter(max_array_length)` (pure-Python
LZ4 block codec), and `brotli_converter` / `make_brotli_converter(max_array_length, codec=None)`
(uses the optional `brotli` package when installed: `pip install streamscribe[brotli]`;
pass any object with `compress(bytes) -> bytes` / `decompress(bytes, max_length) -> bytes`
otherwise).

Named converters mirror .NET's `ScribeConverters.Register`: `register_converter(name, converter, value_type=None)`
registers process-wide (duplicates throw, no unregister); reference one from a field
with `converter_name`.

### Serializing into existing streams

`write_object(writer_or_stream, model, value)` / `read_object(reader_or_stream, model)`
work on a plain `WireWriter`/`WireReader` or a `MutableStream` at its cursor — the
analogue of .NET's `ScribeStreamExtensions`. `serialized_size(model, value)` returns the
exact wire size (it serializes into a scratch buffer and measures; it allocates once).

### Framing a message stream

Length-prefixed frames (UInt32LE length + payload — WIRE-SPEC section 14):
`write_message_frame(writer, payload)` / `read_message_frames(data)` for buffers, and
the async chunk forms `write_message_frame_async(sink, payload)`,
`write_message_async(sink, model, value)`, `read_message_frame_async(source)`,
`read_message_async(source, model)`, `read_message_frames_async(source)` and
`read_messages_async(source, model)`. Sources are any sync or async iterable of byte
chunks; sinks are plain callables or coroutine functions. Truncated headers/payloads
raise `ScribeTruncatedInputError`; lengths are capped at `max_array_length`.

The length prefix is configurable for byte-oriented transports whose frames carry 1- or
2-byte lengths: pass `ScribeFramingOptions(length_prefix='u8' | 'u16' | 'u32', endian='little' | 'big')`
(or an equivalent dict) as `framing=` to the framing functions above. The default remains
UInt32LE — byte-identical frames — and writers raise `ScribeFormatError` when a payload
exceeds the selected prefix's maximum (255 / 65,535 bytes).

### Tagged envelopes (opt-in)

`write_tagged([(tag, payload), …])` writes strictly-increasing UInt32LE
tag + UInt32LE length + payload entries (sorted for you; tag 0 invalid);
`read_tagged(data)` returns a `{tag: payload}` dict. `TaggedOptions(known_tags=…,
reserved_tags=…, max_message_length=…)` (or the equivalent keyword arguments) selects
returned tags, retires tags (writers refuse them, readers skip them), and caps the
message size. Unknown tags are validated and skipped — independently versioned fields
thus degrade gracefully across versions.

### Safety limits

`ScribeOptions(max_array_length=…, max_depth=…)` (or an equivalent dict) caps prefixed
reads (default 1,000,000) and nested-model depth (default 64) everywhere — serialize,
deserialize, framing and inspect. `WireReader(data, max_array_length)` sets the cap
directly. Violations raise `ScribeFormatError`.

### Diagnostics: baselines and inspection

`dump_baseline([roots])` renders the wire baseline text (one sorted line per member,
one per union case, transitively followed; LF endings, no trailing newline — identical
format to .NET). `verify_baseline(text, roots)` enforces the evolution policy: removing
a type/member, renumbering, changing a union case set, or adding a required member
throws; adding an *optional* member or a new type is allowed. `baselines_match(a, b)`
compares two saved baselines ignoring line order and comments.

`inspect(model, data)` is the annotated hex-dump: every member's byte span,
encoding/framing description and decoded value, with `<absent: …>` markers for
skipped optional/when members and `<truncated: …>`/`<malformed: …>` endings instead of
exceptions for damaged input (unknown union tags and depth-cap violations still throw).
`inspect_entries(model, data)` returns the same walk as data (`ScribeInspectEntry`:
`offset`/`end_offset`/`path`/`description`/`preview`/`is_marker`, markers at `-1`)
for custom renderers such as hex viewers. `scan_frames(data, framing=None)` and
`scan_tagged_fields(data)` are the diagnostic scanners behind capture tooling:
they report offsets, header sizes, and declared lengths (`ScribeFrameInfo` /
`ScribeTaggedFieldInfo`), flag a truncated (or, for tagged, out-of-order) final entry,
and never raise on malformed input.

### Exporting schemas

`to_json_schema(model)` emits the compact JSON Schema (draft 2020-12) of the model's
JSON projection — same contract and key order as .NET's `ScribeSchema` (nested models
in `$defs`, union roots as `oneOf` `$ref`s, optional/when members not required).
`to_typescript(model)` emits TypeScript interfaces with the same shape (parity with
the TS/.NET exporter).

### Error handling

- `ScribeTruncatedInputError` — input ended before the value was complete.
- `ScribeFormatError` (alias `ScribeSerializationError`) — malformed wire data, invalid
  models/values, CRC mismatches, cap violations, baseline drift.
- `PointerOverflowError` — cursor moves outside the stream bounds.
- `ContextNullError` — a stream build needed a context that wasn't provided.
- `ScribeHandshakeError` — fingerprint mismatch in `ensure_compatible` (carries
  `local_fingerprint` / `remote_fingerprint`).

## Direct stream operations (no models)

Everything a model does is built on a low-level stream layer, and that layer is public:
you can read and write raw protocol bytes directly, with no model definition at all —
the equivalent of .NET's `IWriteContext` / `IReadContext` / `IMutableStream` /
`IImmutableStream` / `StreamBuilder` surface. There are two styles.

### Two-object style: `WireWriter` / `WireReader`

`WireWriter` accumulates bytes; `WireReader` reads them back sequentially with bounds
checking. This is the style converters use, and the fastest way to hand-roll a protocol:

```python
from streamscribe import WireWriter, WireReader

writer = WireWriter()
writer.write_int32(0x01020304)            # little-endian by default
writer.write_uint16(0x0506, "big")
writer.write_string_u8("hi")
writer.write_var_uint32(300)

reader = WireReader(writer.to_bytes())
assert reader.read_int32() == 0x01020304
assert reader.read_uint16("big") == 0x0506
assert reader.read_string_u8() == "hi"
assert reader.read_var_uint32() == 300
assert reader.at_end
```

### One-object style: `MutableStream` / `ImmutableStream` / `StreamBuilder`

One cursor serves both directions. Writes inside existing content overwrite at the
cursor (exactly like the .NET `MutableStream`); writes at the end extend it. Write
methods return `self`, so calls chain:

```python
from streamscribe import create_mutable_stream, create_immutable_stream

stream = create_mutable_stream()
stream.write_uint32_little_endian(0x11223344).write_string_u8("Ok")
assert stream.length == 7 and stream.position == 7

stream.move_to(0)
assert stream.read_uint32_little_endian() == 0x11223344
stream.move_to(0).write_uint16_little_endian(0x5566)   # overwrites in place
assert stream.length == 7

stream.fill_with(0xEE)                                  # .NET FillWith
assert stream.to_bytes() == b"\xee" * 7

view = create_immutable_stream(stream.to_bytes())       # read-only
assert view.read_uint8() == 0xEE
```

`StreamBuilder` mirrors the .NET factory, including the consume-once context semantics:

```python
from streamscribe import StreamBuilder

builder = StreamBuilder.get_instance().with_context(bytes([1, 2, 3]))
mutable = builder.build_mutable_stream()                # consumes the context
assert mutable.length == 3
assert builder.build_mutable_stream().length == 0       # context was consumed
builder.build_immutable_stream()                        # raises ContextNullError
```

### Endianness

Multi-byte writes take an explicit `endian` argument (`"little"` default, or `"big"`),
plus suffixed pairs (`write_int32_big_endian(...)`) and `*_native` variants that use the
host byte order (`HOST_ENDIAN`). The same applies to reads. Endianness also selects the
byte order of u16/u32 length prefixes and UTF-16 text.

### Cursor movement, bounds and try-reads

Both stream styles expose the .NET cursor surface: `move_to` / `move_by` (raise
`PointerOverflowError` outside `0..length`), `skip` / `skip_bytes` (raise
`ScribeTruncatedInputError` past the end), `align_read(alignment)` (advance to the next
boundary, returns skipped count), `byte_at(i)`, `read_into(buffer)` (short reads end
the copy instead of throwing), `read_exactly(buffer)`, and atomic try-reads that return
`None` instead of throwing (`try_read_uint8`, `try_read_bytes` — the cursor does not
move on failure).

### Length-prefixed strings

The .NET `WriteStringU8/U16/U32` + `ReadStringU8/U16/U32` extension pairs are methods:
`write_string_u8` (payload must fit 255 bytes), `write_string_u16`, `write_string_u32`
and their reader counterparts. All are UTF-8.

### Checksums

`crc32(data)` / `crc32c(data)` are standalone functions; `writer.crc32()` /
`reader.crc32()` (and `crc32_c`) compute over everything written / in the stream —
the .NET `Crc32()` / `Crc32C()` stream extensions.

### Bit packing and bitwise helpers

`pack_uint32((value, width), …)` / `pack_uint64`, `unpack_uint32(raw, *widths)` /
`unpack_uint64`, `get_bits`/`set_bits` (+ `64` twins), `get_signed_bits`/`set_signed_bits`
(+ `64`), `mask_uint32`/`mask_uint64` — least-significant-bit first, fully validated.

Width-agnostic bitwise helpers mirror the .NET `*BitwiseExtensions` classes:
`clear_bit`, `set_bit`, `is_bit_set`, `extract_value`, `insert_value`, `has_flag`,
`set_flag`, `clear_flag`, `has_no_flag`. (.NET's `ClearFlag` mutates via `ref`;
Python ints are immutable, so assign the result: `value = clear_flag(value, flag)`.)

### Chunking buffers

`generate_chunks(chunk_size, data)` yields `MemoryChunk(data, position)` slices;
`generate_chunks_async(chunk_size, sync_or_async_iterable_of_ints)` is the streaming
async-generator form (task cancellation replaces an abort signal);
`generate_chunks_async_list` collects a buffer into a list.

### The interactive pointer

`InteractivePointer(start, stop)` is a bounded cursor: `advance`/`regress`/`set_offset`/
`set_position` throw `PointerOverflowError` outside `[start, stop]` and leave the cursor
untouched; boundaries can be changed with `set_boundaries`/`set_start_boundary`/
`set_stop_boundary` (the current position must stay inside). The .NET interface name is
kept as the alias `IInteractivePointer`.

### Name mapping from .NET

Names differ where Python idiom differs; the mapping is:

| .NET | Python |
|---|---|
| `IWriteContext` (write half) | `WireWriter`, and the write methods of `MutableStream` |
| `IReadContext` (read half) | `WireReader`, and the read methods of `MutableStream` |
| `IMutableStream` | `MutableStream` (also exported as `IMutableStream`) |
| `IImmutableStream` | `ImmutableStream` (extends `WireReader`) |
| `IStreamContext` (`Length/Position/Remaining`, indexer, enumeration, `Equals`, `Clone`) | `length/position/remaining` properties, `byte_at(i)`, iteration, `equals()`, `clone()` on the streams |
| `StreamBuilder.CreateMutable()/CreateImmutable()`, `GetInstance().WithContext(…).Build…Stream()` | `StreamBuilder.create_mutable()/create_immutable()/get_instance()`, `with_context().build_mutable_stream()/build_immutable_stream()`; free functions `create_mutable_stream()` etc. |
| `Endian.Little/Big` | `"little"` \| `"big"` strings |
| `WriteInt32(v, Endian.Big)` / `WriteInt32BigEndian(v)` | `write_int32(v, "big")` / `write_int32_big_endian(v)` |
| `ScribeExtensions` (context methods on contexts) | methods on `WireWriter`/`WireReader`/`MutableStream` (`write_string_u8`, `read_into`, `align_read`, `crc32()`, …) |
| `ScribeStreamExtensions.WriteObject/ReadObject` | `write_object(writer_or_stream, model, value)` / `read_object(reader_or_stream, model)` |
| `BitPack` | `pack_uint32`/`unpack_uint32`/… + `get_bits`/`set_bits`/`get_signed_bits`/`set_signed_bits`/`mask_uint32` (+ `64` twins) |
| `*BitwiseExtensions` (`ClearBit`, `HasFlag`, …) | `clear_bit`, `set_bit`, `is_bit_set`, `extract_value`, `insert_value`, `has_flag`, `set_flag`, `clear_flag` |
| `MemoryChunk` / `MemoryPartitioner` | `MemoryChunk` (`data`, `position`) / `generate_chunks`, `generate_chunks_async`, `generate_chunks_async_list` |
| `[ScribeSerializable]` + `[ScribeField]` attributes | `define_model(...)` dicts/`FieldDef`s, or the `@scribe_model` dataclass adapter |
| `ContextNullException` / `PointerOverflowException` | `ContextNullError` / `PointerOverflowError` (both extend `ScribeFormatError`) |

Method names are snake_case throughout (`write_int32_big_endian`, `read_string_u8`, …).

## Parity with the .NET implementation

**Full parity for the wire format and everything built on it.** Every golden vector
(G1–G8, 9 files) decodes and re-encodes byte-identically; all six .NET golden layout
hashes reproduce exactly; baselines use the identical text format and evolution policy;
`inspect` mirrors the .NET annotated dump; schema exports follow the same contract as
`ScribeSchema`. For the low-level layer, every .NET public type has a Python
counterpart (see the [name mapping](#name-mapping-from-net)):

| .NET area | Python status |
|---|---|
| `ScribeSerializer` + models (reflection backend) | `define_model` / `@scribe_model` dataclasses / `serialize` / `deserialize` / `write_object` / `read_object` / `serialized_size` — full parity |
| Stream contexts (`IWriteContext`, `IReadContext`, `IMutableStream`, `IImmutableStream`, `StreamBuilder`) | `WireWriter`, `WireReader`, `MutableStream`, `ImmutableStream`, `StreamBuilder` — full parity incl. overwrite-at-cursor, `FillWith`, consume-once builder |
| `ScribeExtensions` (endian-unified, native, 24/48-bit, varints, U8/U16/U32 strings, Half/Guid/DateTime, skip/padding/align, CRC32/CRC32C, `ReadInto`/`ReadExactly`, `Slice`, `ToArraySafe`) | methods on the above classes — full parity (plus `crc32c` as a standalone function) |
| `BitPack`, `*BitwiseExtensions`, `MemoryPartitioner`/`MemoryChunk`, `IInteractivePointer` | `pack_uint32`…, `clear_bit`…, `generate_chunks`…, `InteractivePointer` — full parity |
| Converters (CRC32, LZ4, Brotli, named registry) | `crc32_converter`, `lz4_converter`, `brotli_converter`, `register_converter` — full parity (see codec note below) |
| Framing, tagged envelopes, handshake (`ScribeProtocol`) | sync + async-chunk framing, `write_tagged`/`read_tagged`, `layout_hash`/`fingerprint`/`ensure_compatible` — full parity |
| Diagnostics (`ScribeDebug`: layout, hash, baseline, inspect), `ScribeSchema` | `dump_layout`, `layout_hash`, `dump_baseline`/`verify_baseline`/`baselines_match`, `inspect`/`inspect_entries`, `scan_frames`/`scan_tagged_fields`, `to_json_schema`/`to_typescript`/`to_python`/`to_go`/`to_rust`/`to_dart`/`to_kotlin` — full parity |
| Source generator + analyzer + code fixes (compile-time layer, SS1001–SS1016) | **Not ported, by platform shape** — Python has no Roslyn; models are data definitions (or dataclasses) validated at `define_model`/decoration time. There is no compile-time enforcement to mirror. |
| `streamscribe` CLI tool | **Not ported as a binary** — its operations (inspect/schema/baseline/handshake) are library functions above; wrap them in your own script/CI step. |
| `IBufferWriter<byte>` / span-pinning fast paths (`SerializeToSpan`, `TrySerializeToSpan`, `Deserialize<T>(ReadOnlySpan)`) | **Adapted** — Python has no caller-owned spans to pin into; `serialize` returns fresh `bytes`, `deserialize` accepts any bytes-like, and `read_bytes_memory` is a plain slice. `GetSerializedSize` maps to `serialized_size` (allocates; see above). |
| Legacy reversed string encodings (`WriteStringBigEndian/LittleEndian`, `[Obsolete]` in .NET) | **Not ported** — obsolete upstream; use `write_string_u8/u16/u32`. |
| `Dispose`/`Clone` lifetime model | **Adapted** — no deterministic disposal needed; `clone()` copies, streams are GC'd. |

Remaining by-platform-shape notes:

- **Brotli** needs a codec: the optional `brotli` package (`pip install streamscribe[brotli]`)
  is used automatically when importable; otherwise pass one to
  `make_brotli_converter(max_array_length, codec)` (compressed bytes must be valid
  Brotli — encoders are not byte-identical across implementations, decoders are
  interoperable both ways), or the converter raises a clear `ScribeFormatError`.
- **LZ4** compression uses a pure-Python hash-table match finder; compressed bytes are
  valid LZ4 blocks that every StreamScribe decoder reads, but are not byte-identical
  to the .NET encoder's output. (Decoders are byte-exact both ways.)
- **Async framing** is expressed over chunk iterables/callables instead of
  `System.IO.Stream` / `System.IO.Pipelines` — same frame format and error semantics,
  adapted to the Python async model (sources may be sync or async iterables).
- **Python-native values**: where Python has a closer analogue than the TypeScript
  port's shapes, this port uses it — `Decimal` for decimal members, `uuid.UUID` for
  guid, aware `datetime` (UTC) for datetime, `ScribeDateTimeOffset` namedtuple for
  datetimeoffset. Wire bytes are identical either way.
- Truncated/malformed marker text in `inspect` quotes this port's error messages (the
  .NET dump quotes its own runtime's); float previews use Python number formatting.

## API summary

- **Direct streams**: `WireWriter`, `WireReader`, `MutableStream`, `ImmutableStream`,
  `StreamBuilder`, `create_mutable_stream`, `create_immutable_stream`, `create_stream_builder`,
  aliases `IMutableStream`/`IImmutableStream`/`IStreamBuilder`
- **Bit helpers**: `pack_uint32`, `pack_uint64`, `unpack_uint32`, `unpack_uint64`, `get_bits`,
  `get_bits64`, `set_bits`, `set_bits64`, `get_signed_bits`, `get_signed_bits64`, `set_signed_bits`,
  `set_signed_bits64`, `mask_uint32`, `mask_uint64`; `clear_bit`, `set_bit`, `is_bit_set`,
  `extract_value`, `insert_value`, `has_flag`, `set_flag`, `clear_flag`, `has_no_flag`
- **Chunks & pointer**: `generate_chunks`, `generate_chunks_async`, `generate_chunks_async_list`,
  `MemoryChunk`, `InteractivePointer` (+ `IInteractivePointer` alias)
- **Models**: `define_model`, `serialize`, `deserialize`, `write_object`, `read_object`,
  `serialized_size`, `serialize_union`, `deserialize_union`; dataclass adapter:
  `scribe_model`, `scribe_field`, `define_union`, `serialize_dataclass`,
  `deserialize_dataclass`, `dict_to_instance`
- **Diagnostics**: `dump_layout`, `layout_hash`, `fingerprint`, `ensure_compatible`,
  `dump_baseline`, `verify_baseline`, `baselines_match`, `inspect`
- **Schema export**: `to_json_schema`, `to_typescript`, `to_python`, `to_go`, `to_rust`, `to_dart`, `to_kotlin`, `to_csharp`, `to_proto`, `to_typescript_model`, `to_python_model`, `to_go_model` (annotated model definitions)
- **Low-level codecs**: `crc32`, `crc32c`/`crc32_castagnoli`, `encode_lz4_block`,
  `decode_lz4_block`, `float16_from_bits`/`float16_to_bits`, `decimal_from_bits`/`decimal_to_bits`/`decimal_to_string`,
  `guid_to_bytes`/`guid_from_bytes`/`guid_to_uuid`, `encode_text`/`decode_text`/`decode_fixed_text`,
  `hex_to_bytes`/`bytes_to_hex`, `HOST_ENDIAN`/`host_endian`
- **Framing**: `ScribeFramingOptions`, `write_message_frame`, `read_message_frames`, `write_message_frame_async`,
  `read_message_frame_async`, `read_message_frames_async`, `write_message_async`,
  `read_message_async`, `read_messages_async`, `write_tagged`, `read_tagged`, `TaggedOptions`
- **Converters**: `crc32_converter`, `ScribeCrc32Converter`, `lz4_converter`, `make_lz4_converter`,
  `brotli_converter`, `make_brotli_converter`, `BrotliCodec`, `brotli_available`,
  `register_converter`, `resolve_named_converter`, `ScribeConverter`
- **Errors**: `ScribeFormatError` (alias `ScribeSerializationError`), `ScribeTruncatedInputError`,
  `PointerOverflowError`, `ContextNullError`, `ScribeHandshakeError`
- **Types**: `ModelDef`, `FieldDef`, `TypeOptions`, `UnionDef`, `UnionValue`, `EnumDef`,
  `ScribeOptions`, `CodecContext`, `ConverterContext`, `ScribeDateTimeOffset`

## 3.3.0 additions

- **Frame compression**: `ScribeFramingOptions(compression="lz4")` wraps each frame
  payload (VarUInt32 original length + VarUInt32 compressed length + LZ4
  block) in the sync and async framing helpers; `compress_frame_payload` /
  `decompress_frame_payload` are exported. Default remains none.
- **JSON projection**: `serialize_json(model, value, ...)` /
  `deserialize_json(model, json)` for model/union roots (member names,
  `when` omitted when false, `optional` omitted at default, unions as
  `{tag, value}`, base64 bytes, ISO string times/guids; converter members and
  non-finite floats throw).
- **Schema IDL**: `parse_idl(text)` parses the `.scribe` grammar into
  `{"models", "enums", "unions"}` definitions for `serialize` and every exporter.
- **Tagged preservation**: `read_all_fields` / `write_all_fields`
  (+ `ScribeTaggedField`) round-trip unknown fields in wire order.

## Build and test

Requires Python ≥ 3.9 (`python --version`; the `py` launcher on Windows, e.g.
`py -3`). The recommended setup is a virtual environment — `.venv/` is
git-ignored, and the requirements files at the repo root do the rest:

```sh
python -m venv .venv
# activate (pick your shell):
source .venv/bin/activate          # macOS / Linux
.venv\Scripts\Activate.ps1         # Windows PowerShell
.venv\Scripts\activate.bat         # Windows cmd.exe

pip install -r requirements-dev.txt   # editable install + Brotli extra + build/twine
python -m unittest discover -s tests -v
deactivate
```

What the root files provide:

- `pyproject.toml` — package metadata and build system (the source of truth for
  dependencies; see `[project.optional-dependencies]` for the `brotli` and
  `dev` extras).
- `requirements.txt` — editable install of this checkout with the `brotli`
  extra (`pip install -r requirements.txt`). The published package itself has
  no runtime dependencies beyond the standard library.
- `requirements-dev.txt` — the same, plus the `dev` extra (`build`, `twine`)
  used to build and publish distributions.

Without a virtual environment, the equivalent direct installs are
`pip install .` (package only), `pip install ".[brotli]"` (with Brotli), and
`pip install ".[dev,brotli]"` (development setup).

The suite covers the golden vectors byte-identically, all six .NET layout-hash
goldens, LZ4/Brotli converters (Brotli skips when the `brotli` package is absent), named
converters, baselines, inspect output, sync + async framing, the direct stream layer, and
the dataclass/pydantic adapters. On top of that, `tests/test_conformance.py` runs the
cross-language conformance corpus (`fixtures/conformance/corpus.json`, 30 cases shared
byte-identically with every port — see `CONFORMANCE.md` / `CONVENTIONS.md`): every case must encode/decode
byte-identically, every proper prefix of the non-optional cases must throw, every
single-bit flip must throw or change the decoded value, crafted length/depth bombs must
be rejected, and seeded random rows must round-trip. CI (`.github/workflows/test.yml`) runs it on CPython 3.9 and 3.12.

To build a wheel/sdist for PyPI: `python -m build` (provided by the `dev`
extra / `requirements-dev.txt`), then `twine check dist/*` and
`twine upload dist/*` — publication is a manual step from the maintainer's account.

## Project layout

```
pyproject.toml       package metadata, build system, extras (brotli, dev)
requirements.txt     editable install from a checkout (with the brotli extra)
requirements-dev.txt dev setup: requirements.txt + build/twine (dev extra)
streamscribe/
  errors.py        exception types + safety-limit defaults
  types.py         ModelDef/FieldDef/TypeOptions/EnumDef/UnionDef + dict normalization
  options.py       ScribeOptions resolution
  bytes.py         hex helpers
  text.py          string encodings (utf8/ascii/latin1/utf16)
  crc32.py         IEEE CRC-32 + CRC-32C
  float16.py       IEEE-754 binary16
  decimal.py       .NET decimal bits <-> Decimal
  guid.py          .NET-layout guid <-> uuid.UUID / string
  primitives.py    scalar codecs + defaults (ScribeFormat)
  bitfields.py     bit-packed field groups
  bitwise.py       ClearBit/SetBit/HasFlag-style helpers
  bitpack.py       BitPack pack/unpack/get/set helpers
  writer.py        WireWriter (append-only)
  reader.py        WireReader (sequential, bounds-checked)
  when.py          conditional-member grammar
  typed.py         strings/blobs/collections/nested/union codec
  model.py         define_model + serialize/deserialize walk
  unions.py        polymorphic union roots
  converters.py    CRC32 converter + named-converter registry
  lz4.py           pure-Python LZ4 block codec + converter
  brotli.py        Brotli converter (optional codec)
  framing.py       message frames (sync + async) + tagged envelopes
  chunks.py        MemoryChunk + generate_chunks(+async)
  pointer.py       InteractivePointer
  stream.py        MutableStream / ImmutableStream / StreamBuilder
  layout.py        layout hash, fingerprint, handshake, dump_layout
  schema.py        JSON/TS/Python/Go/Rust/Dart/Kotlin/C#/proto export
  debug.py         wire baselines + inspect
  dataclass_adapter.py  @scribe_model dataclass adapter
  __init__.py      public re-exports
tests/
  test_golden.py       golden vectors + full parity suite (unittest)
  test_conformance.py  cross-language corpus + hardening sweeps (see CONFORMANCE.md)
  test_dataclass.py    @scribe_model adapter tests
fixtures/golden/*.bin   frozen .NET wire vectors
fixtures/conformance/corpus.json   shared conformance corpus (all ports)
```

## Part of the StreamScribe family

This is the Python port of [StreamScribe](https://github.com/mar3ksoftware/StreamScribe) (.NET),
developed at [mar3ksoftware/StreamScribe.Python](https://github.com/mar3ksoftware/StreamScribe.Python).
This package (`streamscribe`) is published on [PyPI](https://pypi.org/project/streamscribe/).
Each language port lives in its own repository and publishes independently;
the wire format is shared, defined by the WIRE-SPEC and golden vectors in the .NET repo,
and ports never change it independently.

- **.NET** — [StreamScribe](https://github.com/mar3ksoftware/StreamScribe) on
  [NuGet](https://www.nuget.org/packages/StreamScribe) (tool:
  [StreamScribe.Tool](https://www.nuget.org/packages/StreamScribe.Tool))
- **TypeScript** — [StreamScribe.TypeScript](https://github.com/mar3ksoftware/StreamScribe.TypeScript)
  on [npm](https://www.npmjs.com/package/@mar3ksoftware/streamscribe)
- **Python** — [StreamScribe.Python](https://github.com/mar3ksoftware/StreamScribe.Python)
  on [PyPI](https://pypi.org/project/streamscribe/)
- **Go** — [StreamScribe.Go](https://github.com/mar3ksoftware/StreamScribe.Go) on
  [pkg.go.dev](https://pkg.go.dev/github.com/mar3ksoftware/streamscribe-go/v3)
- **Dart** — [StreamScribe.Dart](https://github.com/mar3ksoftware/StreamScribe.Dart) on
  [pub.dev](https://pub.dev/packages/streamscribe) (generator:
  [streamscribe_generator](https://pub.dev/packages/streamscribe_generator))
- **Rust** — [StreamScribe.Rust](https://github.com/mar3ksoftware/StreamScribe.Rust) on
  [crates.io](https://crates.io/crates/streamscribe) (derive macro:
  [streamscribe-derive](https://crates.io/crates/streamscribe-derive), API docs:
  [docs.rs](https://docs.rs/streamscribe))
- **Java** — [StreamScribe.Java](https://github.com/mar3ksoftware/StreamScribe.Java) on
  [Maven Central](https://central.sonatype.com/artifact/io.github.mar3ksoftware/streamscribe)
## License

GPL-3.0-only — see `LICENSE.txt`. (Same license as the .NET implementation; if that matters for
your project, open an issue to discuss.)
