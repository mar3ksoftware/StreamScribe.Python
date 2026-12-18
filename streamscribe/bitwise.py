"""Width-specific bitwise helpers — the Python analogue of .NET's
UInt8/Int8/UInt16/... BitwiseExtensions classes. Python has one integer
type, so each helper adapts to the value: values are treated as unsigned
with the natural width of the operation (32-bit for int-sized inputs in
the .NET classes' float-free siblings, 64-bit when a value with bits
above bit 31 is involved via the ``*64`` helpers in bitpack). Like the
TypeScript port, these validate only the bit position (the .NET classes
assert the rest in Debug builds only).

.NET's ClearFlag takes a ``ref`` parameter and mutates in place; Python
integers are immutable, so clear_flag returns the new value — assign the
result: ``value = clear_flag(value, flag)`` (same as the TS port).
"""

from .errors import ScribeFormatError


def _assert_position(position, bits):
    if not isinstance(position, int) or isinstance(position, bool) or position < 0 or position > bits - 1:
        raise ScribeFormatError(f"Bit position {position} is out of range (0..{bits - 1}).")


def _mask(amount, bits):
    return (1 << bits) - 1 if amount >= bits else (1 << amount) - 1


def clear_bit(value, position):
    """Returns ``value`` with the bit at ``position`` cleared."""
    _assert_position(position, 32 if value.bit_length() <= 32 and value >= 0 else 64)
    return value & ~(1 << position)


def set_bit(value, position):
    """Returns ``value`` with the bit at ``position`` set."""
    _assert_position(position, 32 if value.bit_length() <= 32 and value >= 0 else 64)
    return value | (1 << position)


def is_bit_set(value, position):
    """True when the bit at ``position`` is set in ``value``."""
    _assert_position(position, 32 if value.bit_length() <= 32 and value >= 0 else 64)
    return (value & (1 << position)) != 0


def extract_value(value, position, amount):
    """Extracts ``amount`` bits starting at ``position``, right-aligned."""
    _assert_position(position, 32 if value.bit_length() <= 32 and value >= 0 else 64)
    return (value >> position) & _mask(amount, 64)


def insert_value(value, position, field):
    """Inserts ``field`` at ``position`` (bits outside the field are preserved)."""
    _assert_position(position, 32 if value.bit_length() <= 32 and value >= 0 else 64)
    return value | (field << position)


def has_flag(value, flag):
    """True when every flag bit in ``flag`` is set in ``value``."""
    return (value & flag) == flag


def set_flag(value, flag):
    """Returns ``value`` with all bits of ``flag`` set."""
    return value | flag


def clear_flag(value, flag):
    """Returns ``value`` with all bits of ``flag`` cleared (assign the result; Python ints are immutable)."""
    return value & ~flag


def has_no_flag(value, flag):
    """True when no flag bit in ``flag`` is set in ``value`` (convenience inverse of has_flag)."""
    return (value & flag) == 0
