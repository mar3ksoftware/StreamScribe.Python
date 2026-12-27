"""Conformance-corpus tests: hand-generated cases in
fixtures/conformance/corpus.json (schema + rows + frozen expected bytes),
decoded/re-encoded byte-identically, plus decoder-hardening sweeps:
every proper prefix of the non-optional cases must throw, every single
bit flip must throw or change the decoded value/canonical bytes, crafted
length/depth bombs must throw, and seeded random rows must round-trip.
See CONFORMANCE.md at the repo root for the corpus format.

Mirror of the TypeScript port's test/conformance.test.ts.
"""

import json
import math
import random
import struct
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from streamscribe import (
    ScribeDateTimeOffset,
    ScribeFormatError,
    ScribeTruncatedInputError,
    crc32_converter,
    define_model,
    define_union,
    deserialize,
    deserialize_union,
    serialize,
    serialize_union,
)

CORPUS_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "conformance" / "corpus.json"

REJECTS = (ScribeFormatError, ScribeTruncatedInputError)


# ---------------------------------------------------------------------------
# Corpus loading + interpretation
# ---------------------------------------------------------------------------

def _load_corpus():
    return json.loads(CORPUS_PATH.read_text(encoding="utf-8"))


CORPUS = _load_corpus()
MODELS_SPEC = CORPUS["models"]
UNIONS_SPEC = CORPUS["unions"]

_built_models = {}
_built_unions = {}


def _build_union(name):
    if name in _built_unions:
        return _built_unions[name]
    spec = UNIONS_SPEC[name]
    cases = {int(tag): _build_model(model_name) for tag, model_name in spec["cases"].items()}
    union = define_union(name=spec["name"], cases=cases)
    _built_unions[name] = union
    return union


def _resolve_field(field):
    out = dict(field)
    if "textEncoding" in out:
        out["text_encoding"] = out.pop("textEncoding")
    if "element" in out:
        out["element"] = _resolve_field(out["element"])
    if isinstance(out.get("model"), str):
        out["model"] = _build_model(out["model"])
    if isinstance(out.get("union"), str):
        out["union"] = _build_union(out["union"])
    if out.get("converter") == "crc32":
        out["converter"] = crc32_converter
    return out


def _build_model(name):
    if name in _built_models:
        return _built_models[name]
    spec = MODELS_SPEC[name]
    model = define_model(spec["name"], [_resolve_field(f) for f in spec["fields"]])
    _built_models[name] = model
    return model


for _name in MODELS_SPEC:
    _build_model(_name)
for _name in UNIONS_SPEC:
    _build_union(_name)


def convert(value):
    """Tagged JSON -> runtime row values (see CONFORMANCE.md for the tag set)."""
    if isinstance(value, list):
        return [convert(v) for v in value]
    if isinstance(value, dict):
        if len(value) == 1 and next(iter(value)).startswith("$"):
            tag = next(iter(value))
            val = value[tag]
            if tag == "$i64":
                return int(val)
            if tag == "$bytes":
                return bytes.fromhex(val)
            if tag == "$guid":
                return uuid.UUID(val)
            if tag == "$decimal":
                return Decimal(val)
            if tag == "$datetime":
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
            if tag == "$dto":
                return ScribeDateTimeOffset(int(val["ticks"]), int(val["offsetMinutes"]))
            if tag == "$float":
                return {"NaN": float("nan"), "Infinity": float("inf"),
                        "-Infinity": float("-inf"), "-0": -0.0}[val]
            if tag == "$union":
                return {"tag": val["tag"], "value": convert(val["value"])}
            raise ValueError(f"unknown corpus tag {tag}")
        return {k: convert(v) for k, v in value.items()}
    return value


def row_equal(a, b):
    """Structural equality treating NaN as equal to NaN and distinguishing
    +0.0 from -0.0; int/float mixes (JSON 0 vs decoded 0.0) compare by value."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, int) and isinstance(b, int):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        fa, fb = float(a), float(b)
        if math.isnan(fa) and math.isnan(fb):
            return True
        return fa == fb and math.copysign(1.0, fa) == math.copysign(1.0, fb)
    if isinstance(a, (bytes, bytearray)) and isinstance(b, (bytes, bytearray)):
        return bytes(a) == bytes(b)
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        # Exact comparison including scale: Decimal("0E-255") == Decimal("0")
        # numerically, but they are different wire values.
        return a.as_tuple() == b.as_tuple()
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(row_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(row_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def contains_nan(value):
    if isinstance(value, float):
        return math.isnan(value)
    if isinstance(value, list):
        return any(contains_nan(v) for v in value)
    if isinstance(value, dict):
        return any(contains_nan(v) for v in value.values())
    return False


def _encode_case(case, row):
    if "union" in case:
        return serialize_union(_built_unions[case["union"]], row)
    return serialize(_built_models[case["model"]], row)


def _decode_case(case, data):
    if "union" in case:
        return deserialize_union(_built_unions[case["union"]], data)
    return deserialize(_built_models[case["model"]], data)


def _expect_row(case):
    return convert(case["expect"] if "expect" in case else case["row"])


# ---------------------------------------------------------------------------
# Byte-parity against the corpus
# ---------------------------------------------------------------------------

class CorpusParity(unittest.TestCase):
    def test_cases(self):
        for case in CORPUS["cases"]:
            with self.subTest(case=case["name"]):
                expected_hex = case["hex"]
                encoded = _encode_case(case, convert(case["row"]))
                self.assertEqual(encoded.hex(), expected_hex, "encoded bytes differ from corpus")
                decoded = _decode_case(case, bytes.fromhex(expected_hex))
                self.assertTrue(row_equal(decoded, _expect_row(case)), "decoded row differs")
                self.assertEqual(_encode_case(case, decoded).hex(), expected_hex, "re-encoded bytes differ")
                if "shortHex" in case:
                    short_decoded = _decode_case(case, bytes.fromhex(case["shortHex"]))
                    self.assertTrue(
                        row_equal(short_decoded, convert(case["shortExpect"])),
                        "short-form decode differs",
                    )


# ---------------------------------------------------------------------------
# Decoder-hardening sweeps
# ---------------------------------------------------------------------------

# Truncation sweep: proper prefixes must throw. Excluded: cases with
# trailing optionals or a trailing when-gated member (BitsWhenOptional,
# EnumModel), whose short forms are valid by design and are covered by the
# corpus shortHex/expect fields above.
TRUNCATION_EXCLUDED = {
    "packet-armed", "packet-disarmed", "packet-optional-zero", "mode-off", "mode-turbo",
}


class HardeningSweeps(unittest.TestCase):
    def test_truncation_sweep(self):
        for case in CORPUS["cases"]:
            if case["name"] in TRUNCATION_EXCLUDED:
                continue
            data = bytes.fromhex(case["hex"])
            if len(data) > 1024:
                continue
            for cut in range(len(data)):
                with self.subTest(case=case["name"], cut=cut):
                    with self.assertRaises(REJECTS):
                        _decode_case(case, data[:cut])

    def test_bit_flip_sweep(self):
        for case in CORPUS["cases"]:
            data = bytes.fromhex(case["hex"])
            if len(data) > 1024:
                continue
            expected = _expect_row(case)
            for i in range(len(data)):
                flipped = bytearray(data)
                flipped[i] ^= 0xFF
                flipped = bytes(flipped)
                try:
                    decoded = _decode_case(case, flipped)
                except REJECTS:
                    continue
                # A flip may legitimately decode when it lands in ignored
                # padding: then the row is unchanged but canonical
                # re-encoding differs from the flipped bytes. Exception:
                # flips affecting only NaN payload bits are unobservable
                # through Python floats (engines may preserve or
                # canonicalize the payload), so they are not failures.
                try:
                    reencoded = _encode_case(case, decoded)
                except Exception:
                    continue  # unencodable decoded row: certainly not silently canonical
                silently_canonical = row_equal(decoded, expected) and reencoded == flipped
                self.assertFalse(
                    silently_canonical and not contains_nan(decoded),
                    f"{case['name']}: bit flip at byte {i} silently produced canonical bytes",
                )

    @staticmethod
    def _varuint(n):
        out = bytearray()
        while True:
            byte = n & 0x7F
            n >>= 7
            if n:
                out.append(byte | 0x80)
            else:
                out.append(byte)
                return bytes(out)

    def test_length_prefix_bombs(self):
        bomb_bytes = define_model("BombBytes", [{"name": "Data", "order": 0, "type": "bytes"}])
        bomb_string = define_model("BombString", [{"name": "S", "order": 0, "type": "string"}])
        bomb_array = define_model("BombArray", [
            {"name": "Items", "order": 0, "type": "array", "element": {"type": "int32"}},
        ])
        with self.assertRaises(REJECTS):
            deserialize(bomb_bytes, self._varuint(0xFFFFFFFF))
        with self.assertRaises(REJECTS):
            deserialize(bomb_bytes, self._varuint(1_000_001) + b"\xaa" * 64)  # MaxArrayLength is 1_000_000
        with self.assertRaises(REJECTS):
            deserialize(bomb_string, self._varuint(1_000_001))
        with self.assertRaises(REJECTS):
            deserialize(bomb_array, self._varuint(2_000_000) + b"\x00" * 16)

    def test_float_overflow_saturates_to_infinity(self):
        # Finite doubles too large for float32/float16 saturate to
        # +/-Infinity (IEEE cast semantics, matching the .NET/TS ports)
        # instead of raising OverflowError from struct.pack.
        model = define_model("FloatEdges", [
            {"name": "F", "order": 0, "type": "float32"},
            {"name": "H", "order": 1, "type": "float16"},
        ])
        self.assertEqual(
            deserialize(model, serialize(model, {"F": 1e300, "H": 1e30})),
            {"F": float("inf"), "H": float("inf")},
        )
        self.assertEqual(
            deserialize(model, serialize(model, {"F": -1e300, "H": -1e30})),
            {"F": float("-inf"), "H": float("-inf")},
        )

    def test_datetime_range(self):
        # Milliseconds outside 0001-01-01..9999-12-31 UTC are rejected with
        # the format error (no bare OverflowError, no silent wrap).
        model = define_model("DateEdges", [{"name": "T", "order": 0, "type": "datetime"}])
        self.assertEqual(
            deserialize(model, struct.pack("<q", 253_402_300_799_999))["T"],
            datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=timezone.utc),
        )
        self.assertEqual(
            deserialize(model, struct.pack("<q", -62_135_596_800_000))["T"],
            datetime(1, 1, 1, tzinfo=timezone.utc),
        )
        with self.assertRaises(REJECTS):
            deserialize(model, struct.pack("<q", 253_402_300_800_000))
        with self.assertRaises(REJECTS):
            deserialize(model, struct.pack("<q", -62_135_596_800_001))

    def test_decimal_malformed_flags(self):
        # Mirrors the .NET decimal constructor validation: scale must be
        # 0-28 and reserved flag bits (0-15, 24-30) must be zero.
        model = define_model("DecimalEdges", [{"name": "A", "order": 0, "type": "decimal"}])
        with self.assertRaises(REJECTS):
            deserialize(model, struct.pack("<4i", 0, 0, 0, 255 << 16))
        with self.assertRaises(REJECTS):
            deserialize(model, struct.pack("<4i", 0, 0, 0, 1 << 24))
        self.assertEqual(
            deserialize(model, struct.pack("<4i", 0, 0, 0, (28 << 16) | -2**31))["A"],
            Decimal("-0E-28"),
        )

    def test_varint_overflow(self):
        var_model = define_model("VarModel", [
            {"name": "A", "order": 0, "type": "uint32", "format": "varUInt32"},
        ])
        with self.assertRaises(REJECTS):
            deserialize(var_model, b"\xff" * 10 + b"\x01")

    def test_depth_bomb(self):
        # A chain of 80 distinct nested models (no self-reference needed).
        chain = [define_model("Nest0", [{"name": "V", "order": 0, "type": "int32"}])]
        for i in range(1, 80):
            chain.append(define_model(f"Nest{i}", [
                {"name": "V", "order": 0, "type": "int32"},
                {"name": "Child", "order": 1, "type": "model", "model": chain[i - 1], "optional": True},
            ]))

        def deep_bytes(depth):
            data = struct.pack("<i", 7)
            for i in range(depth):
                data = struct.pack("<i", i) + data
            return data

        deserialize(chain[9], deep_bytes(9))  # control: shallow nesting decodes
        with self.assertRaises(REJECTS):
            deserialize(chain[79], deep_bytes(79))  # 79 levels > MaxDepth 64


# ---------------------------------------------------------------------------
# Seeded fuzz round-trips
# ---------------------------------------------------------------------------

FLOAT_POOL = [0.0, -0.0, 1.0, -1.0, 3.14, 1e300, -1e-300, 5e-324,
              float("nan"), float("inf"), float("-inf"), 123456.789]
F16_POOL = [0.0, -0.0, 1.0, -1.0, 0.5, 65504.0, -65504.0,
            float("nan"), float("inf"), float("-inf"), 3.140625]
GUID_POOL = [uuid.UUID(int=0), uuid.UUID("00112233-4455-6677-8899-aabbccddeeff"), uuid.UUID(int=2**128 - 1)]
DECIMAL_POOL = [Decimal(s) for s in (
    "0", "1", "-1", "123.45", "-0.0001",
    "79228162514264337593543950335", "0.000000000000000000000000001", "1000000.5",
)]
OFFSET_POOL = [-720, -480, 0, 330, 345, 840]
STRING_ALPHABET = ["a", "b", "Z", "0", " ", "é", "Ω", "🌍", "\n", '"', "\\"]
EPOCH = datetime(1, 1, 1, tzinfo=timezone.utc)
_MAX_MS_FROM_YEAR1 = 315_537_897_599_999  # 9999-12-31T23:59:59.999Z


def _rand_string(rng, max_len):
    return "".join(rng.choice(STRING_ALPHABET) for _ in range(rng.randint(0, max_len)))


def _rand_ascii(rng, max_len):
    return "".join(chr(rng.randint(32, 126)) for _ in range(rng.randint(0, max_len)))


def _gen_point(rng):
    return {"X": rng.randint(-2**31, 2**31 - 1), "Y": rng.randint(-2**31, 2**31 - 1)}


def _gen_all_scalars(rng):
    f32 = rng.choice(FLOAT_POOL)
    try:
        f32 = struct.unpack("f", struct.pack("f", f32))[0]
    except OverflowError:
        # A finite double too large for float32 saturates to +/-Infinity
        # (struct.pack raises; the library writer saturates the same way).
        f32 = math.copysign(math.inf, f32)
    row = {
        "Flag": rng.random() < 0.5,
        "U8": rng.randint(0, 255),
        "I8": rng.randint(-128, 127),
        "I16": rng.randint(-32768, 32767),
        "U16": rng.randint(0, 65535),
        "Ch": rng.choice(["\x00", "a", "Ω", "é", "\n"]),
        "I32": rng.randint(-2**31, 2**31 - 1),
        "U32": rng.getrandbits(32),
        "I64": rng.getrandbits(64),  # normalized to signed below
        "U64": rng.getrandbits(64),
        "F16": rng.choice(F16_POOL),
        "F32": f32,
        "F64": rng.choice(FLOAT_POOL),
        "Id": rng.choice(GUID_POOL),
        "WhenTs": EPOCH + timedelta(milliseconds=rng.randint(0, _MAX_MS_FROM_YEAR1)),
        "Span": rng.getrandbits(63) * rng.choice([1, -1]),
        "Stamp": ScribeDateTimeOffset(rng.randint(0, 3_155_378_975_999_999_999), rng.choice(OFFSET_POOL)),
        "Amount": rng.choice(DECIMAL_POOL),
        "Name": _rand_string(rng, 24),
    }
    # Normalize the int64 draw into signed range deterministically.
    raw = row["I64"] % (2**64)
    row["I64"] = raw - 2**64 if raw >= 2**63 else raw
    expect = dict(row)
    return row, expect


def _gen_formats(rng):
    return {
        "A": rng.getrandbits(32),
        "B": rng.randint(-2**31, 2**31 - 1),
        "C": rng.randint(-8388608, 8388607),
        "D": rng.randint(0, 16777215),
        "E": rng.randint(0, 65535),
        "F": rng.getrandbits(64),
        "G": rng.randint(-8388608, 8388607),
    }, None


def _gen_strings_bytes(rng):
    latin_alphabet = ["a", "b", "é", "è", "à", "ÿ", "ü"]
    latin = "".join(rng.choice(latin_alphabet) for _ in range(rng.randint(0, 40)))
    return {
        "S": _rand_string(rng, 60),
        "S8": _rand_ascii(rng, 200),
        "S16": _rand_ascii(rng, 500),
        "B": rng.randbytes(rng.randint(0, 120)),
        "B32": rng.randbytes(rng.randint(0, 40)),
        "Tag": rng.randbytes(4),
        "Latin": latin,
    }, None


def _gen_collections(rng):
    return {
        "Numbers": [rng.randint(-2**31, 2**31 - 1) for _ in range(rng.randint(0, 8))],
        "Words": [_rand_string(rng, 10) for _ in range(rng.randint(0, 6))],
        "Blobs": [rng.randbytes(rng.randint(0, 20)) for _ in range(rng.randint(0, 5))],
        "Flags": [rng.random() < 0.5 for _ in range(rng.randint(0, 6))],
        "Points": [_gen_point(rng) for _ in range(rng.randint(0, 5))],
    }, None


def _gen_nested(rng):
    def inner():
        return {"X": rng.randint(-2**31, 2**31 - 1), "S": _rand_string(rng, 10)}
    return {"Inner": inner(), "Items": [inner() for _ in range(rng.randint(0, 4))]}, None


def _gen_framing(rng):
    payload = rng.randbytes(rng.randint(0, 300))
    return {
        "Length": len(payload),
        "Payload": payload,
        "Tag": rng.randbytes(4),
        "Check": rng.randint(0, 65535),
    }, None


def _gen_bits_when_optional(rng):
    row = {
        "Kind": rng.randint(0, 3),
        "Flags": rng.randint(0, 7),
        "Armed": rng.random() < 0.5,
        "Gated": rng.randint(-2**31, 2**31 - 1),
        "Note": _rand_string(rng, 8),
        "Name": _rand_string(rng, 8),
        "Level": rng.randint(-2**31, 2**31 - 1),
        "Score": rng.choice(FLOAT_POOL),
    }
    expect = row if row["Armed"] else {**row, "Gated": 0, "Note": ""}
    return row, expect


def _gen_enum_model(rng):
    mode = rng.choice([0, 1, 7])
    row = {"Mode": mode, "Extra": _rand_string(rng, 8)}
    expect = row if mode == 7 else {"Mode": mode, "Extra": ""}
    return row, expect


def _gen_union_value(rng):
    tag = rng.choice([1, 2, 3])
    if tag == 1:
        return {"tag": tag, "value": {"Radius": rng.choice(FLOAT_POOL)}}
    if tag == 2:
        return {"tag": tag, "value": {"Text": _rand_string(rng, 12)}}
    return {"tag": tag, "value": _gen_point(rng)}


def _gen_union_field(rng):
    return {"Kind": rng.randint(-2**31, 2**31 - 1), "Shape": _gen_union_value(rng)}, None


def _gen_deep_nest(rng):
    return {"Child": {"Child": {"V": rng.randint(-2**31, 2**31 - 1)},
                      "N": rng.randint(-2**31, 2**31 - 1)}}, None


FUZZ_GENERATORS = {
    "AllScalars": _gen_all_scalars,
    "Formats": _gen_formats,
    "StringsBytes": _gen_strings_bytes,
    "Collections": _gen_collections,
    "Nested": _gen_nested,
    "Framing": _gen_framing,
    "BitsWhenOptional": _gen_bits_when_optional,
    "EnumModel": _gen_enum_model,
    "UnionField": _gen_union_field,
    "DeepNest": _gen_deep_nest,
}


class SeededFuzz(unittest.TestCase):
    def test_round_trips(self):
        rng = random.Random(0xC0FFEE)
        for model_name, gen in FUZZ_GENERATORS.items():
            model = _built_models[model_name]
            for i in range(120):
                with self.subTest(model=model_name, iteration=i):
                    row, expect = gen(rng)
                    encoded = serialize(model, row)
                    decoded = deserialize(model, encoded)
                    self.assertTrue(
                        row_equal(decoded, expect if expect is not None else row),
                        f"{model_name} fuzz #{i}: decoded row differs",
                    )
                    self.assertEqual(serialize(model, decoded), encoded, f"{model_name} fuzz #{i}: re-encode differs")
        shape = _built_unions["ShapeUnion"]
        for i in range(120):
            with self.subTest(model="ShapeUnion", iteration=i):
                row = _gen_union_value(rng)
                encoded = serialize_union(shape, row)
                decoded = deserialize_union(shape, encoded)
                self.assertTrue(row_equal(decoded, row), f"ShapeUnion fuzz #{i}: decoded row differs")
                self.assertEqual(serialize_union(shape, decoded), encoded, f"ShapeUnion fuzz #{i}: re-encode differs")


if __name__ == "__main__":
    unittest.main()
