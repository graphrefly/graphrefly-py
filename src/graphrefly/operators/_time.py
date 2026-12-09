"""debounce, throttle, audit_time, delay, buffer_time and timeout: the time family (O-debounce,
O-throttle, O-auditTime, O-delay, O-bufferTime, O-timeout of the root's operator contracts,
https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

Each is one node over its source on the graph's clock (graphrefly-py:D26), and each is
restorable from its recipe, ``operators.<contract name>`` with ``{"ms": ms}``. A timer's firing
sends through the ctx of the run that started it, after that run returned, so it is a wave of
its own (O-common@2); the timers belong to the lifetime, whose close cancels them (R-lifetime).

What is pending is private state, which a checkpoint saves; a running timer is not, and a
restored operator starts it again in full at its first activation (R-checkpoint@3):
debounce and audit_time keep ``{"candidate": [v] or []}``, delay ``{"queue": [item, ...]}``
with one item per source wave, and buffer_time ``{"items": [...]}``. throttle and timeout keep
nothing: a deadline is not kept.

The policies are manual: each operator decides what a source INVALIDATE, COMPLETE or ERROR
sends.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._clock import Clock
from graphrefly._facade import Ctx, Dep, Graph, Node, Recipe, RecipeContext
from graphrefly._kernel.signal import Signal
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import MANUAL, data, place, restored_over

type _Run = Callable[[Ctx], None]
type _Setup = Callable[[Ctx], None]


def _ms(where: str, ms: object) -> int:
    """ms is a positive integer, refused otherwise when the operator or its recipe is built."""

    if isinstance(ms, bool) or not isinstance(ms, int) or ms < 1:
        msg = f"{where}: ms is a positive integer, not {ms!r}"
        raise GraphReflyValueError(msg)
    return ms


def _clock_of(where: str, graph: Graph) -> Clock:
    clock = graph._clock
    if clock is None:
        msg = f"{where}: a time operator needs a graph with a clock (Graph(clock=...))"
        raise GraphReflyValueError(msg)
    return clock


class _Timers:
    """The timers one lifetime runs. Closed with the lifetime, it cancels them and starts no
    more."""

    __slots__ = ("_cancels", "_clock", "_closed", "_next")

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._cancels: dict[int, Callable[[], None]] = {}
        self._closed = False
        self._next = 0

    @property
    def running(self) -> int:
        return len(self._cancels)

    def start(self, ms: int, fire: Callable[[], None]) -> None:
        if self._closed:
            return
        key = self._next
        self._next += 1

        def due() -> None:
            if self._cancels.pop(key, None) is not None:
                fire()

        self._cancels[key] = self._clock.schedule(ms, due)

    def stop_all(self) -> None:
        cancels, self._cancels = self._cancels, {}
        for cancel in cancels.values():
            cancel()

    def close(self) -> None:
        self._closed = True
        self.stop_all()


class _Lifetimes:
    """The timers of each open lifetime of one operator instance, by the lifetime's signal."""

    __slots__ = ("_by_signal", "_clock")

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._by_signal: dict[Signal, _Timers] = {}

    def of(self, ctx: Ctx) -> _Timers:
        signal = ctx.signal
        timers = self._by_signal.get(signal)
        if timers is not None:
            return timers
        timers = _Timers(self._clock)
        if signal.aborted:
            timers.close()
            return timers
        self._by_signal[signal] = timers

        def close() -> None:
            self._by_signal.pop(signal, None)
            timers.close()

        signal.on_abort(close)
        return timers


def _occurrences(source: Dep) -> list[object]:
    return [value for wave in source.waves for value in wave]


def _ended(source: Dep, kind: str) -> bool:
    end = source.terminal
    return end is not None and end[0] == kind


def _held(ctx: Ctx, key: str) -> list[Any]:
    state = ctx.state
    return list(state[key]) if isinstance(state, dict) else []


def _lost_its_value(ctx: Ctx, source: Dep) -> bool:
    """A restored operator's first run whose source no longer holds a value: the source was
    invalidated while the graph was saved."""

    return ctx._ctx.seed is not None and not source.has


def _debounce(ms: int, clock: Clock) -> tuple[_Run, _Setup | None]:
    lifetimes = _Lifetimes(clock)

    def wait(ctx: Ctx) -> None:
        timers = lifetimes.of(ctx)
        timers.stop_all()

        def fire() -> None:
            candidate = _held(ctx, "candidate")
            ctx.state = {"candidate": []}
            if candidate:
                ctx.down(data(candidate))

        timers.start(ms, fire)

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        candidate = _held(ctx, "candidate")
        if source.invalidated or _lost_its_value(ctx, source):
            candidate = []
            lifetimes.of(ctx).stop_all()
        if source.invalidated:
            ctx.down([(_k.INVALIDATE,)])
        if _ended(source, _k.ERROR):
            ctx.state = {"candidate": []}
            ctx.down([source.terminal])  # type: ignore[list-item]
            return
        values = _occurrences(source)
        if values:
            candidate = [values[-1]]
        if _ended(source, _k.COMPLETE):
            ctx.state = {"candidate": []}
            ctx.down([*data(candidate), (_k.COMPLETE,)])
            return
        ctx.state = {"candidate": candidate}
        if values:
            wait(ctx)

    def setup(ctx: Ctx) -> None:
        if _held(ctx, "candidate"):  # restored with a candidate: a full interval again
            wait(ctx)

    return run, setup


def _throttle(ms: int, clock: Clock) -> tuple[_Run, _Setup | None]:
    lifetimes = _Lifetimes(clock)

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        if source.invalidated:
            ctx.down([(_k.INVALIDATE,)])  # the interval keeps running
        if _ended(source, _k.ERROR):
            ctx.down([source.terminal])  # type: ignore[list-item]
            return
        values = _occurrences(source)
        timers = lifetimes.of(ctx)
        if values and timers.running == 0:
            ctx.down(data(values[:1]))
            timers.start(ms, lambda: None)  # the interval is the running timer alone
        if _ended(source, _k.COMPLETE):
            ctx.down([(_k.COMPLETE,)])

    return run, None


def _audit_time(ms: int, clock: Clock) -> tuple[_Run, _Setup | None]:
    lifetimes = _Lifetimes(clock)

    def open_window(ctx: Ctx) -> None:
        def fire() -> None:
            candidate = _held(ctx, "candidate")
            if candidate:
                ctx.state = {"candidate": []}
                ctx.down(data(candidate))

        lifetimes.of(ctx).start(ms, fire)

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        candidate = _held(ctx, "candidate")
        if source.invalidated or _lost_its_value(ctx, source):
            candidate = []  # the window's end stays where it was
        if source.invalidated:
            ctx.down([(_k.INVALIDATE,)])
        if _ended(source, _k.ERROR):
            ctx.state = {"candidate": []}
            ctx.down([source.terminal])  # type: ignore[list-item]
            return
        values = _occurrences(source)
        if values:
            candidate = [values[-1]]
        if _ended(source, _k.COMPLETE):
            ctx.state = {"candidate": []}
            ctx.down([*data(candidate), (_k.COMPLETE,)])
            return
        ctx.state = {"candidate": candidate}
        if values and lifetimes.of(ctx).running == 0:
            open_window(ctx)

    def setup(ctx: Ctx) -> None:
        if _held(ctx, "candidate"):  # restored with a candidate: a full window again
            open_window(ctx)

    return run, setup


def _delay(ms: int, clock: Clock) -> tuple[_Run, _Setup | None]:
    lifetimes = _Lifetimes(clock)

    def later(ctx: Ctx) -> None:
        # The delays are equal, so items come due in queue order: a firing sends the head of
        # the queue, whichever of two timers due together fires first.
        def fire() -> None:
            queue = _held(ctx, "queue")
            if not queue:
                return
            item = queue[0]
            ctx.state = {"queue": queue[1:]}
            if item["invalidate"]:
                ctx.down([(_k.INVALIDATE,)])
            for values in item["arrays"]:
                ctx.down(data(values))
            if item["complete"]:
                ctx.down([(_k.COMPLETE,)])

        lifetimes.of(ctx).start(ms, fire)

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        queue = _held(ctx, "queue")
        if _ended(source, _k.ERROR):
            lifetimes.of(ctx).stop_all()
            ctx.state = {"queue": []}
            ctx.down([source.terminal])  # type: ignore[list-item]
            return
        item = {
            "invalidate": source.invalidated,
            "arrays": [wave for wave in source.waves if wave],
            "complete": _ended(source, _k.COMPLETE),
        }
        if not (item["invalidate"] or item["arrays"] or item["complete"]):
            return
        ctx.state = {"queue": [*queue, item]}
        later(ctx)

    def setup(ctx: Ctx) -> None:
        for _ in _held(ctx, "queue"):  # restored: every queued item waits a full delay again
            later(ctx)

    return run, setup


def _buffer_time(ms: int, clock: Clock) -> tuple[_Run, _Setup | None]:
    lifetimes = _Lifetimes(clock)

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        items = [*_held(ctx, "items"), *_occurrences(source)]
        if source.invalidated:
            ctx.down([(_k.INVALIDATE,)])  # what the window collected is kept
        if _ended(source, _k.ERROR):
            ctx.state = {"items": []}
            ctx.down([source.terminal])  # type: ignore[list-item]
            return
        if _ended(source, _k.COMPLETE):
            ctx.state = {"items": []}
            ctx.down([(_k.DATA, items), (_k.COMPLETE,)] if items else [(_k.COMPLETE,)])
            return
        ctx.state = {"items": items}

    def setup(ctx: Ctx) -> None:
        # The windows follow one another from the activation, whatever the source does.
        def window() -> None:
            lifetimes.of(ctx).start(ms, fire)

        def fire() -> None:
            window()
            items = _held(ctx, "items")
            if items:
                ctx.state = {"items": []}
                ctx.down([(_k.DATA, items)])

        window()

    return run, setup


def _timeout(ms: int, clock: Clock) -> tuple[_Run, _Setup | None]:
    lifetimes = _Lifetimes(clock)

    def watch(ctx: Ctx) -> None:
        timers = lifetimes.of(ctx)
        timers.stop_all()
        timers.start(ms, lambda: ctx.down([(_k.ERROR, "timeout")]))

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        if source.invalidated:
            ctx.down([(_k.INVALIDATE,)])  # the deadline keeps running
        if _ended(source, _k.ERROR):
            ctx.down([source.terminal])  # type: ignore[list-item]
            return
        waves = [wave for wave in source.waves if wave]
        for wave in waves:
            ctx.down(data(wave))
        if waves:
            watch(ctx)
        if _ended(source, _k.COMPLETE):
            ctx.down([(_k.COMPLETE,)])

    return run, watch  # the deadline runs from each activation


type _Make = Callable[[int, Clock], tuple[_Run, _Setup | None]]

_MAKERS: dict[str, _Make] = {
    "debounce": _debounce,
    "throttle": _throttle,
    "auditTime": _audit_time,
    "delay": _delay,
    "bufferTime": _buffer_time,
    "timeout": _timeout,
}


def _build(contract: str, g: Graph, src: Node[Any], ms: int, name: str | None) -> Node[Any]:
    checked = _ms(contract, ms)
    run, setup = _MAKERS[contract](checked, _clock_of(contract, g))
    return g.node(
        [src],
        run,
        place(g, name, contract),
        **MANUAL,
        setup=setup,
        recipe=Recipe(f"operators.{contract}", {"ms": checked}),
    )


def debounce(g: Graph, src: Node[Any], ms: int, *, name: str | None = None) -> Node[Any]:
    """Send the latest DATA once ``ms`` milliseconds passed without another (O-debounce).

    The source's COMPLETE sends a pending value at once, with the terminal; its ERROR and its
    INVALIDATE drop it. See https://github.com/graphrefly/graphrefly/blob/main/operators/README.md.
    """

    return _build("debounce", g, src, ms, name)


def throttle(g: Graph, src: Node[Any], ms: int, *, name: str | None = None) -> Node[Any]:
    """Send a DATA and drop DATA for the next ``ms`` milliseconds; nothing is sent when the
    interval ends (O-throttle, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

    return _build("throttle", g, src, ms, name)


def audit_time(g: Graph, src: Node[Any], ms: int, *, name: str | None = None) -> Node[Any]:
    """Open a window of ``ms`` milliseconds at a DATA and send the latest DATA when it ends;
    later DATA in the window do not move its end (O-auditTime,
    https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

    return _build("auditTime", g, src, ms, name)


def delay(g: Graph, src: Node[Any], ms: int, *, name: str | None = None) -> Node[Any]:
    """Send the source's DATA arrays, INVALIDATE and COMPLETE ``ms`` milliseconds after each
    came, in source order; the source's ERROR ends it at once (O-delay,
    https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

    return _build("delay", g, src, ms, name)


def buffer_time(g: Graph, src: Node[Any], ms: int, *, name: str | None = None) -> Node[Any]:
    """Collect the source's DATA in windows of ``ms`` milliseconds that follow one another from
    the activation, and send each nonempty window as one list (O-bufferTime,
    https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

    return _build("bufferTime", g, src, ms, name)


def timeout(g: Graph, src: Node[Any], ms: int, *, name: str | None = None) -> Node[Any]:
    """Send the source's arrays, and end with the ERROR ``"timeout"`` when no DATA came for
    ``ms`` milliseconds since the activation or the last DATA (O-timeout,
    https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

    return _build("timeout", g, src, ms, name)


def _factory(contract: str) -> Callable[[Any, RecipeContext], Any]:
    def make(config: Any, at: RecipeContext) -> Any:
        restored_over(at, contract, 1)
        ms = config.get("ms") if isinstance(config, dict) else None
        return _MAKERS[contract](_ms(contract, ms), _clock_of(contract, at.graph))

    return make


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    f"operators.{contract}": _factory(contract) for contract in _MAKERS
}

__all__ = ["audit_time", "buffer_time", "debounce", "delay", "throttle", "timeout"]
