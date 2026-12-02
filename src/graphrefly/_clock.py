"""The clock a graph is given for what waits: restart's retry delays and the time operators
(graphrefly-py:D26). The kernel is synchronous and owns no event loop, so time comes in from
the host, and a callback the clock runs is a host request like any other."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from itertools import count
from threading import get_ident
from typing import Protocol

from graphrefly.exceptions import GraphReflyRuntimeError, GraphReflyValueError


class Clock(Protocol):
    """What a graph's clock offers: run ``callback`` once after ``delay_ms`` milliseconds,
    and return a function that cancels it if it has not run."""

    def schedule(self, delay_ms: float, callback: Callable[[], object]) -> Callable[[], None]:
        """Run ``callback`` once ``delay_ms`` have passed; return its cancel function."""
        ...


class ManualClock:
    """A clock that moves only by :meth:`advance`, for tests and the operator trace runner.

    Timers due at the same instant fire in the order they were scheduled; a timer
    scheduled by a firing is due from that firing's time, so one advance over several
    periods fires each.
    """

    def __init__(self) -> None:
        self.now: float = 0
        self._timers: dict[int, tuple[float, int, Callable[[], object]]] = {}
        self._order = count()

    def schedule(self, delay_ms: float, callback: Callable[[], object]) -> Callable[[], None]:
        """Schedule ``callback`` at ``now + delay_ms``; return its cancel function."""

        if delay_ms < 0:
            msg = "a delay is a number of milliseconds >= 0"
            raise GraphReflyValueError(msg)
        key = next(self._order)
        self._timers[key] = (self.now + delay_ms, key, callback)
        return lambda: self._timers.pop(key, None) and None

    @property
    def pending(self) -> int:
        """How many timers are waiting."""

        return len(self._timers)

    def advance(self, ms: float) -> None:
        """Move the clock ``ms`` forward, firing each timer as the clock reaches it."""

        if ms < 0:
            msg = "the clock moves forward only"
            raise GraphReflyValueError(msg)
        end = self.now + ms
        while True:
            due = [timer for timer in self._timers.values() if timer[0] <= end]
            if not due:
                break
            at, key, callback = min(due)
            del self._timers[key]
            self.now = at
            callback()
        self.now = end


class AsyncioClock:
    """A clock over the running asyncio loop. Make it on the thread that runs the loop and
    owns the graph: its callbacks run there (graphrefly-py:D26)."""

    def __init__(self) -> None:
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            msg = "asyncio_clock() needs a running event loop on the graph's thread"
            raise GraphReflyRuntimeError(msg) from None
        self._thread = get_ident()

    def schedule(self, delay_ms: float, callback: Callable[[], object]) -> Callable[[], None]:
        """Run ``callback`` on the loop after ``delay_ms``; return its cancel function."""

        if get_ident() != self._thread:
            msg = "an asyncio clock schedules only from the thread that runs its loop"
            raise GraphReflyRuntimeError(msg)
        if delay_ms == float("inf"):
            return lambda: None  # it would never fire
        handle = self._loop.call_later(max(delay_ms, 0) / 1000, callback)
        return handle.cancel


def asyncio_clock() -> AsyncioClock:
    """A :class:`Clock` over the running asyncio loop, whose callbacks run on its thread."""

    return AsyncioClock()


__all__ = ["AsyncioClock", "Clock", "ManualClock", "asyncio_clock"]
