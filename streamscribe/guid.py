"""Guids in .NET Guid.ToByteArray order (WIRE-SPEC section 2).

Python adaptation: values cross the API as ``uuid.UUID`` (whose
``bytes_le`` is exactly the .NET mixed-endian layout); the string-based
helpers mirror the TypeScript port.
"""

import re
import uuid

from .errors import ScribeFormatError

GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def guid_to_bytes(guid):
    """Parses a canonical Guid string ("xxxxxxxx-xxxx-...") into the 16 .NET wire bytes."""
    if isinstance(guid, uuid.UUID):
        return guid.bytes_le
    if not isinstance(guid, str) or not GUID_RE.match(guid):
        raise ScribeFormatError(f"Invalid Guid string: {guid}")
    return uuid.UUID(guid).bytes_le


def guid_from_bytes(data):
    """Formats 16 .NET wire bytes as a canonical lowercase Guid string."""
    if len(data) != 16:
        raise ScribeFormatError(f"Guid needs 16 bytes, got {len(data)}.")
    return str(uuid.UUID(bytes_le=bytes(data)))


def guid_to_uuid(guid):
    """Coerces a ``uuid.UUID`` or canonical string to ``uuid.UUID``."""
    if isinstance(guid, uuid.UUID):
        return guid
    return uuid.UUID(str(guid))
