"""Built-in member converters (WIRE-SPEC section 11)."""

from .crc32 import crc32
from .errors import ScribeFormatError
from .types import ScribeConverter, ConverterContext


class ScribeCrc32Converter(ScribeConverter):
    """Built-in converter: IEEE CRC32 of all preceding bytes, stored as uint32."""

    name = "StreamScribe.Serialization.ScribeCrc32Converter"

    def write(self, writer, value, ctx):
        """Write the CRC32 of all preceding bytes as a uint32."""
        writer.write_uint32(crc32(writer.bytes_so_far()), ctx.endian)

    def read(self, reader, ctx):
        """Verify the stored CRC32 against the preceding bytes and return it (raises `ScribeFormatError` on mismatch)."""
        computed = crc32(reader.bytes_so_far())  # preceding bytes only: before reading the stored value
        stored = reader.read_uint32(ctx.endian)
        if stored != computed:
            raise ScribeFormatError(f"CRC32 mismatch: stored {stored}, computed {computed}.")
        return stored


#: Default CRC32 converter instance.
crc32_converter = ScribeCrc32Converter()


# ---------------------------------------------------------------------------
# Named inline converter registry (mirrors ScribeConverters.Register in
# .NET): process-wide name -> converter, referenced from fields with
# `converter_name`. Names are case-sensitive; duplicates throw; there is no
# unregister. Registration must happen before the field is first used.
# ---------------------------------------------------------------------------

_named_converters = {}


def register_converter(name, converter, value_type=None):
    """Registers a converter under a process-wide name for use via
    ``converter_name`` on fields. ``value_type`` optionally pins the field type the
    converter handles (checked at resolve time, like the .NET generic Register)."""
    if not name or not str(name).strip():
        raise ScribeFormatError("Inline converter name must not be null, empty or whitespace.")
    if name in _named_converters:
        raise ScribeFormatError(
            f"Inline converter '{name}' is already registered. ScribeConverter names are process-wide; "
            "use a unique name (e.g. with a type prefix)."
        )
    _named_converters[name] = (converter, value_type)


def resolve_named_converter(name, field_type, label):
    """Resolves a registered named converter (used by the typed codec and inspect)."""
    entry = _named_converters.get(name)
    if entry is None:
        raise ScribeFormatError(
            f"Member '{label}' names unknown inline converter '{name}'. "
            "Register it with register_converter before serializing."
        )
    converter, value_type = entry
    if value_type is not None and field_type is not None and value_type != field_type:
        raise ScribeFormatError(
            f"Member '{label}' has type '{field_type}' but inline converter '{name}' "
            f"handles '{value_type}'. They must match exactly."
        )
    return converter
