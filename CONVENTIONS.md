# StreamScribe naming and library conventions

These conventions apply to every StreamScribe port: .NET (the source of
truth), TypeScript, Python, Go, Dart, Rust and Java. They are the contract
that keeps the seven APIs recognizably the same library in every language:
one concept has one canonical name, and the only permitted differences
between ports are the mechanical, language-idiomatic transformations
listed below. Anything not listed here as an intentional exception is a
bug in the port that diverges.

## 1. One concept, one canonical type name

Type names are **identical in every port** that has the type today.
PascalCase is used for types in all seven languages; there is no
per-language transformation of type names.

Canonical names (selection; ports that do not expose a concept omit it):

- Entry facades: `ScribeModel`, `ScribeModels`
- Schema: `ModelDef`, `EnumDef`, `FieldDef`, `UnionDef`, `LayoutTarget`
- Converters: `ScribeConverter`, `ScribeConverters`,
  `ScribeBrotliConverter`, `ScribeLz4Converter`, `ScribeCrc32Converter`
- Framing: `ScribeFraming`, `ScribeFramingOptions`, `ScribeFrameInfo`,
  `ScribeFrameCompression`, `ScribeFrameLengthPrefix`, `ScribeLengthPrefix`
- Tagged/inspect/IDL: `ScribeTaggedField`, `ScribeTaggedFieldInfo`,
  `ScribeInspectEntry`, `ScribeIdlDocument`
- Text: `ScribeTextEncoding`
- Value types where the host platform has no suitable built-in:
  `ScribeDecimal`, `ScribeGuid`, `ScribeDateTimeOffset`
- `StreamBuilder` (canonical without prefix; it was uniform from the start)

## 2. The `Scribe` prefix rule

The `Scribe` prefix is part of a canonical name or it is not there at all.
No port may add it or drop it on its own. Where a platform type would
otherwise collide or be confused with a built-in (`Decimal`, `Guid`,
`DateTimeOffset`), the prefixed name is mandatory. Attribute/annotation
canonical stems are `ScribeSerializable`, `ScribeField`,
`ScribeUnionCase`, `ScribeIgnore`, `ScribeConverter` (the `.NET`
type names carry the conventional `Attribute` suffix that C# usage omits).

## 3. Method and function names: same stem, idiomatic casing

Operations share one stem in every port; only casing follows the host
language:

| Operation stem | .NET / Go | Java / TypeScript / Dart | Python / Rust |
| --- | --- | --- | --- |
| serialize | `Serialize` | `serialize` | `serialize` |
| deserialize | `Deserialize` | `deserialize` | `deserialize` |
| row conversion (where exposed) | — | `toRow` / `fromRow` (`ScribeModels`) | `to_row` / `from_row` (derive trait) |
| scan frames | `ScanFrames` | `scanFrames` | `scan_frames` |
| write message frame | `WriteMessageAsync` (.NET pipes) / `WriteMessageFrame` (Go) | `writeMessageFrame` | `write_message_frame` |
| compress frame payload | `CompressFramePayload` (Go; internal in .NET) | `compressFramePayload` | `compress_frame_payload` |

Singular/plural is significant and must match the operation's semantics
(single frame vs all frames). Enum variant names follow the type-name
rule: PascalCase stems, identical across ports.

## 4. Error types: one stem set, per-language suffix

The concept stems are `ScribeFormat`, `ScribeTruncatedInput`,
`ScribeHandshake`, `ContextNull`, `PointerOverflow` and the base class
`ScribeSerialization`. The suffix follows the host language: `Exception`
in .NET and Java, `Error` in TypeScript, Python, Dart, Rust and Go
(e.g. `ScribeTruncatedInputException` in Java, `ScribeTruncatedInputError`
in TypeScript). Documented exceptions: .NET has no dedicated format
exception type (format failures throw `ScribeSerializationException`);
Rust exposes one `ScribeError` enum whose variants carry the stems
(`Format`, `TruncatedInput`, `PointerOverflow`, `ContextNull`,
`Handshake`); Go returns the dedicated error structs and a unified
`ScribeError` for malformed framing.

## 5. Framing API shape

The canonical operation stems are the message-frame family
(`WriteMessageFrame` / `ReadMessageFrame(s)` in the buffer/writer APIs;
.NET: `WriteMessageAsync` / `ReadMessageAsync` over pipes), `ScanFrames`,
and `CompressFramePayload` / `DecompressFramePayload` (public in the
ports; internal in .NET). The shape differs by language design and is a
documented parity exception, not a naming liberty: a facade class
(`ScribeFraming`) in .NET and Java; free functions in TypeScript, Python,
Dart and Rust; both a `WireWriter`-based message-frame family and an
`io.Writer`-based frame family (plus model-frame helpers) in Go.
Future-based APIs take the `Async` suffix in TypeScript and Dart
(`readMessageFrameAsync`); .NET returns `Task`/`ValueTask` (stream
framing proper is the .NET-only `ScribePipeFraming`, a documented
exception).

## 6. Closed list of intentional divergences

- .NET interface names carry the conventional `I` prefix
  (`IImmutableStream`, `IInteractivePointer`, ...); other ports use the
  bare stem (`ImmutableStream`).
- The integer-format enum is `IntFormat` in Java/TypeScript/Dart/Rust and
  `ScribeFormat` in .NET (the published .NET name is retained). Python and
  Go accept format names as strings and have no such type.
- .NET conversion helpers are extension-method classes
  (`ScribeExtensions`, `Int32BitwiseExtensions`, ...); Java and Rust
  expose a `Bitwise`-style helper instead.
- Built-in converter implementations take the shape of their host language: types named `ScribeCrc32Converter`/`ScribeLz4Converter`/`ScribeBrotliConverter` where exposed as types (.NET, Python classes, Rust structs); nested classes in Java (`ScribeConverters.Crc32Converter`, `ScribeConverters.Lz4Converter`, `Brotli.BrotliConverter`); prebuilt instances/factories elsewhere (Go variables `CRC32Converter`/`LZ4Converter`/`BrotliConverter`, TypeScript/Dart `crc32Converter`/`lz4Converter` values, Python `crc32_converter()` factories).
- Decimal members cross the Python API as `decimal.Decimal` (standard
  library); there is no `ScribeDecimal` type in Python or .NET
  (`System.Decimal`).
- `Layout` as a value type exists only in Java (`Layout` +
  `LayoutTarget`); other ports expose `LayoutTarget`/hash functions only.

New divergences may only be added to this list deliberately, in the same
change that introduces them.

## 7. Library-wide conventions

- **Wire format is frozen.** All ports must produce and accept identical
  bytes for the same schema and version; the conformance corpus
  (`CONFORMANCE.md`) is byte-compared in every repo.
- **Zero required runtime dependencies** in every port. Optional extras
  (Python `pydantic`/`brotli`, Rust features `derive`/`serde`) must
  stay optional.
- **Definitions are immutable and shareable.** A constructed model
  definition never changes afterwards and is safe to use concurrently from
  multiple threads; language-level registries (`ScribeModels` and
  equivalents) are thread-safe.
- **Malformed input throws** (typed errors per section 4; `Result` in Rust
  and returned `error` values in Go are the host-language idioms).
- **Versioning is lockstep across ports** (same minor/patch), with the .NET
  library/tool patch versions managed independently. Renames are breaking
  changes: they ship only with a changelog entry, and the old name is
  removed in the same release (no alias clutter). The 3.3.1 port renames
  to the canonical names in section 1 are the alignment round that
  establishes this document.
