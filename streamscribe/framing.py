"""Message framing and tagged envelopes (WIRE-SPEC section 14): by default
4-byte little-endian length-prefixed frames (configurable to 1- or 2-byte
prefixes via ScribeFramingOptions), and strictly-increasing
tag + length + payload envelopes for independently versioned fields."""

import inspect as _inspect

from .errors import DEFAULT_MAX_ARRAY_LENGTH, ScribeFormatError, ScribeTruncatedInputError
from .lz4 import decode_lz4_block, encode_lz4_block
from .model import _options_max_length, deserialize, serialize
from .reader import WireReader
from .writer import WireWriter


class ScribeFramingOptions:
    """Options for message framing: the width and byte order of the
    payload-length prefix preceding each frame.

    - length_prefix: 'u8' (max 255 bytes), 'u16' (max 65,535) or 'u32'
      (default). The defaults ('u32' little-endian) produce frames
      byte-identical to earlier releases; narrower widths embed frames in
      byte-oriented transports whose length fields are 1 or 2 bytes. Writers
      raise ScribeFormatError when a payload exceeds the prefix maximum.
    - endian: 'little' (default) or 'big'; applies to 'u16'/'u32' prefixes.
    - compression: 'none' (default, payloads verbatim) or 'lz4': each payload
      is wrapped as VarUInt32 original length + VarUInt32 compressed length +
      LZ4 block before framing (mirrors the .NET ``Compression = Lz4`` shape;
      the frame length prefix then covers the compressed bytes).

    ``ScribeFramingOptions`` instances, plain dicts with ``length_prefix`` /
    ``lengthPrefix`` and ``endian`` keys, and ``None`` (the defaults) are all
    accepted wherever framing options are taken.
    """

    def __init__(self, length_prefix="u32", endian="little", compression="none"):
        self.length_prefix = length_prefix
        self.endian = endian
        self.compression = compression


def _resolve_framing(framing):
    """Returns (prefix, endian, header_size, max_payload, compression) or raises ScribeFormatError."""
    if framing is None:
        return ("u32", "little", 4, 0xFFFFFFFF, "none")
    if isinstance(framing, dict):
        prefix = framing.get("length_prefix", framing.get("lengthPrefix", "u32"))
        endian = framing.get("endian", "little")
        compression = framing.get("compression", "none")
    else:
        prefix = getattr(framing, "length_prefix", "u32")
        endian = getattr(framing, "endian", "little")
        compression = getattr(framing, "compression", "none")
    if prefix not in ("u8", "u16", "u32"):
        raise ScribeFormatError(f"Unknown frame length prefix {prefix!r}; expected 'u8', 'u16' or 'u32'.")
    if endian not in ("little", "big"):
        raise ScribeFormatError(f"Unknown frame length endian {endian!r}; expected 'little' or 'big'.")
    if compression not in ("none", "lz4"):
        raise ScribeFormatError(f"Unknown frame compression {compression!r}; expected 'none' or 'lz4'.")
    header_size = 1 if prefix == "u8" else 2 if prefix == "u16" else 4
    max_payload = 0xFF if prefix == "u8" else 0xFFFF if prefix == "u16" else 0xFFFFFFFF
    return (prefix, endian, header_size, max_payload, compression)


def _framing_compression(framing):
    """Returns 'none' or 'lz4' for the given framing options (dict or object)."""
    if framing is None:
        return "none"
    if isinstance(framing, dict):
        compression = framing.get("compression", "none")
    else:
        compression = getattr(framing, "compression", "none")
    if compression not in ("none", "lz4"):
        raise ScribeFormatError(f"Unknown frame compression {compression!r}; expected 'none' or 'lz4'.")
    return compression


def compress_frame_payload(payload, max_length=DEFAULT_MAX_ARRAY_LENGTH):
    """Wraps a frame payload for LZ4 compression framing: VarUInt32 original
    length + VarUInt32 compressed length + raw LZ4 block; an empty payload is
    two zero prefixes. The original length is capped at ``max_length`` (the
    MaxArrayLength cap), mirroring the .NET ``CompressFramePayload``."""
    payload = bytes(payload)
    if len(payload) > max_length:
        raise ScribeFormatError(
            f"Frame payload of {len(payload)} byte(s) exceeds the maximum of {max_length} "
            f"(MaxArrayLength) and cannot be LZ4-compressed."
        )
    writer = WireWriter()
    if len(payload) == 0:
        writer.write_var_uint32(0)
        writer.write_var_uint32(0)
        return writer.to_bytes()
    compressed = encode_lz4_block(payload)
    writer.write_var_uint32(len(payload))
    writer.write_var_uint32(len(compressed))
    writer.write_bytes(compressed)
    return writer.to_bytes()


def decompress_frame_payload(payload, max_length=DEFAULT_MAX_ARRAY_LENGTH):
    """Reverses :func:`compress_frame_payload`: reads the two VarUInt32
    lengths (each capped at ``max_length``), decodes the block, and rejects
    trailing bytes after the compressed block."""
    reader = WireReader(bytes(payload), max_length)
    original_length = reader.read_var_uint32()
    compressed_length = reader.read_var_uint32()
    if original_length > max_length:
        raise ScribeFormatError(
            f"Compressed frame declares an original length of {original_length} byte(s), "
            f"which exceeds the maximum of {max_length} (MaxArrayLength)."
        )
    if compressed_length > max_length:
        raise ScribeFormatError(
            f"Compressed frame declares a compressed length of {compressed_length} byte(s), "
            f"which exceeds the maximum of {max_length} (MaxArrayLength)."
        )
    if original_length == 0 and compressed_length == 0:
        if not reader.at_end:
            raise ScribeFormatError("Compressed frame has trailing bytes after the LZ4 block.")
        return b""
    compressed = reader.read_bytes_exact(compressed_length)
    if not reader.at_end:
        raise ScribeFormatError("Compressed frame has trailing bytes after the LZ4 block.")
    return decode_lz4_block(compressed, original_length, max_length)


def _check_frame_payload_length(length, resolved):
    prefix, max_payload = resolved[0], resolved[3]
    if length > max_payload:
        raise ScribeFormatError(
            f"Frame payload is {length} bytes, which exceeds the maximum of {max_payload} bytes "
            f"for a {prefix} length prefix. Use a wider length_prefix (ScribeFramingOptions)."
        )


def _write_frame_length(writer, length, resolved):
    prefix, endian = resolved[0], resolved[1]
    if prefix == "u8":
        writer.write_uint8(length)
    elif prefix == "u16":
        writer.write_uint16(length, endian)
    else:
        writer.write_uint32(length, endian)


def _read_frame_length(reader, resolved):
    prefix, endian = resolved[0], resolved[1]
    if prefix == "u8":
        return reader.read_uint8()
    if prefix == "u16":
        return reader.read_uint16(endian)
    return reader.read_uint32(endian)


def write_message_frame(writer, payload, framing=None):
    """Writes one frame: payload-length prefix (UInt32LE by default) + payload.
    ``framing`` is a ScribeFramingOptions or equivalent dict (see ScribeFramingOptions).
    With ``compression='lz4'`` the payload is LZ4-wrapped first."""
    resolved = _resolve_framing(framing)
    effective = compress_frame_payload(payload) if _framing_compression(framing) == "lz4" else bytes(payload)
    _check_frame_payload_length(len(effective), resolved)
    _write_frame_length(writer, len(effective), resolved)
    writer.write_bytes(effective)


def read_message_frames(data, options=None, framing=None):
    """Reads all frames until a clean end of input. Frame lengths are capped at
    max_array_length (default 1,000,000); truncated headers/payloads throw.
    ``framing`` selects the length-prefix width/byte order (default UInt32LE)
    and optional 'lz4' compression."""
    resolved = _resolve_framing(framing)
    max_length = _options_max_length(options)
    reader = WireReader(data, max_length)
    frames = []
    while not reader.at_end:
        length = reader.check_length(_read_frame_length(reader, resolved))
        raw = reader.read_bytes_exact(length)
        frames.append(decompress_frame_payload(raw, max_length) if _framing_compression(framing) == "lz4" else raw)
    return frames


class ScribeFrameInfo:
    """One frame found by ``scan_frames``: where a length-prefixed frame
    starts in the scanned buffer, what its header declares, and whether the
    buffer actually contains the whole frame.

    Diagnostic counterpart of ``read_message_frames``: scanning never throws
    on malformed input, applies no length cap, and stops after the first
    truncated frame (always the last entry). An empty buffer yields an
    empty list.
    """

    def __init__(self, index, offset, header_length, declared_length, is_truncated):
        self.index = index
        self.offset = offset
        self.header_length = header_length
        self.declared_length = declared_length
        self.is_truncated = is_truncated

    @property
    def payload_offset(self):
        """Byte offset where this frame's payload starts."""
        return self.offset + self.header_length

    @property
    def total_length(self):
        """Header plus declared payload; for truncated frames, what the header promised."""
        return self.header_length + self.declared_length

    def __repr__(self):
        return (
            f"ScribeFrameInfo(index={self.index}, offset={self.offset}, header_length={self.header_length}, "
            f"declared_length={self.declared_length}, is_truncated={self.is_truncated})"
        )


def scan_frames(data, framing=None):
    """Scans concatenated length-prefixed frames without decoding payloads.

    Returns a list of ``ScribeFrameInfo`` (see the class docstring); ``framing``
    selects the length-prefix width/byte order (default 4-byte
    little-endian). With ``compression='lz4'`` the declared lengths and
    payload slices are the compressed on-wire bytes. Never throws on
    malformed input.
    """
    resolved = _resolve_framing(framing)
    prefix, endian, header_size = resolved[0], resolved[1], resolved[2]
    data = bytes(data)
    out = []
    offset = 0
    while offset < len(data):
        remaining = len(data) - offset
        if remaining < header_size:
            out.append(ScribeFrameInfo(len(out), offset, remaining, 0, True))
            break
        declared = int.from_bytes(data[offset:offset + header_size], "little" if endian == "little" else "big")
        if declared > remaining - header_size:
            out.append(ScribeFrameInfo(len(out), offset, header_size, declared, True))
            break
        out.append(ScribeFrameInfo(len(out), offset, header_size, declared, False))
        offset += header_size + declared
    return out


class TaggedOptions:
    """Options for tagged envelopes.

    - known_tags: tags that are known (returned); unknown tags are validated
      and skipped. Omit = return all.
    - reserved_tags: retired tags; writers refuse them, readers skip them
      like unknown entries.
    - max_message_length: whole-message cap (bytes). Readers enforce it when supplied.
    """

    def __init__(self, known_tags=None, reserved_tags=None, max_message_length=None):
        self.known_tags = known_tags
        self.reserved_tags = reserved_tags
        self.max_message_length = max_message_length


def write_tagged(entries, options=None, **kwargs):
    """Writes a tagged envelope: entries of UInt32LE tag + UInt32LE length +
    payload, sorted by strictly increasing tag. Tag 0 is reserved.

    ``entries`` is an iterable of ``(tag, payload_bytes)`` pairs. Options may
    be passed as a ``TaggedOptions`` or as keywords (``reserved_tags=…``,
    ``max_message_length=…``)."""
    if kwargs:
        options = TaggedOptions(
            reserved_tags=kwargs.get("reserved_tags"),
            max_message_length=kwargs.get("max_message_length"),
        )
    reserved = set(options.reserved_tags or []) if options is not None else set()
    max_len = options.max_message_length if options is not None else None
    lst = sorted(entries, key=lambda e: e[0])
    writer = WireWriter()
    prev = 0
    for tag, payload in lst:
        if not isinstance(tag, int) or isinstance(tag, bool) or tag <= 0:
            raise ScribeFormatError(f"Tagged envelope tag must be a positive integer, got {tag}.")
        if tag in reserved:
            raise ScribeFormatError(f"Tagged envelope tag {tag} is reserved (retired) and cannot be written.")
        if tag <= prev:
            raise ScribeFormatError(
                f"Tagged envelope tags must be strictly increasing (tag {tag} after {prev})."
            )
        prev = tag
        writer.write_uint32(tag, "little")
        writer.write_uint32(len(payload), "little")
        writer.write_bytes(payload)
    data = writer.to_bytes()
    if max_len is not None and len(data) > max_len:
        raise ScribeFormatError(
            f"Tagged envelope of {len(data)} byte(s) exceeds the maximum message length {max_len}."
        )
    return data


def read_tagged(data, options=None, **kwargs):
    """Reads a tagged envelope into a dict of tag -> payload (copies). Known tags
    are returned (all tags when ``known_tags`` is omitted); unknown and reserved
    entries are validated and skipped. Truncated input throws. Options may be
    passed as a ``TaggedOptions`` or as keywords (``known_tags=…``,
    ``reserved_tags=…``, ``max_message_length=…``)."""
    if kwargs:
        options = TaggedOptions(
            known_tags=kwargs.get("known_tags"),
            reserved_tags=kwargs.get("reserved_tags"),
            max_message_length=kwargs.get("max_message_length"),
        )
    data = bytes(data)
    if options is not None and options.max_message_length is not None and len(data) > options.max_message_length:
        raise ScribeFormatError(
            f"Tagged envelope of {len(data)} byte(s) exceeds the maximum message length {options.max_message_length}."
        )
    known = None if (options is None or options.known_tags is None) else set(options.known_tags)
    reserved = set(options.reserved_tags or []) if options is not None else set()
    if known is not None:
        for tag in known:
            if tag in reserved:
                raise ScribeFormatError(f"Tagged envelope tag {tag} is both known and reserved.")
    reader = WireReader(data)
    out = {}
    prev = 0
    while not reader.at_end:
        tag = reader.read_uint32("little")
        length = reader.read_uint32("little")
        if tag == 0:
            raise ScribeFormatError("Tagged envelope tag 0 is reserved.")
        if tag <= prev:
            raise ScribeFormatError(
                f"Tagged envelope tags must be strictly increasing (tag {tag} after {prev})."
            )
        prev = tag
        payload = reader.read_bytes_exact(length)
        if tag in reserved:
            continue
        if known is None or tag in known:
            out[tag] = payload
    return out


class ScribeTaggedField:
    """One tagged field with its payload copied out of the message: the
    building block for preserving unknown fields across a
    decode/rewrite round-trip (the .NET ``ScribeTaggedField`` analogue).

    - tag: positive, strictly increasing tag (tag 0 is reserved).
    - payload: payload bytes copied from the message.
    """

    def __init__(self, tag, payload):
        self.tag = tag
        self.payload = bytes(payload)

    def __repr__(self):
        return f"ScribeTaggedField(tag={self.tag}, payload={self.payload!r})"

    def __eq__(self, other):
        return isinstance(other, ScribeTaggedField) and self.tag == other.tag and self.payload == other.payload


def _tagged_options(options, kwargs, fields):
    if kwargs:
        return TaggedOptions(**{name: kwargs.get(name) for name in fields})
    return options


def read_all_fields(data, options=None, **kwargs):
    """Reads every field of a tagged message in wire order, including tags
    this peer does not understand, as a list of :class:`ScribeTaggedField`.
    Validation mirrors :func:`read_tagged`: strictly increasing positive
    tags and truncation throw. Options may be a ``TaggedOptions`` or
    keywords (``max_message_length=…``)."""
    options = _tagged_options(options, kwargs, ("known_tags", "reserved_tags", "max_message_length"))
    data = bytes(data)
    if options is not None and options.max_message_length is not None and len(data) > options.max_message_length:
        raise ScribeFormatError(
            f"Tagged envelope of {len(data)} byte(s) exceeds the maximum message length {options.max_message_length}."
        )
    reader = WireReader(data)
    out = []
    prev = 0
    while not reader.at_end:
        tag = reader.read_uint32("little")
        length = reader.read_uint32("little")
        if tag == 0:
            raise ScribeFormatError("Tagged envelope tag 0 is reserved.")
        if tag <= prev:
            raise ScribeFormatError(
                f"Tagged envelope tags must be strictly increasing (tag {tag} after {prev})."
            )
        prev = tag
        out.append(ScribeTaggedField(tag, reader.read_bytes_exact(length)))
    return out


def write_all_fields(fields, options=None, **kwargs):
    """Writes tagged fields in the given order: unlike :func:`write_tagged`
    (which sorts entries), the list is emitted exactly as provided after
    validating strictly increasing positive tags, so unknown fields survive
    a decode/modify/rewrite round-trip in their original positions. Tag
    zero and reserved tags are refused. Entries may be ``ScribeTaggedField``
    objects or ``(tag, payload)`` pairs. Options may be a ``TaggedOptions``
    or keywords (``reserved_tags=…``, ``max_message_length=…``)."""
    options = _tagged_options(options, kwargs, ("known_tags", "reserved_tags", "max_message_length"))
    reserved = set(options.reserved_tags or []) if options is not None else set()
    max_len = options.max_message_length if options is not None else None
    writer = WireWriter()
    prev = 0
    for entry in fields:
        if isinstance(entry, ScribeTaggedField):
            tag, payload = entry.tag, entry.payload
        else:
            tag, payload = entry
        if not isinstance(tag, int) or isinstance(tag, bool) or tag <= 0:
            raise ScribeFormatError(f"Tagged envelope tag must be a positive integer, got {tag}.")
        if tag in reserved:
            raise ScribeFormatError(f"Tagged envelope tag {tag} is reserved (retired) and cannot be written.")
        if tag <= prev:
            raise ScribeFormatError(
                f"Tagged envelope tags must be strictly increasing (tag {tag} after {prev})."
            )
        prev = tag
        writer.write_uint32(tag, "little")
        writer.write_uint32(len(payload), "little")
        writer.write_bytes(payload)
    data = writer.to_bytes()
    if max_len is not None and len(data) > max_len:
        raise ScribeFormatError(
            f"Tagged envelope of {len(data)} byte(s) exceeds the maximum message length {max_len}."
        )
    return data


class ScribeTaggedFieldInfo:
    """One tagged field found by ``scan_tagged_fields``: where the field
    starts in the message, its tag, what its header declares, and whether
    the message actually contains the whole field.

    Diagnostic counterpart of ``read_tagged``: scanning never throws on
    malformed input and stops after the first truncated or out-of-order
    field (always the last entry). An empty message yields an empty list.
    """

    def __init__(self, index, tag, offset, header_length, declared_length, is_truncated, is_out_of_order):
        self.index = index
        self.tag = tag
        self.offset = offset
        self.header_length = header_length
        self.declared_length = declared_length
        self.is_truncated = is_truncated
        self.is_out_of_order = is_out_of_order

    @property
    def payload_offset(self):
        """Byte offset where this field's payload starts."""
        return self.offset + self.header_length

    def __repr__(self):
        return (
            f"ScribeTaggedFieldInfo(index={self.index}, tag={self.tag}, offset={self.offset}, "
            f"header_length={self.header_length}, declared_length={self.declared_length}, "
            f"is_truncated={self.is_truncated}, is_out_of_order={self.is_out_of_order})"
        )


def scan_tagged_fields(data):
    """Scans one tagged message and reports where each field starts.

    Returns a list of ``ScribeTaggedFieldInfo`` (see the class docstring). Never
    throws on malformed input.
    """
    data = bytes(data)
    out = []
    offset = 0
    prev = 0
    while offset < len(data):
        remaining = len(data) - offset
        if remaining < 8:
            out.append(ScribeTaggedFieldInfo(len(out), 0, offset, remaining, 0, True, False))
            break
        tag = int.from_bytes(data[offset:offset + 4], "little")
        length = int.from_bytes(data[offset + 4:offset + 8], "little")
        if tag <= prev:
            out.append(ScribeTaggedFieldInfo(len(out), tag, offset, 8, length, False, True))
            break
        if length > remaining - 8:
            out.append(ScribeTaggedFieldInfo(len(out), tag, offset, 8, length, True, False))
            break
        out.append(ScribeTaggedFieldInfo(len(out), tag, offset, 8, length, False, False))
        offset += 8 + length
        prev = tag
    return out


# ---------------------------------------------------------------------------
# Async chunk framing (mirrors ScribeFraming's stream APIs in .NET): frames
# are pulled from any async (or sync) iterable of bytes chunks — sockets,
# files, test generators — and pushed to a chunk sink. Single-frame reads
# consume the iterator they were given; use the generators for long-lived
# streams.
# ---------------------------------------------------------------------------


class _SyncToAsyncIterator:
    def __init__(self, sync_iterator):
        self._it = sync_iterator

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration

    async def aclose(self):
        """Close the wrapped sync iterator if it is closable."""
        close = getattr(self._it, "close", None)
        if close is not None:
            close()


def _to_async_iterator(source):
    if hasattr(source, "__aiter__"):
        return source.__aiter__()
    return _SyncToAsyncIterator(iter(source))


async def _maybe_await(value):
    if _inspect.isawaitable(value):
        return await value
    return value


class _ChunkReader:
    def __init__(self, iterator):
        self._it = iterator
        self._buf = b""
        self._pos = 0
        self._done = False

    @property
    def _buffered(self):
        return len(self._buf) - self._pos

    async def _fill_until(self, count):
        while self._buffered < count and not self._done:
            try:
                value = await self._it.__anext__()
            except StopAsyncIteration:
                self._done = True
                break
            if len(value) == 0:
                continue
            self._buf = self._buf[self._pos:] + bytes(value)
            self._pos = 0
        return self._buffered >= count

    async def _read_exact(self, count, what):
        if not await self._fill_until(count):
            raise ScribeTruncatedInputError(
                f"Truncated input: {what} ends after {self._buffered} of {count} byte(s)."
            )
        out = self._buf[self._pos:self._pos + count]
        self._pos += count
        if self._pos == len(self._buf):
            self._buf = b""
            self._pos = 0
        return out

    async def read_frame(self, max_length, resolved):
        """Reads one frame, or None on clean end of input at a frame boundary."""
        header_size = resolved[2]
        if not await self._fill_until(header_size):
            if self._buffered == 0:
                return None
            raise ScribeTruncatedInputError(
                f"Truncated input: frame header ends after {self._buffered} byte(s)."
            )
        header = await self._read_exact(header_size, "frame header")
        length = int.from_bytes(header, resolved[1])
        if length > max_length:
            raise ScribeFormatError(f"Length {length} exceeds the maximum of {max_length} (MaxArrayLength).")
        raw = await self._read_exact(length, "frame payload")
        if len(resolved) > 4 and resolved[4] == "lz4":
            return decompress_frame_payload(raw, max_length)
        return raw

    async def close(self):
        """Close the underlying chunk iterator if it is closable."""
        aclose = getattr(self._it, "aclose", None)
        if aclose is not None:
            await _maybe_await(aclose())
            return
        close = getattr(self._it, "close", None)
        if close is not None:
            await _maybe_await(close())


async def write_message_frame_async(sink, payload, framing=None):
    """Writes one length-prefixed frame (payload bytes) to a chunk sink.
    The sink may be a plain callable or a coroutine function."""
    writer = WireWriter()
    write_message_frame(writer, payload, framing)
    await _maybe_await(sink(writer.to_bytes()))


async def write_message_async(sink, model, value, options=None, framing=None):
    """Serializes a model and writes it as one length-prefixed frame (ScribeFraming.WriteMessageAsync)."""
    await write_message_frame_async(sink, serialize(model, value, options), framing)


async def read_message_frame_async(source, options=None, framing=None):
    """Reads exactly one frame from a chunk source. Throws ScribeTruncatedInputError on clean EOF or truncation."""
    reader = _ChunkReader(_to_async_iterator(source))
    try:
        frame = await reader.read_frame(_options_max_length(options), _resolve_framing(framing))
        if frame is None:
            raise ScribeTruncatedInputError("Truncated input: stream ended before a frame header.")
        return frame
    finally:
        await reader.close()


async def read_message_async(source, model, options=None, framing=None):
    """Reads the first frame from a chunk source and deserializes it as a model (ScribeFraming.ReadMessageAsync)."""
    payload = await read_message_frame_async(source, options, framing)
    return deserialize(model, payload, options)


async def read_message_frames_async(source, options=None, framing=None):
    """Yields frames from a chunk source until a clean end of input (ScribeFraming.ReadMessagesAsync over payloads)."""
    reader = _ChunkReader(_to_async_iterator(source))
    resolved = _resolve_framing(framing)
    try:
        while True:
            frame = await reader.read_frame(_options_max_length(options), resolved)
            if frame is None:
                return
            yield frame
    finally:
        await reader.close()


async def read_messages_async(source, model, options=None, framing=None):
    """Yields deserialized models from a chunk source until a clean end of input (ScribeFraming.ReadMessagesAsync)."""
    async for payload in read_message_frames_async(source, options, framing):
        yield deserialize(model, payload, options)
