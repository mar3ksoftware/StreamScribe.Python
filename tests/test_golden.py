"""Golden-vector tests: decode the frozen .NET wire vectors in
fixtures/golden/ (copied from the StreamScribe repo - the source of truth
for the wire format) and re-encode them byte-identically.

Transliteration of the TypeScript port's test/golden.test.ts suite."""

import asyncio
import unittest
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from streamscribe import (
    ContextNullError,
    PointerOverflowError,
    ScribeFormatError,
    StreamBuilder,
    ScribeTruncatedInputError,
    WireReader,
    WireWriter,
    baselines_match,
    brotli_available,
    brotli_converter,
    crc32,
    crc32_converter,
    crc32c,
    create_immutable_stream,
    create_mutable_stream,
    create_stream_builder,
    decimal_from_bits,
    decimal_to_bits,
    decimal_to_string,
    define_model,
    deserialize,
    deserialize_union,
    dump_baseline,
    dump_layout,
    encode_lz4_block,
    decode_lz4_block,
    ensure_compatible,
    fingerprint,
    generate_chunks,
    generate_chunks_async,
    generate_chunks_async_list,
    get_bits,
    get_bits64,
    set_bits,
    set_bits64,
    set_signed_bits,
    set_signed_bits64,
    get_signed_bits,
    get_signed_bits64,
    guid_from_bytes,
    guid_to_bytes,
    inspect,
    inspect_entries,
    layout_hash,
    lz4_converter,
    mask_uint32,
    mask_uint64,
    pack_uint32,
    pack_uint64,
    read_message_frame_async,
    read_message_frames,
    read_messages_async,
    read_object,
    read_tagged,
    read_all_fields,
    write_all_fields,
    ScribeTaggedField,
    compress_frame_payload,
    decompress_frame_payload,
    ScribeFramingOptions,
    serialize_json,
    deserialize_json,
    parse_idl,
    to_csharp,
    scan_frames,
    scan_tagged_fields,
    register_converter,
    serialize,
    serialize_union,
    serialized_size,
    to_json_schema,
    to_typescript,
    unpack_uint32,
    unpack_uint64,
    verify_baseline,
    write_message_async,
    write_message_frame,
    write_object,
    write_tagged,
    clear_bit,
    clear_flag,
    extract_value,
    has_flag,
    insert_value,
    is_bit_set,
    set_bit,
    set_flag,
    ImmutableStream,
    InteractivePointer,
    MutableStream,
    ModelDef,
    UnionDef,
)
from streamscribe import (
    TaggedOptions,
    ScribeDateTimeOffset,
    get_bits as _gb,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "golden"


def run_async(coro):
    """Drives a coroutine to completion. Uses asyncio.run normally; when already
    inside a running loop (e.g. Pyodide), steps the coroutine manually — the
    async helpers under test never suspend on real I/O."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    send_value = None
    while True:
        try:
            yielded = coro.send(send_value)
        except StopIteration as done:
            return done.value
        if isinstance(yielded, asyncio.Future) and not yielded.done():
            yielded.set_result(None)
        send_value = None


def vector(name):
    return (FIXTURES / name).read_bytes()


GoldenPrimitives = define_model("GoldenPrimitives", [
    {"name": "A", "order": 0, "type": "int32"},
    {"name": "B", "order": 1, "type": "uint16", "endian": "big"},
    {"name": "C", "order": 2, "type": "uint32", "format": "varUInt32"},
    {"name": "D", "order": 3, "type": "int32", "format": "int24"},
    {"name": "E", "order": 4, "type": "string"},
    {"name": "F", "order": 5, "type": "bool"},
])

GoldenCollections = define_model("GoldenCollections", [
    {"name": "Numbers", "order": 0, "type": "array", "element": {"type": "int32"}},
    {"name": "Words", "order": 1, "type": "array", "lengthPrefix": "u16", "element": {"type": "string"}},
])

GoldenBits = define_model("GoldenBits", [
    {"name": "Kind", "order": 0, "type": "uint32", "bitOffset": 0, "bitWidth": 2},
    {"name": "Flags", "order": 0, "type": "uint32", "bitOffset": 2, "bitWidth": 3},
])

GoldenFraming = define_model("GoldenFraming", [
    {"name": "Length", "order": 0, "type": "uint32"},
    {"name": "Payload", "order": 1, "type": "bytes", "countFrom": "Length"},
    {"name": "Tag", "order": 2, "type": "bytes", "fixedLength": 4},
    {"name": "Check", "order": 3, "type": "uint16", "padAfter": 2},
])

GoldenCrc = define_model("GoldenCrc", [
    {"name": "Length", "order": 0, "type": "uint32"},
    {"name": "Data", "order": 1, "type": "bytes", "countFrom": "Length"},
    {"name": "Checksum", "order": 2, "type": "uint32", "converter": crc32_converter},
])

GoldenOptional = define_model("GoldenOptional", [
    {"name": "Name", "order": 0, "type": "string"},
    {"name": "Level", "order": 1, "type": "int32", "optional": True},
])

GoldenWhen = define_model("GoldenWhen", [
    {"name": "Armed", "order": 0, "type": "bool"},
    {"name": "Yield", "order": 1, "type": "int32", "when": "Armed"},
])


class GoldenVectors(unittest.TestCase):
    def test_g1_primitives(self):
        b = vector("G1_Primitives.bin")
        v = deserialize(GoldenPrimitives, b)
        self.assertEqual(v["A"], 0x01020304)
        self.assertEqual(v["B"], 0x0506)
        self.assertEqual(v["C"], 300)
        self.assertEqual(v["D"], -1)
        self.assertEqual(v["E"], "Hi")
        self.assertEqual(v["F"], True)
        self.assertEqual(serialize(GoldenPrimitives, v), b)

    def test_g2_collections(self):
        b = vector("G2_Collections.bin")
        v = deserialize(GoldenCollections, b)
        self.assertEqual(v["Numbers"], [1, 2])
        self.assertEqual(v["Words"], ["a", "bc"])
        self.assertEqual(serialize(GoldenCollections, v), b)

    def test_g3_bits(self):
        b = vector("G3_Bits.bin")
        v = deserialize(GoldenBits, b)
        self.assertEqual(v["Kind"], 3)
        self.assertEqual(v["Flags"], 5)
        self.assertEqual(serialize(GoldenBits, v), b)

    def test_g4_framing(self):
        b = vector("G4_Framing.bin")
        v = deserialize(GoldenFraming, b)
        self.assertEqual(v["Length"], 3)
        self.assertEqual(list(v["Payload"]), [0xAA, 0xBB, 0xCC])
        self.assertEqual(list(v["Tag"]), [0x01, 0x02, 0x00, 0x00])
        self.assertEqual(v["Check"], 0x1234)
        self.assertEqual(serialize(GoldenFraming, v), b)

    def test_g5_crc(self):
        b = vector("G5_Crc.bin")
        v = deserialize(GoldenCrc, b)
        self.assertEqual(v["Length"], 3)
        self.assertEqual(list(v["Data"]), [0x61, 0x62, 0x63])
        self.assertEqual(serialize(GoldenCrc, v), b)
        corrupted = bytearray(b)
        corrupted[5] ^= 0xFF
        with self.assertRaisesRegex(ScribeFormatError, "CRC32 mismatch"):
            deserialize(GoldenCrc, bytes(corrupted))

    def test_g6_optional(self):
        full = vector("G6_OptionalFull.bin")
        v = deserialize(GoldenOptional, full)
        self.assertEqual(v["Name"], "Z")
        self.assertEqual(v["Level"], 7)
        self.assertEqual(serialize(GoldenOptional, v), full)
        short = deserialize(GoldenOptional, vector("G6_OptionalShort.bin"))
        self.assertEqual(short["Name"], "Z")
        self.assertEqual(short["Level"], 0)

    def test_g8_when(self):
        armed_bytes = vector("G8_WhenTrue.bin")
        armed = deserialize(GoldenWhen, armed_bytes)
        self.assertEqual(armed["Armed"], True)
        self.assertEqual(armed["Yield"], 42)
        self.assertEqual(serialize(GoldenWhen, armed), armed_bytes)
        disarmed_bytes = vector("G8_WhenFalse.bin")
        disarmed = deserialize(GoldenWhen, disarmed_bytes)
        self.assertEqual(disarmed["Armed"], False)
        self.assertEqual(disarmed["Yield"], 0)
        self.assertEqual(serialize(GoldenWhen, disarmed), disarmed_bytes)


class WireHelpers(unittest.TestCase):
    def test_crc32_check_value(self):
        self.assertEqual(crc32(b"123456789"), 0xCBF43926)
        self.assertEqual(crc32c(b"123456789"), 0xE3069283)

    def test_varint_round_trip(self):
        w = WireWriter()
        w.write_var_uint32(300)
        w.write_var_uint32(0xFFFFFFFF)
        w.write_var_int32(-1)
        w.write_var_int32(123456)
        w.write_seven_bit_encoded_int(-1)
        r = WireReader(w.to_bytes())
        self.assertEqual(r.read_var_uint32(), 300)
        self.assertEqual(r.read_var_uint32(), 0xFFFFFFFF)
        self.assertEqual(r.read_var_int32(), -1)
        self.assertEqual(r.read_var_int32(), 123456)
        self.assertEqual(r.read_seven_bit_encoded_int(), -1)
        self.assertTrue(r.at_end)

    def test_seven_bit_minus_one_is_five_bytes(self):
        w = WireWriter()
        w.write_seven_bit_encoded_int(-1)
        self.assertEqual(list(w.to_bytes()), [0xFF, 0xFF, 0xFF, 0xFF, 0x0F])

    def test_int48_edges(self):
        w = WireWriter()
        w.write_int48(-(2 ** 47))
        w.write_uint48(2 ** 48 - 1)
        w.write_int48(123456789, "big")
        r = WireReader(w.to_bytes())
        self.assertEqual(r.read_int48(), -(2 ** 47))
        self.assertEqual(r.read_uint48(), 2 ** 48 - 1)
        self.assertEqual(r.read_int48("big"), 123456789)
        with self.assertRaisesRegex(ScribeFormatError, "out of range"):
            WireWriter().write_int48(2 ** 47)

    def test_float16_round_trip(self):
        for v in [0, 1.5, -2, 65504, 0.00006103515625, -0.000000059604644775390625]:
            w = WireWriter()
            w.write_float16(v)
            self.assertEqual(WireReader(w.to_bytes()).read_float16(), v, f"float16 {v}")
        w = WireWriter()
        w.write_float16(float("inf"))
        self.assertEqual(WireReader(w.to_bytes()).read_float16(), float("inf"))

    def test_guid_dotnet_layout(self):
        guid = "00112233-4455-6677-8899-aabbccddeeff"
        b = guid_to_bytes(guid)
        self.assertEqual(list(b), [0x33, 0x22, 0x11, 0x00, 0x55, 0x44, 0x77, 0x66,
                                    0x88, 0x99, 0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff])
        self.assertEqual(guid_from_bytes(b), guid)
        self.assertEqual(guid_to_bytes(uuid.UUID(guid)), b)

    def test_decimal_bits_round_trip(self):
        for s in ["0", "1.5", "-123.4500", "79228162514264337593543950335", "0.001"]:
            self.assertEqual(decimal_to_string(decimal_from_bits(decimal_to_bits(s))), s)
        self.assertEqual(decimal_to_bits("1.5"), [15, 0, 0, 1 << 16])
        self.assertEqual(decimal_from_bits(decimal_to_bits(Decimal("1.5"))), Decimal("1.5"))

    def test_python_native_values(self):
        model = define_model("NativePacket", [
            {"name": "When", "order": 0, "type": "datetime"},
            {"name": "Span", "order": 1, "type": "timespan"},
            {"name": "Amount", "order": 2, "type": "decimal"},
            {"name": "Id", "order": 3, "type": "guid"},
            {"name": "Offset", "order": 4, "type": "datetimeoffset"},
        ])
        value = {
            "When": datetime(2024, 5, 6, 7, 8, 9, tzinfo=timezone.utc),
            "Span": 123456789,
            "Amount": Decimal("123.4500"),
            "Id": uuid.UUID("00112233-4455-6677-8899-aabbccddeeff"),
            "Offset": ScribeDateTimeOffset(638_000_000_000_000_000, -300),
        }
        back = deserialize(model, serialize(model, value))
        self.assertEqual(back, value)

    def test_lz4_block(self):
        payload = b"the quick brown fox jumps over the lazy dog " * 4
        block = encode_lz4_block(payload)
        self.assertEqual(decode_lz4_block(block, len(payload)), payload)
        match_block = bytes([0x20, 0x61, 0x62, 0x02, 0x00, 0x00])
        self.assertEqual(decode_lz4_block(match_block, 6).decode(), "ababab")
        with self.assertRaisesRegex(ScribeFormatError, "decoded 1 byte"):
            decode_lz4_block(bytes([0x10, 0x61]), 5)

    def test_lz4_converter_field(self):
        model = define_model("Lz4Packet", [
            {"name": "Blob", "order": 0, "type": "bytes", "converter": lz4_converter},
        ])
        value = {"Blob": b"compressible compressible compressible"}
        back = deserialize(model, serialize(model, value))
        self.assertEqual(back["Blob"], value["Blob"])
        empty = deserialize(model, serialize(model, {"Blob": b""}))
        self.assertEqual(len(empty["Blob"]), 0)

    def test_lz4_encoder_compresses(self):
        repetitive = bytes([7]) * 10000
        encoded = encode_lz4_block(repetitive)
        self.assertLess(len(encoded), 100)
        self.assertEqual(decode_lz4_block(encoded, len(repetitive)), repetitive)
        semi = bytes(((i >> 3) & 0xFF) if i % 97 < 90 else ((i * 31) & 0xFF) for i in range(8192))
        enc_semi = encode_lz4_block(semi)
        self.assertLess(len(enc_semi), len(semi))
        self.assertEqual(decode_lz4_block(enc_semi, len(semi)), semi)
        self.assertEqual(decode_lz4_block(encode_lz4_block(b""), 0), b"")

    def test_message_framing(self):
        w = WireWriter()
        write_message_frame(w, bytes([1, 2, 3]))
        write_message_frame(w, b"second")
        frames = read_message_frames(w.to_bytes())
        self.assertEqual(len(frames), 2)
        self.assertEqual(list(frames[0]), [1, 2, 3])
        self.assertEqual(frames[1].decode(), "second")
        with self.assertRaises(ScribeTruncatedInputError):
            read_message_frames(bytes([5, 0, 0, 0, 1]))

    def test_framing_length_prefix_options(self):
        from streamscribe import ScribeFramingOptions
        # U8: one-byte header, sync round-trip (dict form also accepted on read).
        w = WireWriter()
        write_message_frame(w, bytes([1, 2, 3]), framing=ScribeFramingOptions(length_prefix="u8"))
        self.assertEqual(list(w.to_bytes()), [3, 1, 2, 3])
        frames = read_message_frames(w.to_bytes(), framing={"length_prefix": "u8"})
        self.assertEqual(list(frames[0]), [1, 2, 3])
        with self.assertRaises(ScribeFormatError):
            write_message_frame(WireWriter(), bytes(300), framing=ScribeFramingOptions(length_prefix="u8"))
        # U16 big-endian: 300-byte payload (header 0x01 0x2C); 70,000 overflows.
        w16 = WireWriter()
        payload = bytes([7]) * 300
        write_message_frame(w16, payload, framing=ScribeFramingOptions(length_prefix="u16", endian="big"))
        b16 = w16.to_bytes()
        self.assertEqual([b16[0], b16[1]], [0x01, 0x2C])
        frames16 = read_message_frames(b16, framing=ScribeFramingOptions(length_prefix="u16", endian="big"))
        self.assertEqual(frames16[0], payload)
        with self.assertRaises(ScribeFormatError):
            write_message_frame(WireWriter(), bytes(70_000), framing=ScribeFramingOptions(length_prefix="u16"))

    def test_tagged_envelopes(self):
        data = write_tagged([(7, bytes([9])), (1, bytes([1, 2]))])
        all_tags = read_tagged(data)
        self.assertEqual(list(all_tags[1]), [1, 2])
        self.assertEqual(list(all_tags[7]), [9])
        known = read_tagged(data, known_tags=[1])
        self.assertEqual(len(known), 1)
        self.assertFalse(7 in known)
        with self.assertRaisesRegex(ScribeFormatError, "positive"):
            write_tagged([(0, bytes([1]))])
        with self.assertRaisesRegex(ScribeFormatError, "reserved"):
            from streamscribe import TaggedOptions
            write_tagged([(3, bytes([1]))], TaggedOptions(reserved_tags=[3]))
        w = WireWriter()
        w.write_uint32(0, "little")
        w.write_uint32(1, "little")
        w.write_uint8(0xAA)
        with self.assertRaisesRegex(ScribeFormatError, "reserved"):
            read_tagged(w.to_bytes())

    def test_unions(self):
        circle = define_model("Circle", [{"name": "Radius", "order": 0, "type": "float64"}])
        label = define_model("Label", [{"name": "Text", "order": 0, "type": "string"}])
        shape = UnionDef(name="Shape", cases={1: circle, 2: label})
        data = serialize_union(shape, {"tag": 2, "value": {"Text": "hi"}})
        back = deserialize_union(shape, data)
        self.assertEqual(back["tag"], 2)
        self.assertEqual(back["value"]["Text"], "hi")
        with self.assertRaisesRegex(ScribeFormatError, "Unknown union tag 9"):
            deserialize_union(shape, bytes([9]))

    def test_when_enum_literal(self):
        model = define_model("ModePacket", [
            {"name": "Mode", "order": 0, "type": "enum",
             "enumType": {"underlying": "int32", "values": {"Off": 0, "On": 1}}},
            {"name": "Extra", "order": 1, "type": "string", "when": "Mode == On"},
        ])
        on = serialize(model, {"Mode": 1, "Extra": "yes"})
        self.assertEqual(deserialize(model, on), {"Mode": 1, "Extra": "yes"})
        off = serialize(model, {"Mode": 0, "Extra": "yes"})
        self.assertEqual(deserialize(model, off), {"Mode": 0, "Extra": ""})

    def test_count_from_mismatch_throws(self):
        with self.assertRaisesRegex(ScribeFormatError, "CountFrom"):
            serialize(GoldenFraming, {"Length": 9, "Payload": bytes([1]), "Tag": b"", "Check": 0})

    def test_truncated_input(self):
        b = vector("G1_Primitives.bin")
        with self.assertRaises(ScribeTruncatedInputError):
            deserialize(GoldenPrimitives, b[:-1])
        with self.assertRaises(ScribeTruncatedInputError):
            deserialize(GoldenPrimitives, b"")


HASH_NS = "StreamScribe.Tests.Serialization."
HashGoldenPrimitives = ModelDef(name=HASH_NS + "GoldenPrimitives", fields=[
    {"name": "A", "order": 0, "type": "int32"},
    {"name": "B", "order": 1, "type": "uint16", "endian": "big"},
    {"name": "C", "order": 2, "type": "uint32", "format": "varUInt32"},
    {"name": "D", "order": 3, "type": "int32", "format": "int24"},
    {"name": "E", "order": 4, "type": "string"},
    {"name": "F", "order": 5, "type": "bool"},
])
HashGoldenBits = ModelDef(name=HASH_NS + "GoldenBits", fields=[
    {"name": "Kind", "order": 0, "type": "uint32", "bitWidth": 2},
    {"name": "Flags", "order": 0, "type": "uint32", "bitOffset": 2, "bitWidth": 3},
])
HashGoldenFraming = ModelDef(name=HASH_NS + "GoldenFraming", fields=[
    {"name": "Length", "order": 0, "type": "uint32"},
    {"name": "Payload", "order": 1, "type": "bytes", "countFrom": "Length"},
    {"name": "Tag", "order": 2, "type": "bytes", "fixedLength": 4},
    {"name": "Check", "order": 3, "type": "uint16", "padAfter": 2},
])
HashGoldenCrc = ModelDef(name=HASH_NS + "GoldenCrc", fields=[
    {"name": "Length", "order": 0, "type": "uint32"},
    {"name": "Data", "order": 1, "type": "bytes", "countFrom": "Length"},
    {"name": "Checksum", "order": 2, "type": "uint32", "converter": crc32_converter},
])
HashGoldenWhen = ModelDef(name=HASH_NS + "GoldenWhen", fields=[
    {"name": "Armed", "order": 0, "type": "bool"},
    {"name": "Yield", "order": 1, "type": "int32", "when": "Armed"},
])
HashWhenPacket = ModelDef(name=HASH_NS + "WhenPacket", fields=[
    {"name": "HasPayload", "order": 0, "type": "bool"},
    {"name": "Payload", "order": 1, "type": "int32", "when": "HasPayload"},
    {"name": "Trailer", "order": 2, "type": "byte"},
])


class LayoutAndSchema(unittest.TestCase):
    def test_layout_hash_goldens(self):
        self.assertEqual(layout_hash(HashGoldenPrimitives), "125efb6934e78486")
        self.assertEqual(layout_hash(HashGoldenBits), "563edc108ec328cd")
        self.assertEqual(layout_hash(HashGoldenCrc), "4d80503106e2898a")
        self.assertEqual(layout_hash(HashGoldenWhen), "6256d2ecf581bd43")
        self.assertEqual(layout_hash(HashWhenPacket), "d94e10cfc6ccdcaa")
        self.assertEqual(layout_hash(HashGoldenFraming), "ec201b9ca927f975")
        self.assertEqual(fingerprint(HashGoldenBits), layout_hash(HashGoldenBits))
        self.assertNotEqual(layout_hash(HashGoldenBits), layout_hash(HashGoldenPrimitives))

    def test_dump_layout(self):
        self.assertRegex(dump_layout(HashGoldenWhen), r"when Armed")
        self.assertRegex(dump_layout(HashGoldenBits), r"bits 2\+3 of 8 \(Little\)")
        self.assertRegex(dump_layout(HashGoldenFraming), r"count from Length")
        self.assertRegex(dump_layout(HashGoldenFraming), r"fixed 4")
        self.assertRegex(dump_layout(HashGoldenCrc), r"converter StreamScribe\.Serialization\.ScribeCrc32Converter")

    def test_ensure_compatible(self):
        with self.assertRaisesRegex(ScribeFormatError, "Protocol mismatch"):
            ensure_compatible(HashGoldenBits, "0000000000000000")
        ensure_compatible(HashGoldenBits, layout_hash(HashGoldenBits))

    def test_json_schema(self):
        customer = ModelDef(name="SchemaCustomer", fields=[
            {"name": "Name", "order": 0, "type": "string"},
            {"name": "Level", "order": 1, "type": "int32", "optional": True},
        ])
        order = define_model("SchemaOrder", [
            {"name": "Id", "order": 0, "type": "int32"},
            {"name": "Customer", "order": 1, "type": "model", "model": customer},
            {"name": "Raw", "order": 2, "type": "bytes", "countFrom": "Id"},
            {"name": "HasNote", "order": 3, "type": "bool"},
            {"name": "Note", "order": 4, "type": "string", "when": "HasNote"},
        ])
        schema = to_json_schema(order)
        self.assertRegex(schema, r'"\$schema":"https://json-schema\.org/draft/2020-12/schema"')
        self.assertRegex(schema, r'"title":"SchemaOrder"')
        self.assertIn('"Id":{"type":"integer"}', schema)
        self.assertIn('"Customer":{"$ref":"#/$defs/SchemaCustomer"}', schema)
        self.assertIn('"Raw":{"type":"string","contentEncoding":"base64"}', schema)
        self.assertIn('"required":["Id","Customer","Raw","HasNote"]', schema)
        self.assertIn('"$defs":{"SchemaCustomer":{"type":"object"', schema)
        self.assertIn('"required":["Name"]', to_json_schema(customer))

        ts = to_typescript(order)
        self.assertIn("export interface SchemaOrder {", ts)
        self.assertIn("Id: number;", ts)
        self.assertIn("Customer: SchemaCustomer;", ts)
        self.assertIn("Raw: Uint8Array;", ts)
        self.assertIn("HasNote: boolean;", ts)
        self.assertIn("Note?: string;", ts)
        self.assertIn("export interface SchemaCustomer {", ts)
        self.assertIn("Level?: number;", ts)

    def test_list_kind_hashes_differently(self):
        as_array = ModelDef(name="Bag", fields=[{"name": "Items", "order": 0, "type": "array", "element": {"type": "int32"}}])
        as_list = ModelDef(name="Bag", fields=[{"name": "Items", "order": 0, "type": "array", "collection": "list", "element": {"type": "int32"}}])
        self.assertNotEqual(layout_hash(as_array), layout_hash(as_list))
        self.assertEqual(dump_layout(as_array), dump_layout(as_list))


BaselineCircle = ModelDef(name="BaselineCircle", fields=[{"name": "Radius", "order": 0, "type": "float64"}])
BaselineSquare = ModelDef(name="BaselineSquare", fields=[{"name": "Side", "order": 0, "type": "float64"}])
BaselineShape = UnionDef(name="BaselineShape", cases={1: BaselineCircle, 2: BaselineSquare})
BaselineDoc = ModelDef(name="BaselineDoc", fields=[
    {"name": "Title", "order": 0, "type": "string"},
    {"name": "Shape", "order": 1, "type": "union", "union": BaselineShape},
    {"name": "Count", "order": 2, "type": "uint32"},
    {"name": "Note", "order": 3, "type": "string", "optional": True},
])


class BaselineAndInspect(unittest.TestCase):
    def test_baseline_exact_and_policy(self):
        baseline = dump_baseline([BaselineDoc, BaselineShape])
        self.assertEqual(baseline, "\n".join([
            "# StreamScribe wire baseline v1. Lines: 'Type.Member: Order' and 'Type#tag: Case'.",
            "# Regenerate with ScribeDebug.DumpBaseline() only for intentional protocol changes and review the diff.",
            "BaselineCircle.Radius: 0",
            "BaselineDoc.Title: 0",
            "BaselineDoc.Shape: 1",
            "BaselineDoc.Count: 2",
            "BaselineDoc.Note: 3",
            "BaselineShape#1: BaselineCircle",
            "BaselineShape#2: BaselineSquare",
            "BaselineSquare.Side: 0",
        ]))
        self.assertEqual(dump_baseline([BaselineShape, BaselineDoc]), baseline)
        verify_baseline(baseline, [BaselineDoc, BaselineShape])
        no_title = ModelDef(name="BaselineDoc", fields=[f for f in BaselineDoc.fields if f.name != "Title"])
        with self.assertRaisesRegex(ScribeFormatError, "was removed"):
            verify_baseline(baseline, [no_title, BaselineShape])
        with self.assertRaisesRegex(ScribeFormatError, "moved from order"):
            verify_baseline(baseline.replace("BaselineDoc.Count: 2", "BaselineDoc.Count: 9"), [BaselineDoc, BaselineShape])
        with self.assertRaisesRegex(ScribeFormatError, "new and required"):
            verify_baseline(baseline.replace("BaselineDoc.Title: 0\n", ""), [BaselineDoc, BaselineShape])

        from streamscribe import FieldDef
        doc_v2 = ModelDef(name="BaselineDoc", fields=list(BaselineDoc.fields) + [
            FieldDef(name="Extra", order=4, type="string", optional=True),
        ])
        verify_baseline(baseline, [doc_v2, BaselineShape])
        with self.assertRaisesRegex(ScribeFormatError, "changed case set"):
            verify_baseline(baseline.replace("BaselineShape#2: BaselineSquare", "BaselineShape#2: BaselineCircle"), [BaselineDoc, BaselineShape])
        with self.assertRaisesRegex(ScribeFormatError, "Malformed baseline"):
            verify_baseline("this is not a baseline", [BaselineDoc])

    def test_baselines_match(self):
        baseline = dump_baseline([BaselineDoc, BaselineShape])
        self.assertTrue(baselines_match(baseline, baseline))
        self.assertTrue(baselines_match(baseline, "\n".join(reversed(baseline.split("\n")))))
        self.assertFalse(baselines_match(baseline, baseline.replace("BaselineDoc.Count: 2", "BaselineDoc.Count: 3")))
        with self.assertRaisesRegex(ScribeFormatError, "Malformed baseline"):
            baselines_match("nope", "also nope")

    def test_inspect(self):
        data = serialize(GoldenPrimitives, {"A": 0x01020304, "B": 0x0506, "C": 300, "D": -1, "E": "Hi", "F": True})
        dump = inspect(GoldenPrimitives, data)
        self.assertRegex(dump, r"\.A : Int32 \(Little\) = 16909060")
        self.assertRegex(dump, r"\.B : UInt16 \(Big\) = 1286")
        self.assertRegex(dump, r'\.E : string \(Utf8, prefix VarUInt32\) = "Hi"')
        self.assertRegex(dump, r"\.F : Boolean \(Little\) = True")
        self.assertRegex(dump, r"0000\.\.0004")
        self.assertRegex(inspect(GoldenPrimitives, data[:5]), r"<truncated:")
        self.assertRegex(inspect(GoldenPrimitives, data + bytes([9, 9, 9])), r"trailing 3 byte\(s\) ignored")
        when_model = define_model("InspectWhen", [
            {"name": "Armed", "order": 0, "type": "bool"},
            {"name": "Yield", "order": 1, "type": "int32", "when": "Armed"},
            {"name": "Level", "order": 2, "type": "int32", "optional": True},
        ])
        self.assertRegex(
            inspect(when_model, serialize(when_model, {"Armed": False, "Yield": 42, "Level": 7})),
            r"\.Yield : <absent: When 'Armed' was not true>",
        )
        self.assertRegex(
            inspect(when_model, serialize(when_model, {"Armed": True, "Yield": 42, "Level": 7})[:5]),
            r"\.Level : <absent: end of input>",
        )
        self.assertRegex(inspect(GoldenBits, serialize(GoldenBits, {"Kind": 3, "Flags": 5})), r"bits 2\+3 of 8 \(Little\) = 5")


class _AddOneConverter:
    def write(self, writer, value, ctx):
        writer.write_uint32(value + 1, "little")

    def read(self, reader, ctx):
        return reader.read_uint32("little") - 1


class NamedConverters(unittest.TestCase):
    def test_registry(self):
        register_converter("test-suite/add-one", _AddOneConverter(), "int32")
        with self.assertRaises(ScribeFormatError):
            register_converter("test-suite/add-one", _AddOneConverter(), "int32")
        model = define_model("InlinePacket", [
            {"name": "Id", "order": 0, "type": "int32"},
            {"name": "Offset", "order": 1, "type": "int32", "converterName": "test-suite/add-one"},
        ])
        self.assertEqual(deserialize(model, serialize(model, {"Id": 1, "Offset": 5})), {"Id": 1, "Offset": 5})
        self.assertRegex(dump_layout(model), r"inline converter 'test-suite/add-one'")
        self.assertRegex(inspect(model, serialize(model, {"Id": 1, "Offset": 5})), r"\.Offset : inline converter 'test-suite/add-one' = 5")
        unknown = define_model("UnknownConvPacket", [
            {"name": "X", "order": 0, "type": "int32", "converterName": "test-suite/never-registered"},
        ])
        with self.assertRaisesRegex(ScribeFormatError, "unknown inline converter"):
            serialize(unknown, {"X": 1})


@unittest.skipUnless(brotli_available(), "brotli package not installed")
class BrotliConverterTests(unittest.TestCase):
    def test_brotli_round_trip(self):
        model = define_model("BrotliPacket", [
            {"name": "Data", "order": 0, "type": "bytes", "converter": brotli_converter},
        ])
        value = {"Data": b"compressible data " * 20}
        data = serialize(model, value)
        self.assertEqual(deserialize(model, data), value)
        self.assertLess(len(data), len(value["Data"]))


class DirectOperations(unittest.TestCase):
    def test_wire_writer_reader(self):
        writer = WireWriter()
        writer.write_int32_big_endian(0x01020304)
        writer.write_uint16_little_endian(0x0506)
        writer.write_int8(-5)
        writer.write_string_u8("hi")
        writer.write_string_u16("hé", "big")
        writer.write_string_u32("x", "little")
        writer.write_half(1.5)
        data = writer.to_bytes()

        reader = WireReader(data)
        self.assertEqual(reader.read_int32_big_endian(), 0x01020304)
        self.assertEqual(reader.read_uint16_little_endian(), 0x0506)
        self.assertEqual(reader.read_int8(), -5)
        self.assertEqual(reader.read_string_u8(), "hi")
        self.assertEqual(reader.read_string_u16("big"), "hé")
        self.assertEqual(reader.read_string_u32("little"), "x")
        self.assertEqual(reader.read_half(), 1.5)
        self.assertTrue(reader.at_end)
        self.assertIsNone(reader.try_read_uint8())

        a = WireWriter()
        a.write_int64_big_endian(9)
        a.write_double_little_endian(2.5)
        b = WireWriter()
        b.write_int64(9, "big")
        b.write_double(2.5, "little")
        self.assertEqual(a.to_bytes(), b.to_bytes())

        with self.assertRaisesRegex(ScribeFormatError, "exceeds U8 max"):
            WireWriter().write_string_u8("x" * 256)

        r2 = WireReader(bytes([1, 2, 3, 4, 5]))
        self.assertEqual(r2.align_read(4), 0)
        r2.move_by(1)
        self.assertEqual(r2.align_read(4), 3)
        self.assertIsNone(r2.try_read_bytes(2))
        self.assertEqual(r2.position, 4)
        r2.move_to(0)
        self.assertEqual(r2.try_read_bytes(2), bytes([1, 2]))
        with self.assertRaises(PointerOverflowError):
            r2.move_to(6)
        with self.assertRaises(PointerOverflowError):
            r2.move_by(-3)

        dest = bytearray(4)
        r3 = WireReader(bytes([9, 8]))
        self.assertEqual(r3.read_into(dest), 2)
        self.assertEqual(bytes(dest[:2]), bytes([9, 8]))
        with self.assertRaisesRegex(ScribeTruncatedInputError, r"Cannot read 2 bytes at position 2 \(got 0\)"):
            r3.read_exactly(bytearray(2))

        text = b"123456789"
        r4 = WireReader(text)
        r4.skip(3)
        self.assertEqual(r4.crc32(), 0xCBF43926)
        self.assertEqual(r4.crc32_c(), 0xE3069283)
        self.assertEqual(r4.byte_at(0), 0x31)
        self.assertEqual(list(WireReader(text)), list(text))

    def test_mutable_streams(self):
        stream = create_mutable_stream()
        stream.write_uint32_little_endian(0x11223344).write_string_u8("Ok")
        self.assertEqual(stream.length, 7)
        self.assertEqual(stream.position, 7)

        stream.move_to(0)
        self.assertEqual(stream.read_uint32_little_endian(), 0x11223344)
        stream.move_to(0).write_uint16_little_endian(0x5566)
        self.assertEqual(stream.to_bytes()[:2], bytes([0x66, 0x55]))
        self.assertEqual(stream.length, 7)

        stream.fill_with(0xEE)
        self.assertEqual(stream.to_bytes(), bytes([0xEE]) * 7)
        self.assertEqual(stream.position, 7)

        copy = stream.clone()
        copy.move_to(0).write_uint8(1)
        self.assertEqual(stream.byte_at(0), 0xEE)
        sliced = stream.slice(2, 2)
        self.assertIsInstance(sliced, ImmutableStream)
        self.assertEqual(sliced.length, 2)
        self.assertEqual(sliced.read_uint8(), 0xEE)
        self.assertFalse(stream.equals(copy))
        self.assertTrue(stream.equals(stream.to_bytes()))

        immutable = StreamBuilder.create_immutable(bytes([7, 8]))
        self.assertIsInstance(immutable, ImmutableStream)
        self.assertEqual(immutable.read_uint8(), 7)
        builder = StreamBuilder.get_instance().with_context(bytes([1, 2, 3]))
        mutable = builder.build_mutable_stream()
        self.assertIsInstance(mutable, MutableStream)
        self.assertEqual(mutable.length, 3)
        self.assertEqual(builder.build_mutable_stream().length, 0)
        with self.assertRaises(ContextNullError):
            builder.build_immutable_stream()
        self.assertEqual(create_stream_builder().build_mutable_stream().length, 0)
        self.assertEqual(create_immutable_stream(bytes([4])).read_uint8(), 4)

    def test_write_read_object_on_streams(self):
        value = {"A": 1, "B": 2, "C": 3, "D": 4, "E": "x", "F": True}
        stream = create_mutable_stream()
        stream.write_uint8(0xEE)
        write_object(stream, GoldenPrimitives, value)
        self.assertEqual(serialized_size(GoldenPrimitives, value), len(serialize(GoldenPrimitives, value)))
        self.assertEqual(stream.to_bytes().__len__(), 1 + serialized_size(GoldenPrimitives, value))
        stream.move_to(1)
        self.assertEqual(read_object(stream, GoldenPrimitives), value)
        writer = WireWriter()
        write_object(writer, GoldenPrimitives, value)
        self.assertEqual(writer.to_bytes(), serialize(GoldenPrimitives, value))

    def test_bitpack(self):
        packed = pack_uint32((0b101, 3), (0b11, 2))
        self.assertEqual(packed, 0b11101)
        self.assertEqual(unpack_uint32(packed, 3, 2), [0b101, 0b11])
        self.assertEqual(get_bits(packed, 3, 2), 0b11)
        self.assertEqual(set_bits(0, 4, 3, 0b101), 0b1010000)
        self.assertEqual(mask_uint32(3), 0b111)
        self.assertEqual(mask_uint32(32), 0xFFFFFFFF)
        self.assertEqual(mask_uint64(64), (1 << 64) - 1)
        self.assertEqual(get_signed_bits(0b101, 0, 3), -3)
        self.assertEqual(set_signed_bits(0, 0, 3, -3), 0b101)
        self.assertEqual(get_signed_bits64(0b101, 0, 3), -3)
        packed64 = pack_uint64((5, 3), (7, 3))
        self.assertEqual(packed64, 61)
        self.assertEqual(unpack_uint64(packed64, 3, 3), [5, 7])
        self.assertEqual(get_bits64(set_bits64(0, 10, 4, 9), 10, 4), 9)
        with self.assertRaisesRegex(ScribeFormatError, r"offset \+ count"):
            get_bits(0, 31, 2)
        with self.assertRaisesRegex(ScribeFormatError, "does not fit"):
            set_bits(0, 0, 3, 8)
        with self.assertRaisesRegex(ScribeFormatError, "exceeds the 32-bit unit"):
            pack_uint32((1, 33))

    def test_bitwise(self):
        self.assertEqual(clear_bit(0xFF, 1), 0xFD)
        self.assertEqual(set_bit(0, 5), 32)
        self.assertTrue(is_bit_set(32, 5))
        self.assertFalse(is_bit_set(32, 4))
        self.assertEqual(extract_value(0b110110, 2, 3), 0b101)
        self.assertEqual(insert_value(0, 4, 0b11), 0b110000)
        self.assertTrue(has_flag(0b110, 0b100))
        self.assertEqual(set_flag(0b100, 0b001), 0b101)
        self.assertEqual(clear_flag(0b111, 0b010), 0b101)
        self.assertEqual(set_bit(1 << 40, 40), 1 << 40)
        self.assertEqual(extract_value(0xFF << 8, 8, 8), 0xFF)
        with self.assertRaisesRegex(ScribeFormatError, "out of range"):
            clear_bit(0, 32)
        with self.assertRaisesRegex(ScribeFormatError, "out of range"):
            is_bit_set(1 << 63, 64)

    def test_chunks_sync(self):
        data = bytes(range(10))
        chunks = list(generate_chunks(4, data))
        self.assertEqual([c.position for c in chunks], [0, 4, 8])
        self.assertEqual([len(c.data) for c in chunks], [4, 4, 2])
        self.assertEqual(chunks[1].data, bytes([4, 5, 6, 7]))
        with self.assertRaisesRegex(ScribeFormatError, "Chunk size must be > 0"):
            generate_chunks(0, data)

    def test_interactive_pointer(self):
        pointer = InteractivePointer(0, 3)
        self.assertEqual(pointer.current, 0)
        pointer.advance()
        pointer.set_offset(2)
        self.assertEqual(pointer.current, 3)
        with self.assertRaises(PointerOverflowError):
            pointer.advance()
        with self.assertRaisesRegex(PointerOverflowError, r"has to be contained within the range of 0\.\.3"):
            pointer.advance()
        pointer.regress()
        pointer.set_position(0)
        self.assertEqual(pointer.current, 0)
        with self.assertRaisesRegex(PointerOverflowError, "will cause the value of 0 to overflow"):
            pointer.set_boundaries(2, 5)
        pointer.set_start_boundary(0)
        pointer.set_stop_boundary(2)
        self.assertEqual(pointer.stop, 2)
        with self.assertRaises(PointerOverflowError):
            pointer.set_offset(3)


class AsyncFraming(unittest.TestCase):
    def test_async_framing_round_trip(self):
        async def scenario():
            chunks = []
            def sink(c):
                chunks.append(bytes(c))
            await write_message_async(sink, GoldenPrimitives, {"A": 1, "B": 2, "C": 3, "D": 4, "E": "x", "F": True})
            await write_message_async(sink, GoldenPrimitives, {"A": 5, "B": 6, "C": 7, "D": 8, "E": "yy", "F": False})
            all_bytes = b"".join(chunks)

            async def one_byte(data):
                for i in range(len(data)):
                    yield data[i:i + 1]

            got = [v async for v in read_messages_async(one_byte(all_bytes), GoldenPrimitives)]
            self.assertEqual(got, [
                {"A": 1, "B": 2, "C": 3, "D": 4, "E": "x", "F": True},
                {"A": 5, "B": 6, "C": 7, "D": 8, "E": "yy", "F": False},
            ])

            async def single():
                yield all_bytes
            first = await read_message_frame_async(single())
            self.assertGreater(len(first), 0)

            with self.assertRaises(ScribeTruncatedInputError):
                async for _v in read_messages_async(one_byte(all_bytes[:-2]), GoldenPrimitives):
                    pass

        run_async(scenario())

    def test_async_framing_u16_length_prefix(self):
        async def scenario():
            from streamscribe import ScribeFramingOptions
            framing = ScribeFramingOptions(length_prefix="u16", endian="big")
            chunks = []
            def sink(c):
                chunks.append(bytes(c))
            await write_message_async(sink, GoldenPrimitives, {"A": 1, "B": 2, "C": 3, "D": 4, "E": "x", "F": True}, framing=framing)
            all_bytes = b"".join(chunks)

            async def one_byte(data):
                for i in range(len(data)):
                    yield data[i:i + 1]

            got = [v async for v in read_messages_async(one_byte(all_bytes), GoldenPrimitives, framing=framing)]
            self.assertEqual(got, [{"A": 1, "B": 2, "C": 3, "D": 4, "E": "x", "F": True}])

            async def truncated():
                yield b"\x01"
            with self.assertRaises(ScribeTruncatedInputError):
                await read_message_frame_async(truncated(), framing=ScribeFramingOptions(length_prefix="u16"))

        run_async(scenario())

    def test_generate_chunks_async(self):
        async def scenario():
            data = bytes(range(10))

            async def byte_gen():
                for b in data:
                    yield b

            streamed = [c async for c in generate_chunks_async(3, byte_gen())]
            self.assertEqual([c.position for c in streamed], [0, 3, 6, 9])
            self.assertEqual([b for c in streamed for b in c.data], list(data))
            collected = await generate_chunks_async_list(5, data)
            self.assertEqual([len(c.data) for c in collected], [5, 5])

        run_async(scenario())


class ScannersAndInspectEntries(unittest.TestCase):
    def _frame(self, payload):
        writer = WireWriter()
        write_message_frame(writer, bytes(payload))
        return writer.to_bytes()

    def test_scan_frames(self):
        both = self._frame([1, 2, 3]) + self._frame([4])
        frames = scan_frames(both)
        self.assertEqual(len(frames), 2)
        first = frames[0]
        self.assertEqual(
            (first.index, first.offset, first.header_length, first.payload_offset,
             first.declared_length, first.total_length, first.is_truncated),
            (0, 0, 4, 4, 3, 7, False),
        )
        self.assertEqual(frames[1].offset, 7)
        self.assertEqual(frames[1].declared_length, 1)
        self.assertFalse(frames[1].is_truncated)

        cut_payload = scan_frames(both[:6])
        self.assertEqual(len(cut_payload), 1)
        self.assertTrue(cut_payload[0].is_truncated)
        self.assertEqual(cut_payload[0].declared_length, 3)

        cut_header = scan_frames(self._frame([9])[:3])
        self.assertEqual(len(cut_header), 1)
        self.assertTrue(cut_header[0].is_truncated)
        self.assertEqual(cut_header[0].header_length, 3)
        self.assertEqual(cut_header[0].declared_length, 0)
        self.assertEqual(scan_frames(b""), [])

        from streamscribe import ScribeFramingOptions
        be = scan_frames(bytes([0x00, 0x03, 9, 8, 7]), framing=ScribeFramingOptions(length_prefix="u16", endian="big"))
        self.assertEqual(len(be), 1)
        self.assertEqual(be[0].header_length, 2)
        self.assertEqual(be[0].declared_length, 3)
        self.assertFalse(be[0].is_truncated)

    def test_scan_tagged_fields(self):
        data = write_tagged([(1, b"\xaa"), (3, b"\xbb\xcc")])
        fields = scan_tagged_fields(data)
        self.assertEqual(len(fields), 2)
        first = fields[0]
        self.assertEqual(
            (first.index, first.tag, first.offset, first.header_length, first.payload_offset,
             first.declared_length, first.is_truncated, first.is_out_of_order),
            (0, 1, 0, 8, 8, 1, False, False),
        )
        self.assertEqual(fields[1].tag, 3)
        self.assertEqual(fields[1].offset, 9)
        self.assertEqual(fields[1].declared_length, 2)

        writer = WireWriter()
        writer.write_uint32(3, "little")
        writer.write_uint32(1, "little")
        writer.write_uint8(7)
        writer.write_uint32(2, "little")
        writer.write_uint32(1, "little")
        writer.write_uint8(8)
        oo = scan_tagged_fields(writer.to_bytes())
        self.assertEqual(len(oo), 2)
        self.assertEqual(oo[1].tag, 2)
        self.assertTrue(oo[1].is_out_of_order)

        cut = scan_tagged_fields(data[:18])
        self.assertEqual(len(cut), 2)
        self.assertTrue(cut[1].is_truncated)
        self.assertEqual(cut[1].declared_length, 2)
        self.assertEqual(scan_tagged_fields(b""), [])

    def test_inspect_entries(self):
        data = serialize(GoldenPrimitives, {"A": 42, "B": 5, "C": 300, "D": -1, "E": "Hi", "F": True})
        entries = inspect_entries(GoldenPrimitives, data)
        dump = inspect(GoldenPrimitives, data)
        self.assertEqual(len(entries), len(dump.split("\n")))
        a = next(e for e in entries if e.path.endswith(".A"))
        self.assertEqual((a.offset, a.end_offset, a.preview, a.is_marker), (0, 4, "42", False))
        self.assertIn("Int32", a.description)

        truncated = inspect_entries(GoldenPrimitives, data[:5])
        last = truncated[-1]
        self.assertTrue(last.is_marker)
        self.assertTrue(last.description.startswith("truncated:"))
        self.assertEqual(last.offset, -1)

        when_model = define_model("EntriesWhen", [
            {"name": "Armed", "order": 0, "type": "bool"},
            {"name": "Level", "order": 1, "type": "int32", "optional": True},
        ])
        absent = inspect_entries(when_model, serialize(when_model, {"Armed": True, "Level": 7})[:1])
        level = next(e for e in absent if e.path.endswith(".Level"))
        self.assertTrue(level.is_marker)
        self.assertTrue(level.description.startswith("absent:"))
        self.assertEqual(level.end_offset, -1)


if __name__ == "__main__":
    unittest.main()


def test_schema_langs_mirror_dotnet():
    from streamscribe.schema import to_dart, to_go, to_kotlin, to_python, to_rust
    from streamscribe import FieldDef, ModelDef
    customer = ModelDef(name="SchemaCustomer", fields=[FieldDef(name="Name", order=0, type="string"), FieldDef(name="Level", order=1, type="int32", optional=True)])
    order = ModelDef(name="SchemaOrder", fields=[FieldDef(name="Id", order=0, type="int32"), FieldDef(name="Customer", order=1, type="model", model=customer), FieldDef(name="Raw", order=2, type="bytes"), FieldDef(name="HasNote", order=3, type="bool"), FieldDef(name="Note", order=4, type="string", when="HasNote")])
    py = to_python(order)
    assert "Note: Optional[str]" in py and "Raw: bytes" in py
    go = to_go(order)
    assert "type SchemaOrder struct {" in go and "*string" in go
    rust = to_rust(order)
    assert "pub Note: Option<String>," in rust
    dart = to_dart(order)
    assert "final String? Note;" in dart and "factory SchemaOrder.fromJson" in dart
    kotlin = to_kotlin(order)
    assert "data class SchemaOrder(" in kotlin and "String? = null" in kotlin


def test_schema_csharp_proto_mirror_dotnet():
    from streamscribe.schema import to_csharp, to_proto
    from streamscribe import FieldDef, ModelDef
    customer = ModelDef(name="SchemaCustomer", fields=[FieldDef(name="Name", order=0, type="string"), FieldDef(name="Level", order=1, type="int32", optional=True)])
    order = ModelDef(name="SchemaOrder", fields=[FieldDef(name="Id", order=0, type="int32"), FieldDef(name="Customer", order=1, type="model", model=customer), FieldDef(name="Raw", order=2, type="bytes", count_from="Id"), FieldDef(name="HasNote", order=3, type="bool"), FieldDef(name="Note", order=4, type="string", when="HasNote")])
    cs = to_csharp(order)
    assert "public sealed partial class SchemaOrder" in cs
    assert "[ScribeField(0)] public int Id { get; set; }" in cs
    assert "[ScribeField(2, CountFrom = nameof(Id))] public byte[] Raw { get; set; } = [];" in cs
    assert "[ScribeField(1, Optional = true)] public int Level { get; set; }" in cs
    styled = ModelDef(name="Styled", fields=[FieldDef(name="Amount", order=0, type="int32", format="varUInt32"), FieldDef(name="Label", order=1, type="string", length_prefix="u16", text_encoding="latin1")])
    styled_cs = to_csharp(styled)
    assert "[ScribeField(0, Format = ScribeFormat.VarUInt32)] public int Amount { get; set; }" in styled_cs
    assert "[ScribeField(1, LengthPrefix = ScribeLengthPrefix.U16, TextEncoding = ScribeTextEncoding.Latin1)] public string Label { get; set; } = \"\";" in styled_cs
    proto = to_proto(order)
    assert 'syntax = "proto3";' in proto
    assert "message SchemaOrder {" in proto
    assert "optional int32 Level = 2;" in proto
    assert "string Note = 5; // present when HasNote" in proto
    from streamscribe.schema import to_python_model, to_typescript_model
    pym = to_python_model(order)
    assert "from streamscribe import scribe_field, scribe_model" in pym
    assert "@scribe_model" in pym and "class SchemaCustomer:" in pym
    assert "Id: int = scribe_field(order = 0)" in pym
    assert "Customer: SchemaCustomer = scribe_field(order = 1)" in pym
    assert 'Raw: bytes = scribe_field(order = 2, count_from = "Id")' in pym
    assert 'Note: Optional[str] = scribe_field(order = 4, when = "HasNote")' in pym
    assert "Level: Optional[int] = scribe_field(order = 1, optional = True)" in pym
    tsm = to_typescript_model(order)
    assert "export const SchemaCustomer = defineModel({" in tsm
    assert "{ name: 'Raw', order: 2, type: 'bytes', countFrom: 'Id' }" in tsm
    assert "{ name: 'Note', order: 4, type: 'string', when: 'HasNote' }" in tsm
    from streamscribe.schema import to_go_model
    gom = to_go_model(order)
    assert "package schema" in gom
    assert "type SchemaOrder struct {" in gom
    assert 'Id int32 `scribe:"0"`' in gom
    assert 'Raw []byte `scribe:"2,countfrom=Id"`' in gom
    assert '*string `scribe:"4,when=HasNote"`' in gom


def test_robustness_truncations_and_corruptions_stay_typed():
    from streamscribe.errors import ScribeFormatError, ScribeTruncatedInputError
    allowed = (ScribeFormatError, ScribeTruncatedInputError)
    cases = [
        (GoldenPrimitives, "G1_Primitives.bin"),
        (GoldenCollections, "G2_Collections.bin"),
        (GoldenBits, "G3_Bits.bin"),
        (GoldenFraming, "G4_Framing.bin"),
    ]
    for model, name in cases:
        data = vector(name)
        for length in range(len(data)):
            try:
                deserialize(model, data[:length])
            except allowed:
                pass
        for i in range(len(data)):
            mutated = bytearray(data)
            mutated[i] ^= 0xFF
            try:
                deserialize(model, bytes(mutated))
            except allowed:
                pass


class Fix153Features(unittest.TestCase):
    def test_lz4_compressed_frames(self):
        framing = ScribeFramingOptions(compression="lz4")
        payload = b"compressible compressible payload payload"
        writer = WireWriter()
        write_message_frame(writer, payload, framing)
        write_message_frame(writer, b"", framing)
        frames = read_message_frames(writer.to_bytes(), framing=framing)
        self.assertEqual(frames, [payload, b""])
        self.assertEqual(compress_frame_payload(b""), b"\x00\x00")
        self.assertEqual(decompress_frame_payload(b"\x00\x00"), b"")
        with self.assertRaises(ScribeFormatError):
            decompress_frame_payload(b"\x00\x00\x09")
        with self.assertRaises(ScribeFormatError):
            decompress_frame_payload(compress_frame_payload(payload), 4)

    def test_json_projection(self):
        inner = define_model("JsonInner", [
            {"name": "Note", "order": 0, "type": "string"},
            {"name": "Score", "order": 1, "type": "float64"},
        ])
        ping = define_model("JsonPing", [{"name": "Seq", "order": 0, "type": "int32"}])
        reading = define_model("JsonReading", [{"name": "Value", "order": 0, "type": "int32"}])
        signal = UnionDef(name="JsonSignal", cases={1: ping, 2: reading})
        outer = define_model("JsonOuter", [
            {"name": "Id", "order": 0, "type": "int32"},
            {"name": "Kind", "order": 1, "type": "enum", "enum_type": {"name": "JsonColor", "underlying": "byte", "values": {"Red": 1, "Blue": 2}}},
            {"name": "Blob", "order": 2, "type": "bytes"},
            {"name": "Inner", "order": 3, "type": "model", "model": inner},
            {"name": "Signal", "order": 4, "type": "union", "union": signal},
            {"name": "Tag", "order": 5, "type": "string", "optional": True},
        ])
        value = {
            "Id": 42, "Kind": 2, "Blob": b"\x01\x02\xfa",
            "Inner": {"Note": "hi", "Score": 1.5},
            "Signal": {"tag": 2, "value": {"Value": -7}},
            "Tag": "",
        }
        text = serialize_json(outer, value)
        import json as _json
        parsed = _json.loads(text)
        self.assertEqual(parsed["Blob"], "AQL6")
        self.assertEqual(parsed["Signal"], {"tag": "JsonReading", "value": {"Value": -7}})
        self.assertNotIn("Tag", parsed)
        back = deserialize_json(outer, text)
        self.assertEqual(back["Id"], 42)
        self.assertEqual(back["Blob"], b"\x01\x02\xfa")
        self.assertEqual(back["Inner"], {"Note": "hi", "Score": 1.5})
        self.assertEqual(back["Signal"], {"tag": 2, "value": {"Value": -7}})
        self.assertEqual(back["Tag"], "")
        self.assertEqual(deserialize_json(signal, serialize_json(signal, {"tag": 1, "value": {"Seq": 9}})), {"tag": 1, "value": {"Seq": 9}})
        with self.assertRaises(ScribeFormatError):
            serialize_json(outer, {**value, "Inner": {"Note": "x", "Score": float("inf")}})

    def test_idl_parse_and_roundtrip(self):
        doc = parse_idl("""
            enum Color : byte { Red = 1, Blue = 2 }
            model Inner { 0: string note; 1: float score }
            model Ping { 0: int32 seq }
            union Signal { 1: Ping }
            model Outer {
              0: int32 id
              1: Color kind
              2: bytes blob
              3: Inner inner
              4: Signal signal
              5: list<int32> values
              6: bool armed
              7: uint32 flags (bitOffset=0, bitWidth=3)
              7: uint32 mode (bitOffset=3, bitWidth=5)
              8: int32 extra (when="armed == true")
              9: string tail (optional)
            }
        """)
        outer = next(m for m in doc["models"] if m.name == "Outer")
        self.assertEqual(doc["enums"][0].name, "Color")
        self.assertEqual(doc["unions"][0].name, "Signal")
        defined = define_model(outer)
        value = {
            "id": 3, "kind": 2, "blob": b"\x09\x08",
            "inner": {"note": "n", "score": 2.5},
            "signal": {"tag": 1, "value": {"seq": 5}},
            "values": [1, 2, 3], "armed": True, "flags": 5, "mode": 17, "extra": 33, "tail": "",
        }
        self.assertEqual(deserialize(defined, serialize(defined, value)), value)
        self.assertIn("[ScribeField(0)]", to_csharp(defined))
        self.assertIn('"Outer"', to_json_schema(defined))
        with self.assertRaises(ScribeFormatError):
            parse_idl("model Bad { 0: nosuchtype x }")
        with self.assertRaises(ScribeFormatError):
            parse_idl("model Bad { 0: int32 x (bogus=1) }")
        with self.assertRaises(ScribeFormatError):
            parse_idl("model Bad { 0: int32 x; 0: int32 y }")

    def test_tagged_preservation(self):
        data = write_tagged([(2, b"\x14"), (1, b"\x0a\x0b"), (9, b"\x5a")])
        fields = read_all_fields(data)
        self.assertEqual([f.tag for f in fields], [1, 2, 9])
        self.assertEqual(fields[0].payload, b"\x0a\x0b")
        rewritten = write_all_fields([
            ScribeTaggedField(1, b"\x0a\x0b"),
            ScribeTaggedField(2, b"\x15"),
            ScribeTaggedField(9, b"\x5a"),
        ])
        self.assertEqual(read_tagged(rewritten)[2], b"\x15")
        with self.assertRaises(ScribeFormatError):
            write_all_fields([ScribeTaggedField(2, b""), ScribeTaggedField(1, b"")])
        with self.assertRaises(ScribeFormatError):
            write_all_fields([ScribeTaggedField(0, b"")])
