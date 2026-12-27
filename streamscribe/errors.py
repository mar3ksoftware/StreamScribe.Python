"""Error types and shared safety limits for the StreamScribe Python port.

Mirrors ScribeSerializerOptions defaults and the .NET exception split
(ScribeSerializationException / EndOfStreamException / FormatException).
"""

#: Default cap for a single prefixed read (ScribeSerializerOptions.MaxArrayLength).
DEFAULT_MAX_ARRAY_LENGTH = 1_000_000

#: Default maximum nested-model depth (ScribeSerializerOptions.MaxDepth).
DEFAULT_MAX_DEPTH = 64


class ScribeFormatError(Exception):
    """Malformed wire data or an invalid model/value (FormatException in .NET)."""


class ScribeTruncatedInputError(Exception):
    """Input ended before the value was complete (EndOfStreamException in .NET)."""


#: Alias under the .NET exception name (ScribeSerializationException is the same class).
ScribeSerializationError = ScribeFormatError


class ContextNullError(ScribeFormatError):
    """A required stream context was not provided (ContextNullException in .NET,
    e.g. ``StreamBuilder.build_immutable_stream()`` with no context)."""

    def __init__(self, message="The stream context is null."):
        super().__init__(message)


class PointerOverflowError(ScribeFormatError):
    """A cursor move would leave the stream bounds (PointerOverflowException in .NET)."""
