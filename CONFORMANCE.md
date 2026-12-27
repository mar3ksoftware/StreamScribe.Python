# Conformance corpus & decoder hardening

This repository ships a cross-language conformance corpus `corpus.json`
(schema + rows + frozen expected wire bytes) plus a hardening checklist.
Running the corpus in every port proves byte-for-byte wire compatibility
far beyond the 9 golden vectors, and the sweeps prove corrupt or hostile
input is rejected cleanly. The .NET implementation is the wire-format
source of truth: if a port disagrees with the corpus, the .NET behavior
wins and the corpus (or the port) is fixed accordingly.

Fixture locations (byte-identical copies in every repo):

| Port       | Path                                                        |
|------------|-------------------------------------------------------------|
| .NET       | `tests/StreamScribe.Tests/WireVectors/conformance-corpus.json` |
| TypeScript | `fixtures/conformance/corpus.json`                          |
| Python     | `fixtures/conformance/corpus.json`                          |
| Go         | `testdata/conformance/corpus.json`                          |
| Dart       | `testdata/conformance/corpus.json`                          |
| Rust       | `testdata/conformance/corpus.json`                          |
| Java       | `src/test/resources/conformance/corpus.json`                |

## Corpus format

```json
{
  "version": 1,
  "generatedBy": "...",
  "models":  { "Name": { "name": "Name", "fields": [ ... ] } },
  "unions":  { "Name": { "name": "Name", "cases": { "1": "ModelName" } } },
  "cases": [
    { "name": "...", "model": "Name", "row": {...}, "hex": "...",
      "expect": {...},        // optional: decoded row when it differs from row
      "shortHex": "...",      // optional: valid short form (trailing optionals absent)
      "shortExpect": {...} }, // decoded row for shortHex
    { "name": "...", "union": "Name", "row": {"$union": {...}}, "hex": "..." }
  ]
}
```

- Field definitions use the TypeScript/camelCase option spellings
  (`lengthPrefix`, `countFrom`, `fixedLength`, `padAfter`, `bitOffset`,
  `bitWidth`, `enumType`, `textEncoding`, ...). Ports map keys as needed
  (Python additionally accepts snake_case).
- Nested references are strings resolved against `models`/`unions`:
  `{"type":"model","model":"Inner"}`,
  `{"type":"union","union":"ShapeUnion"}`,
  `{"type":"array","element":{"type":"model","model":"Point"}}`.
- The only converter referenced is `"crc32"` (map to the port's crc32
  converter). LZ4/Brotli converters are deliberately excluded: their
  encoders are not canonical (match choices vary), so byte-identity is
  not part of the contract — only decodability is.
- `row` is the encode input; `expect` (when present) is the decode
  expectation. They differ for when-gated fields that are absent on the
  wire (decoded value is the type default) and for the CRC converter
  (decoded value is the computed CRC; the writer recomputes it).

### Tagged row values

Plain JSON values (string/number/bool/array/object) map to the obvious
row values. Single-key objects with a `$` tag encode values JSON cannot
spell directly:

| Tag        | Meaning                                             | TS row form              | Python row form        |
|------------|-----------------------------------------------------|--------------------------|------------------------|
| `$i64`     | 64-bit integer/timespan ticks, decimal string       | `bigint`                 | `int`                  |
| `$bytes`   | byte string, hex                                    | `Uint8Array`             | `bytes`                |
| `$guid`    | GUID, canonical text                                | `string`                 | `uuid.UUID`            |
| `$decimal` | .NET decimal, exact string                          | `string`                 | `Decimal` (exact)      |
| `$datetime`| Unix-ms instant, ISO-8601 `...Z`, ms-aligned        | `Date`                   | aware `datetime` (UTC) |
| `$dto`     | `{"ticks":"<decimal>","offsetMinutes":<int>}`       | `{ticks: bigint, offsetMinutes}` | `DateTimeOffset(ticks, offset_minutes)` |
| `$float`   | `"NaN"`, `"Infinity"`, `"-Infinity"`, `"-0"`        | `number`                 | `float`                |
| `$union`   | `{"tag":<int>,"value":<row>}`                       | `{tag, value}`           | `{"tag":..., "value":...}` |

Notes: `$datetime` values are millisecond-aligned (JS `Date` has no
sub-ms precision; .NET ticks below 1ms are not corpus-tested).
`$decimal` comparison is exact including scale (`1.0` != `1.00`).

## Required corpus assertions

For every case, with models built from the corpus schema:

1. `serialize(row)` bytes equal `hex` exactly.
2. `deserialize(hex)` equals `expect` (or `row` when no `expect`):
   exact comparison — NaN equals NaN, +0 differs from -0, decimal scale
   is significant, datetimes compare by instant.
3. `serialize(deserialize(hex))` equals `hex` again.
4. When `shortHex` is present: `deserialize(shortHex)` equals
   `shortExpect` (trailing optionals absent decode to type defaults).

## Decoder-hardening checklist

These sweeps are implemented in the TypeScript
(`test/conformance.test.ts`) and Python (`tests/test_conformance.py`)
ports; other ports should implement the same checks against the corpus:

- **Truncation**: for every case without trailing optionals or a trailing
  when-gated member (exclude `packet-*`, `mode-*`), every proper prefix
  (lengths 0..n-1) must throw the port's format error. Cases over 1024
  bytes are exempt from the sweeps (they are still byte-parity tested).
- **Bit flips**: flipping any byte (`^0xFF`) of a case <= 1024 bytes must
  throw, change the decoded row, or change canonical re-encoding.
  Flips inside ignored padding decode to the same row but re-encode
  differently (pass). Flips affecting only NaN payload bits are
  unobservable through host floats (engines may preserve or canonicalize
  the payload) and are not failures. If re-encoding a decoded row itself
  throws, the flip is handled (not silently canonical).
- **Length bombs**: a bytes/string length prefix or array count above
  `MaxArrayLength` (1,000,000), a `0xFFFFFFFF` length, and an overlong
  varint (more continuation bytes than the type width allows) must throw
  promptly — never allocate the claimed size.
- **Depth bomb**: a chain of 80 nested models (79 nested `Child` levels)
  must throw (`MaxDepth` 64); depth 9 must decode.
- **Float overflow**: writing a finite double too large for float32 or
  float16 saturates to +/-Infinity (IEEE cast semantics). Ports whose
  float32 pack raises on overflow (Python `struct.pack` did) must catch
  and saturate.
- **Datetime range**: wire datetimes are int64 Unix milliseconds.
  Values outside `[-62135596800000, 253402300799999]`
  (0001-01-01T00:00:00Z .. 9999-12-31T23:59:59.999Z) must throw the
  port's format error — not a bare framework exception (`OverflowError`,
  `ArgumentOutOfRangeException`) and not a silent Invalid Date/wrap.
- **Decimal validation**: scale must be 0..28 and reserved flag bits
  (0-15 and 24-30, mask `0x7F00FFFF`) must be zero; otherwise throw the
  format error ("Decimal data is malformed."), matching the .NET
  `decimal` constructor validation. Corrupt input must never decode to a
  value that cannot be re-encoded.

## Port status

| Port       | Corpus harness | Hardening sweeps | Known gaps at time of writing |
|------------|----------------|------------------|-------------------------------|
| TypeScript | yes (`test/conformance.test.ts`) | yes | — |
| Python     | yes (`tests/test_conformance.py`) | yes | — |
| .NET       | TODO | decimal/datetime validation present | corpus harness not yet ported |
| Go         | TODO | TODO | `time.UnixMilli` silently accepts out-of-.NET-range ms; decimal scale unvalidated on read |
| Dart       | TODO | TODO | `DateTime.fromMillisecondsSinceEpoch` throws framework `ArgumentError` out of range; decimal scale unvalidated on read |
| Rust       | TODO | TODO | decimal `from_bits` does not validate scale/reserved bits (`new()` does); datetime is ticks-based with no range check |
| Java       | TODO | TODO | decimal accepts any scale into `BigDecimal` (re-encode rounds to 28); `Instant.ofEpochMilli` throws framework `DateTimeException` out of range |

## Regenerating the corpus

The corpus was generated with the TypeScript engine (30 cases covering
scalars at their extremes, formats/endian combinations, string/bytes
length prefixes and encodings, collections, nesting, bit fields,
when/optional semantics, enums, framing with CountFrom/fixedLength/
padAfter, the CRC32 converter, unions, and deep nesting). To extend it:
add models/cases in the generator, regenerate, then copy the identical
`corpus.json` bytes to every port's fixture path above and re-run every
port's harness. Never edit a single port's copy alone.

## Cross-language integration harness

`tools/cross-language/run.py` (in the StreamScribe (.NET) repo) runs
every port's adapter against this corpus and then against each other:
each port encodes all cases (bytes must match the corpus), the bytes are
exchanged under `results/exchange/<port>/<case>.bin`, and every port
decodes and re-encodes every other port's bytes. Run it on a machine with
the sibling repos checked out side by side:

    python3 tools/cross-language/run.py --require-all

See that folder's README for flags, per-port prerequisites, and the
adapter contract. Adapters live at `tools/cross-language/` (TypeScript,
Python, Go), `tool/` (Dart), `examples/` (Rust),
`CrossLanguageMain` in test sources (Java), and
`tools/cross-language/StreamScribe.CrossLanguage/` (.NET POCOs mirroring
the corpus models). Development status: the TypeScript and Python
adapters were executed end-to-end (encode identical to the corpus;
each decoded the other's 30 cases byte-identically, and the
orchestrator's comparison logic was exercised on real and deliberately
corrupted results); the Go, Dart, Rust, Java, and .NET adapters are
first-run on the maintainer machine via the command above.
