"""Brotli member converter (WIRE-SPEC section 11), mirroring
ScribeBrotliConverter in .NET: VarUInt32 compressed length + raw Brotli
stream (no original-length prefix). Both lengths are capped at
max_array_length (default 1,000,000).

Compression itself is delegated to a synchronous codec: the optional
``brotli`` PyPI package is used automatically when installed; otherwise
pass a codec to make_brotli_converter. Compressed bytes need only be
decodable by any Brotli decoder — .NET-produced streams decode here and
vice versa."""

from .errors import ScribeFormatError
from .types import ScribeConverter


class BrotliCodec:
    """Synchronous Brotli codec (e.g. backed by the ``brotli`` package).

    ``decompress`` must throw when the output would exceed max_output_length bytes.
    """

    def compress(self, data):  # pragma: no cover - interface
        """Compress the data and return the Brotli bytes."""
        raise NotImplementedError

    def decompress(self, data, max_output_length):  # pragma: no cover - interface
        """Decompress the data, raising when the output would exceed `max_output_length` bytes."""
        raise NotImplementedError


class _PackageBrotliCodec(BrotliCodec):
    def __init__(self, module):
        self._module = module

    def compress(self, data):
        """Compress the data and return the Brotli bytes."""
        return self._module.compress(bytes(data))

    def decompress(self, data, max_output_length):
        """Decompress the data, raising when the output would exceed `max_output_length` bytes."""
        out = self._module.decompress(bytes(data))
        if len(out) > max_output_length:
            raise ScribeFormatError(
                f"Decompressed payload exceeds the maximum of {max_output_length} bytes."
            )
        return out


_cached_codec = None
_codec_resolved = False


def _load_package_codec():
    global _cached_codec, _codec_resolved
    if _codec_resolved:
        return _cached_codec
    _codec_resolved = True
    try:
        import brotli as _brotli_module
    except Exception:
        _cached_codec = None
        return None
    _cached_codec = _PackageBrotliCodec(_brotli_module)
    return _cached_codec


def _default_codec():
    codec = _load_package_codec()
    if codec is None:
        raise ScribeFormatError(
            "Brotli codec unavailable in this runtime (the 'brotli' package is not installed). "
            "Install it with `pip install brotli`, or pass a codec to "
            "make_brotli_converter(max_array_length, codec)."
        )
    return codec


class _BrotliConverter(ScribeConverter):
    name = "StreamScribe.Serialization.ScribeBrotliConverter"

    def __init__(self, max_array_length=1_000_000, codec=None):
        self._max = max_array_length
        self._codec = codec

    def _resolve(self):
        return self._codec if self._codec is not None else _default_codec()

    def write(self, writer, value, ctx=None):
        """Compress the payload and write its VarUInt32 length followed by the compressed bytes."""
        if value is None:
            payload = b""
        elif isinstance(value, (bytes, bytearray, memoryview)):
            payload = bytes(value)
        else:
            payload = bytes(value)
        compressed = self._resolve().compress(payload)
        writer.write_var_uint32(len(compressed))
        if compressed:
            writer.write_bytes(compressed)

    def read(self, reader, ctx=None):
        """Read, cap-check and decompress one Brotli payload."""
        length = reader.read_var_uint32()
        if length > self._max:
            raise ScribeFormatError(
                f"Compressed payload declares {length} bytes, which exceeds the maximum of {self._max}."
            )
        compressed = reader.read_bytes_exact(length)
        try:
            out = self._resolve().decompress(compressed, self._max + 1)
        except ScribeFormatError:
            raise
        except Exception as err:
            raise ScribeFormatError(f"Brotli decompression failed: {err}") from err
        if len(out) > self._max:
            raise ScribeFormatError(f"Decompressed payload exceeds the maximum of {self._max} bytes.")
        return bytes(out)


def make_brotli_converter(max_array_length=1_000_000, codec=None):
    """The ScribeBrotliConverter field converter for ``bytes`` members: VarUInt32
    compressed length, then the raw Brotli stream. Lengths are capped at
    ``max_array_length`` (default 1,000,000). ``codec`` defaults to the
    ``brotli`` package where installed; pass one explicitly otherwise."""
    return _BrotliConverter(max_array_length, codec)


#: Default Brotli converter instance (package-backed where available, 1,000,000 caps).
brotli_converter = make_brotli_converter()


def brotli_available():
    """True when a default Brotli codec (the ``brotli`` package) is importable."""
    return _load_package_codec() is not None
