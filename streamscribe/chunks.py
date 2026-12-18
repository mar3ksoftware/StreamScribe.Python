"""MemoryPartitioner: split a byte buffer into fixed-size chunks — the
Python analogue of .NET's MemoryChunk / MemoryPartitioner. Sync chunks are
slices of the source bytes. The async streaming variant copies each full
chunk, exactly like its .NET twin, because its source is a stream of
individual bytes."""

from dataclasses import dataclass

from .errors import ScribeFormatError


@dataclass
class MemoryChunk:
    """One chunk of a partitioned buffer: the bytes plus their starting offset."""

    data: bytes
    position: int


def _check_chunk_size(chunk_size):
    if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or chunk_size <= 0:
        raise ScribeFormatError("Chunk size must be > 0.")


def generate_chunks(chunk_size, data):
    """Splits ``data`` into chunks of ``chunk_size`` bytes (the last may be shorter).
    Returns a generator of :class:`MemoryChunk`."""
    _check_chunk_size(chunk_size)
    if data is None:
        raise ScribeFormatError("data must not be null.")
    source = bytes(data)

    def _gen():
        for position in range(0, len(source), chunk_size):
            yield MemoryChunk(data=source[position:position + chunk_size], position=position)

    return _gen()


async def generate_chunks_async(chunk_size, data):
    """Streaming chunker: consumes bytes one at a time from any sync or async
    iterable of ints (``bytes`` iterate as ints) and yields each full chunk
    (copied) plus a final partial chunk. Cancellation via ``asyncio``
    task cancellation replaces the TS port's AbortSignal."""
    _check_chunk_size(chunk_size)
    if data is None:
        raise ScribeFormatError("data must not be null.")
    buffer = bytearray(chunk_size)
    filled = 0
    offset = 0

    async def _iterate():
        if hasattr(data, "__aiter__"):
            async for byte in data:
                yield byte
        else:
            for byte in data:
                yield byte

    async for byte in _iterate():
        buffer[filled] = byte
        filled += 1
        if filled == chunk_size:
            yield MemoryChunk(data=bytes(buffer), position=offset)
            offset += chunk_size
            filled = 0
    if filled > 0:
        yield MemoryChunk(data=bytes(buffer[:filled]), position=offset)


async def generate_chunks_async_list(chunk_size, data):
    """Collects :func:`generate_chunks` over a buffer into a list (the .NET
    ``GenerateChunksAsync`` convenience form)."""
    return list(generate_chunks(chunk_size, data))
