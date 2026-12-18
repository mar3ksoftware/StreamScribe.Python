"""Runtime option resolution (mirrors ScribeSerializerOptions defaults)."""

from dataclasses import dataclass

from .errors import DEFAULT_MAX_ARRAY_LENGTH, DEFAULT_MAX_DEPTH
from .types import ScribeOptions


@dataclass
class ResolvedOptions:
    """Effective serializer limits with the .NET defaults applied."""
    max_array_length: int = DEFAULT_MAX_ARRAY_LENGTH
    max_depth: int = DEFAULT_MAX_DEPTH


def resolve_options(options=None):
    """Applies defaults: max_array_length 1,000,000 and max_depth 64 (as in .NET).

    Accepts a ``ScribeOptions``, a dict with ``maxArrayLength``/``max_array_length``
    and ``maxDepth``/``max_depth`` keys, or ``None``.
    """
    if options is None:
        return ResolvedOptions()
    if isinstance(options, ResolvedOptions):
        return options
    if isinstance(options, ScribeOptions):
        return ResolvedOptions(
            max_array_length=(
                options.max_array_length if options.max_array_length is not None else DEFAULT_MAX_ARRAY_LENGTH
            ),
            max_depth=options.max_depth if options.max_depth is not None else DEFAULT_MAX_DEPTH,
        )
    if isinstance(options, dict):
        max_len = options.get("max_array_length", options.get("maxArrayLength"))
        max_depth = options.get("max_depth", options.get("maxDepth"))
        return ResolvedOptions(
            max_array_length=DEFAULT_MAX_ARRAY_LENGTH if max_len is None else int(max_len),
            max_depth=DEFAULT_MAX_DEPTH if max_depth is None else int(max_depth),
        )
    # Attribute-style options object.
    max_len = getattr(options, "max_array_length", None)
    if max_len is None:
        max_len = getattr(options, "maxArrayLength", None)
    max_depth = getattr(options, "max_depth", None)
    if max_depth is None:
        max_depth = getattr(options, "maxDepth", None)
    return ResolvedOptions(
        max_array_length=DEFAULT_MAX_ARRAY_LENGTH if max_len is None else int(max_len),
        max_depth=DEFAULT_MAX_DEPTH if max_depth is None else int(max_depth),
    )
