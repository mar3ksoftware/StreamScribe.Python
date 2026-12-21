# Changelog

All notable changes to the Python port are documented here. The wire format
is frozen and shared with the .NET implementation (see the
[WIRE-SPEC](https://github.com/mar3ksoftware/StreamScribe/blob/master/docs/WIRE-SPEC.md)
in the .NET repo); this port never changes it independently. Golden vectors in
`fixtures/golden/` (copied from the .NET repo) guard byte compatibility.

## 3.2.0

- Scanners and structured inspect (parity with .NET 3.2.0):
  ``scan_frames(data, framing=None)`` reports each frame's index/offset/
  header length/payload offset/declared length/truncated state
  (``FrameInfo``) without decoding payloads and never throws on malformed
  input; ``scan_tagged_fields(data)`` does the same for one tagged envelope
  (``TaggedFieldInfo``: tag, spans, truncated/out-of-order flags);
  ``inspect_entries(model, data)`` returns the structured rows behind
  ``inspect`` (``InspectEntry``: ``offset``/``end_offset``/``path``/
  ``description``/``preview``/``is_marker``) for renderers that need data
  instead of the text dump. The text dump is unchanged.
- Annotated model generators complete the matrix (parity with .NET 3.2.0):
  ``to_go_model`` (`scribe`-tagged Go structs) joins ``to_python_model`` /
  ``to_typescript_model``, mirroring ``ScribeSchema.ToGoModel``.

## 3.1.1

- Bugfix: the package failed to import on Python 3.9–3.11 with a
  `SyntaxError` in `streamscribe/schema.py` (a backslash-escaped quote
  inside an f-string expression, only legal on Python 3.12+). Rewrote the
  expression without the escape. No wire-format or API change; output is
  identical. Verified on CPython 3.9 and modern Python.

## 3.1.0

- Framing: configurable frame length prefix. `FramingOptions.length_prefix`
  (`u8`/`u16`/`u32`) and `FramingOptions.endian` can be passed to the framing
  read/write helpers, so frames embed in byte-oriented transports whose
  length fields are 1 or 2 bytes. The default remains 4-byte little-endian:
  default frames are byte-identical to earlier releases (the `G4_Framing`
  golden vector is unchanged) and the model encoding inside a frame does not
  change. Writers raise `ScribeFormatError` when a payload exceeds the
  selected prefix's maximum instead of truncating.
- Documentation: docstrings added across the public API surface.

## 3.0.0

Initial Python port of StreamScribe, at full feature parity with the .NET
implementation's wire format:

- Schema models as data: `define_model`, `serialize`/`deserialize`,
  `write_object`/`read_object`, `serialized_size`, unions — byte-identical
  to .NET against the frozen golden vectors. Dataclass models via the
  `@scribe_model` decorator are supported as well.
- Direct stream layer: `WireWriter` / `WireReader` / `MutableStream` /
  `ImmutableStream` / `StreamBuilder` with every .NET primitive codec
  (24/48-bit integers, varints, seven-bit, float16, GUID, decimal,
  datetime/timespan/datetimeoffset, U8/U16/U32 strings), endian pairs and
  `*_native` forms, cursor movement, try-reads, and CRC-32/CRC-32C.
- Bit helpers, width-specific bitwise helpers, `MemoryChunk` chunking, and
  `InteractivePointer`.
- Converters: CRC32, an LZ4 block codec (decoder byte-exact with .NET;
  encoder output valid but not byte-identical), Brotli (optional
  `streamscribe[brotli]` extra), and a named-converter registry.
- Framing over streams with the default 4-byte little-endian length prefix,
  tagged envelopes, and layout tooling: `layout_hash` / `fingerprint` /
  `ensure_compatible` handshake (reproduces all six .NET golden hashes),
  `dump_layout`, `dump_baseline` / `verify_baseline` / `baselines_match`,
  `inspect`, and schema export (`to_json_schema`, `to_typescript`).
- Typed errors: `ScribeFormatError`, `TruncatedInputError`, `ContextNullError`,
  `PointerOverflowError`, `ScribeHandshakeError`, with .NET-matching messages.
