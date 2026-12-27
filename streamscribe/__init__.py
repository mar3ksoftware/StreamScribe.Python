"""StreamScribe for Python: schema-driven binary serialization
byte-compatible with the .NET implementation (docs/WIRE-SPEC.md)."""

from .bitfields import read_bit_group, validate_bit_field, write_bit_group
from .bitpack import (
    get_bits,
    get_bits64,
    get_signed_bits,
    get_signed_bits64,
    mask_uint32,
    mask_uint64,
    pack_uint32,
    pack_uint64,
    set_bits,
    set_bits64,
    set_signed_bits,
    set_signed_bits64,
    unpack_uint32,
    unpack_uint64,
)
from .bitwise import (
    clear_bit,
    clear_flag,
    extract_value,
    has_flag,
    has_no_flag,
    insert_value,
    is_bit_set,
    set_bit,
    set_flag,
)
from .brotli import (
    BrotliCodec,
    brotli_available,
    brotli_converter,
    make_brotli_converter,
)
from .bytes import bytes_to_hex, hex_to_bytes
from .chunks import (
    MemoryChunk,
    generate_chunks,
    generate_chunks_async,
    generate_chunks_async_list,
)
from .converters import (
    ScribeCrc32Converter,
    crc32_converter,
    register_converter,
    resolve_named_converter,
)
from .crc32 import crc32, crc32c, crc32_castagnoli
from .dataclass_adapter import (
    define_union,
    deserialize_dataclass,
    dict_to_instance,
    scribe_field,
    scribe_model,
    serialize_dataclass,
)
from .pydantic_adapter import (
    deserialize_pydantic,
    scribe_pydantic_model,
    serialize_pydantic,
)
from .debug import ScribeInspectEntry, baselines_match, dump_baseline, inspect, inspect_entries, verify_baseline
from .decimal import decimal_from_bits, decimal_to_bits, decimal_to_string
from .errors import (
    DEFAULT_MAX_ARRAY_LENGTH,
    DEFAULT_MAX_DEPTH,
    ContextNullError,
    PointerOverflowError,
    ScribeFormatError,
    ScribeSerializationError,
    ScribeTruncatedInputError,
)
from .float16 import float16_from_bits, float16_to_bits
from .framing import (
    ScribeFrameInfo,
    ScribeFramingOptions,
    ScribeTaggedField,
    ScribeTaggedFieldInfo,
    TaggedOptions,
    compress_frame_payload,
    decompress_frame_payload,
    read_all_fields,
    read_message_async,
    read_message_frame_async,
    read_message_frames,
    read_message_frames_async,
    read_messages_async,
    read_tagged,
    scan_frames,
    scan_tagged_fields,
    write_all_fields,
    write_message_async,
    write_message_frame,
    write_message_frame_async,
    write_tagged,
)
from .guid import guid_from_bytes, guid_to_bytes, guid_to_uuid
from .idl import parse_idl
from .json import deserialize_json, serialize_json
from .layout import (
    ScribeHandshakeError,
    dump_layout,
    ensure_compatible,
    fingerprint,
    layout_hash,
)
from .lz4 import decode_lz4_block, encode_lz4_block, lz4_converter, make_lz4_converter
from .model import (
    define_model,
    deserialize,
    read_model,
    read_object,
    serialize,
    serialized_size,
    write_model,
    write_object,
)
from .options import ResolvedOptions, resolve_options
from .pointer import IInteractivePointer, InteractivePointer
from .primitives import ScribeDateTimeOffset, default_value_for
from .reader import WireReader
from .schema import to_csharp, to_dart, to_go, to_go_model, to_json_schema, to_kotlin, to_proto, to_python, to_python_model, to_rust, to_typescript, to_typescript_model
from .stream import (
    IImmutableStream,
    IMutableStream,
    IStreamBuilder,
    ImmutableStream,
    MutableStream,
    StreamBuilder,
    create_immutable_stream,
    create_mutable_stream,
    create_stream_builder,
)
from .text import decode_fixed_text, decode_text, encode_text
from .types import (
    HOST_ENDIAN,
    CodecContext,
    ScribeConverter,
    ConverterContext,
    EnumDef,
    FieldDef,
    ModelDef,
    ModelHooks,
    ScribeOptions,
    TypeOptions,
    UnionDef,
    UnionValue,
    host_endian,
    is_little_endian,
    resolve_endian,
    resolve_prefix,
)
from .unions import deserialize_union, serialize_union
from .writer import WireWriter

__version__ = "3.3.1"

__all__ = [
    # errors & options
    "DEFAULT_MAX_ARRAY_LENGTH", "DEFAULT_MAX_DEPTH",
    "ScribeFormatError", "ScribeSerializationError", "ScribeTruncatedInputError",
    "ContextNullError", "PointerOverflowError", "ScribeHandshakeError",
    "ScribeOptions", "ResolvedOptions", "resolve_options",
    # wire primitives
    "WireWriter", "WireReader",
    "hex_to_bytes", "bytes_to_hex",
    "encode_text", "decode_text", "decode_fixed_text",
    "crc32", "crc32c", "crc32_castagnoli",
    "float16_from_bits", "float16_to_bits",
    "decimal_from_bits", "decimal_to_bits", "decimal_to_string",
    "guid_to_bytes", "guid_from_bytes", "guid_to_uuid",
    "ScribeDateTimeOffset", "default_value_for",
    # models
    "ModelDef", "FieldDef", "TypeOptions", "EnumDef", "UnionDef", "UnionValue",
    "CodecContext", "ConverterContext", "ScribeConverter", "ModelHooks",
    "define_model", "serialize", "deserialize", "serialized_size",
    "write_model", "read_model", "write_object", "read_object",
    "serialize_union", "deserialize_union",
    "resolve_endian", "resolve_prefix", "is_little_endian",
    "HOST_ENDIAN", "host_endian",
    # dataclass adapter
    "scribe_model", "scribe_field", "define_union",
    "serialize_dataclass", "deserialize_dataclass", "dict_to_instance",
    # pydantic adapter
    "scribe_pydantic_model", "serialize_pydantic", "deserialize_pydantic",
    # layout / schema / debug
    "layout_hash", "fingerprint", "ensure_compatible", "dump_layout",
    "to_json_schema", "to_typescript", "to_python", "to_go", "to_go_model", "to_rust", "to_dart", "to_kotlin", "to_csharp", "to_proto", "to_typescript_model", "to_python_model",
    "dump_baseline", "verify_baseline", "baselines_match", "inspect",
    "inspect_entries", "ScribeInspectEntry",
    # converters
    "crc32_converter", "ScribeCrc32Converter",
    "lz4_converter", "make_lz4_converter", "decode_lz4_block", "encode_lz4_block",
    "brotli_converter", "make_brotli_converter", "BrotliCodec", "brotli_available",
    "register_converter", "resolve_named_converter",
    # streams
    "MutableStream", "ImmutableStream", "StreamBuilder",
    "IMutableStream", "IImmutableStream", "IStreamBuilder",
    "create_mutable_stream", "create_immutable_stream", "create_stream_builder",
    # framing
    "ScribeFramingOptions", "TaggedOptions", "ScribeFrameInfo", "ScribeTaggedFieldInfo",
    "scan_frames", "scan_tagged_fields",
    "write_message_frame", "read_message_frames",
    "write_tagged", "read_tagged",
    "ScribeTaggedField", "read_all_fields", "write_all_fields",
    "compress_frame_payload", "decompress_frame_payload",
    # json / idl
    "serialize_json", "deserialize_json", "parse_idl",
    "write_message_frame_async", "write_message_async",
    "read_message_frame_async", "read_message_async",
    "read_message_frames_async", "read_messages_async",
    # chunks / pointer / bits
    "MemoryChunk", "generate_chunks", "generate_chunks_async", "generate_chunks_async_list",
    "InteractivePointer", "IInteractivePointer",
    "mask_uint32", "mask_uint64",
    "get_bits", "get_bits64", "set_bits", "set_bits64",
    "get_signed_bits", "get_signed_bits64", "set_signed_bits", "set_signed_bits64",
    "pack_uint32", "pack_uint64", "unpack_uint32", "unpack_uint64",
    "clear_bit", "set_bit", "is_bit_set", "extract_value", "insert_value",
    "has_flag", "set_flag", "clear_flag", "has_no_flag",
    # bitfield internals (parity surface)
    "write_bit_group", "read_bit_group", "validate_bit_field",
]
