"""Groups live-transcription fragments into speaker turns.

Turn ids are `<side>-t-NNN` (e.g. `rep-t-003`): each grouper numbers its own
turns, and the side prefix keeps ids unique across both sides of one call.
"""
from collections.abc import Callable

from backend.models import Turn
from config.settings import settings


class TurnGrouper:
    def __init__(self, side: str, silence_ms: int, clock: Callable[[], float],
                 max_joins: int | None = None):
        self.side = side
        self.silence_s = silence_ms / 1000.0
        self.clock = clock
        self.max_joins = settings.max_joins if max_joins is None else max_joins
        self._parts: list[str] = []
        self._t_start = 0.0
        self._t_last = 0.0
        self._held: Turn | None = None
        self._n = 0

    @property
    def next_turn_id(self) -> str:
        """Id the currently open turn will get when it closes (for live transcript events)."""
        return self._turn_id(self._n + 1)

    def _turn_id(self, n: int) -> str:
        return f"{self.side}-t-{n:03d}"

    def feed(self, text_fragment: str) -> None:
        text = text_fragment.strip()
        if not text:
            return
        now = self.clock()
        if not self._parts:
            self._t_start = now
        self._parts.append(text)
        self._t_last = now

    def turn_complete(self) -> Turn | None:
        return self._close()

    def poll(self) -> Turn | None:
        if self._parts and self.clock() - self._t_last >= self.silence_s - 1e-9:
            return self._close()
        return None

    def hold(self, turn: Turn) -> None:
        """Prefix the next closed turn with `turn`; ignored once max_joins is reached."""
        if turn.joins >= self.max_joins:
            return
        self._held = turn

    def _close(self) -> Turn | None:
        if not self._parts:
            return None
        text = " ".join(self._parts)
        t_start, joins = self._t_start, 0
        if self._held is not None:
            text = f"{self._held.text} {text}"
            t_start = self._held.t_start
            joins = self._held.joins + 1
            self._held = None
        self._parts = []
        self._n += 1
        return Turn(id=self._turn_id(self._n), side=self.side, text=text,
                    t_start=t_start, t_end=self._t_last, joins=joins)
