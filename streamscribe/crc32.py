"""IEEE CRC-32 and CRC-32C (WIRE-SPEC section 11, ScribeCrc32Converter)."""


def _make_table(poly):
    table = []
    for n in range(256):
        c = n
        for _ in range(8):
            c = (poly ^ (c >> 1)) if (c & 1) else (c >> 1)
        table.append(c & 0xFFFFFFFF)
    return tuple(table)


_CRC_TABLE = _make_table(0xEDB88320)
_CRC32C_TABLE = _make_table(0x82F63B78)


def crc32(data):
    """IEEE CRC-32 of the given bytes, returned as an unsigned 32-bit number."""
    crc = 0xFFFFFFFF
    for b in bytes(data):
        crc = _CRC_TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


def crc32c(data):
    """CRC-32C (Castagnoli) of the given bytes — the ``Crc32C()`` stream extension in .NET."""
    crc = 0xFFFFFFFF
    for b in bytes(data):
        crc = _CRC32C_TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF


#: Alias for :func:`crc32c`.
crc32_castagnoli = crc32c
