"""InteractivePointer: a bounded cursor over an index range — the Python
analogue of .NET's IInteractivePointer / InteractivePointer (the internal
cursor type behind the stream contexts; exported here directly so protocol
walkers can reuse the same boundary semantics)."""

from .errors import PointerOverflowError


class InteractivePointer:
    """A cursor confined to [start, stop]. Moves that would leave the range throw
    PointerOverflowError and leave the cursor untouched."""

    def __init__(self, start, stop):
        self._start = start
        self._stop = stop
        self._current = start

    @property
    def current(self):
        """Current position."""
        return self._current

    @property
    def start(self):
        """Start (lower) boundary."""
        return self._start

    @start.setter
    def start(self, value):
        """Set the start (lower) boundary."""
        self.set_start_boundary(value)

    @property
    def stop(self):
        """Stop (upper) boundary."""
        return self._stop

    @stop.setter
    def stop(self, value):
        """Set the stop (upper) boundary."""
        self.set_stop_boundary(value)

    def advance(self):
        """Moves the cursor by +1."""
        self._projected(1)

    def regress(self):
        """Moves the cursor by -1."""
        self._projected(-1)

    def set_offset(self, offset):
        """Moves the cursor by a signed offset."""
        self._projected(offset)

    def set_position(self, position):
        """Sets the absolute cursor position."""
        self._projected(position, absolute=True)

    def set_boundaries(self, start, stop):
        """Changes both boundaries; the current position must stay inside."""
        self._validate_boundaries(start, stop)
        self._start = start
        self._stop = stop

    def set_start_boundary(self, start):
        """Changes the start boundary; the current position must stay >= it."""
        self._validate_boundaries(start, self._stop)
        self._start = start

    def set_stop_boundary(self, stop):
        """Changes the stop boundary; the current position must stay <= it."""
        self._validate_boundaries(self._start, stop)
        self._stop = stop

    def _projected(self, value, absolute=False):
        projected = value if absolute else self._current + value
        if projected < self._start or projected > self._stop:
            raise PointerOverflowError(
                f"Value of {self._current} has to be contained within the range of {self._start}..{self._stop}."
            )
        self._current = projected

    def _validate_boundaries(self, start, stop):
        if self._current < start or stop < self._current:
            raise PointerOverflowError(
                f"Setting boundaries to range of {start}..{stop} will cause the value of {self._current} to overflow."
            )


#: The .NET interface name alias, for discoverability when porting code.
IInteractivePointer = InteractivePointer
