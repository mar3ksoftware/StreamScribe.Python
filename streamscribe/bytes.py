"""Hex <-> bytes helpers."""

import re

from .errors import ScribeFormatError

_HEX_CLEAN = re.compile(r"[\s:_-]")
_HEX_VALID = re.compile(r"[^0-9a-fA-F]")


def hex_to_bytes(hex_text):
    """Decodes a hex string (with or without 0x prefix / separators) to bytes."""
    clean = _HEX_CLEAN.sub("", hex_text.replace("0x", "", 1).replace("0X", "", 1) if "0x" in hex_text.lower()[:2] else hex_text)
    # The TypeScript implementation removes a single leading 0x (case-insensitive)
    # and then all whitespace/:/_/ separators.
    if len(clean) % 2 != 0 or _HEX_VALID.search(clean):
        raise ScribeFormatError(f"Invalid hex string: {hex_text[:40]}")
    return bytes(int(clean[i:i + 2], 16) for i in range(0, len(clean), 2))


def bytes_to_hex(data):
    """Encodes bytes as lowercase hex."""
    return bytes(data).hex()
