"""sample, takeUntil, buffer and bufferCount: the notifier family (O-sample, O-takeUntil,
O-buffer, O-bufferCount of the root's operator contracts, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

None takes a callback, so each node always carries a recipe of its own and can be restored.

sample, takeUntil and buffer have a source, whose DATA is collected or sent on, and a notifier,
whose DATA is an action. Their terminals and INVALIDATE are manual: the source's INVALIDATE
retracts the output and the notifier's retracts nothing, the source's COMPLETE ends the node and
the notifier's alone does not. What the notifier delivers in the run of the node's activation is
not an action: that run is the first of a lifetime, the one that finds no private state, or a
restored node's first, the one handed the seed. A notifier that had ended with ERROR still ends
the node then, an ERROR being a terminal and no action.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Dep, Graph, Node, Recipe, RecipeContext
from graphrefly.operators._common import (
    MANUAL,
    check_count,
    check_distinct,
    data,
    over,
    place,
)


def _occurrences(dep: Dep) -> list[object]:
    return [value for wave in dep.waves for value in wave]


def _ended(dep: Dep, kind: str) -> bool:
    terminal = dep.terminal
    return terminal is not None and terminal[0] == kind


def _first_error(*deps: Dep) -> Any:
    return next((dep.terminal for dep in deps if _ended(dep, _k.ERROR)), None)


def _activation_run(ctx: Ctx) -> bool:
    return ctx.state is None or ctx._ctx.seed is not None


def _saved(ctx: Ctx, key: str) -> list[Any]:
    state = ctx.state
    return list(state[key]) if isinstance(state, dict) else []


def _sample_run(ctx: Ctx) -> None:
    source, clock = ctx.deps
    activation = _activation_run(ctx)
    pending = _saved(ctx, "pending")  # [value] for a value no tick has taken, else []
    if source.invalidated:
        pending = []
        ctx.down([(_k.INVALIDATE,)])
    elif activation and not source.has:
        pending = []  # restored onto a source invalidated while the graph was saved
    error = _first_error(source, clock)
    if error is not None:
        ctx.down([error])
        return
    values = _occurrences(source)
    if values:
        pending = [values[-1]]  # the wave's source DATA is taken before its tick
    tick = not activation and bool(_occurrences(clock))
    sent = pending if tick else []
    if tick:
        pending = []
    ctx.state = {"pending": pending}
    if sent:
        ctx.down([(_k.DATA, sent[0])])
    if _ended(source, _k.COMPLETE):
        ctx.down([(_k.COMPLETE,)])  # a pending value no tick took is not sent


def _take_until_run(ctx: Ctx) -> None:
    source, notifier = ctx.deps
    activation = _activation_run(ctx)
    ctx.state = {"started": True}
    if source.invalidated:
        ctx.down([(_k.INVALIDATE,)])
    if not activation and _occurrences(notifier):
        # Nothing else of the wave is sent: no source DATA, and no ERROR, the notifier's own.
        ctx.down([(_k.COMPLETE,)])
        return
    error = _first_error(source, notifier)
    if error is not None:
        ctx.down([error])
        return
    for wave in source.waves:
        if wave:
            ctx.down(data(wave))
    if _ended(source, _k.COMPLETE):
        ctx.down([(_k.COMPLETE,)])


def _buffer_run(ctx: Ctx) -> None:
    source, flush = ctx.deps
    activation = _activation_run(ctx)
    items = [*_saved(ctx, "items"), *_occurrences(source)]
    if source.invalidated:
        ctx.down([(_k.INVALIDATE,)])
    error = _first_error(source, flush)
    if error is not None:
        ctx.down([error])
        return
    flushed = not activation and bool(_occurrences(flush))
    completed = _ended(source, _k.COMPLETE)
    out: list[Any] = []
    if items and (flushed or completed):
        out.append((_k.DATA, items))
        items = []
    if completed:
        out.append((_k.COMPLETE,))
    ctx.state = {"items": items}
    if len(out) == 2 and flushed:
        # The flush's batch is an array of its own, and the COMPLETE follows in another.
        for message in out:
            ctx.down([message])
    elif out:
        ctx.down(out)


def _buffer_count_run(n: int) -> Callable[[Ctx], None]:
    n = check_count("bufferCount", n, at_least=1)

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        items = [*_saved(ctx, "items"), *_occurrences(source)]
        at = 0
        while len(items) - at >= n:
            ctx.down([(_k.DATA, items[at : at + n])])
            at += n
        tail = items[at:]
        completed = _ended(source, _k.COMPLETE)
        ctx.state = {"items": [] if completed else tail}
        if completed:
            ctx.down([(_k.DATA, tail), (_k.COMPLETE,)] if tail else [(_k.COMPLETE,)])

    return run


def sample(g: Graph, src: Node[Any], notifier: Node[Any], *, name: str | None = None) -> Node[Any]:
    """At each DATA of ``notifier``, send the value ``src`` delivered last since the previous
    one, once (O-sample)."""

    check_distinct("sample", [src, notifier])
    return g.node(
        [src, notifier],
        _sample_run,
        place(g, name, "sample"),
        recipe=Recipe("operators.sample"),
        **MANUAL,
    )


def take_until(
    g: Graph, src: Node[Any], notifier: Node[Any], *, name: str | None = None
) -> Node[Any]:
    """Send ``src``'s arrays as they came until ``notifier`` delivers DATA, then complete
    (O-takeUntil)."""

    check_distinct("takeUntil", [src, notifier])
    return g.node(
        [src, notifier],
        _take_until_run,
        place(g, name, "takeUntil"),
        recipe=Recipe("operators.takeUntil"),
        **MANUAL,
    )


def buffer(g: Graph, src: Node[Any], notifier: Node[Any], *, name: str | None = None) -> Node[Any]:
    """Collect ``src``'s DATA and, at each DATA of ``notifier``, send what was collected as one
    list; the source's COMPLETE sends a nonempty tail (O-buffer)."""

    check_distinct("buffer", [src, notifier])
    return g.node(
        [src, notifier],
        _buffer_run,
        place(g, name, "buffer"),
        recipe=Recipe("operators.buffer"),
        **MANUAL,
    )


def buffer_count(g: Graph, src: Node[Any], n: int, *, name: str | None = None) -> Node[Any]:
    """Collect ``src``'s DATA and send each ``n`` of them as one list; the source's COMPLETE
    sends a nonempty tail (O-bufferCount)."""

    run = _buffer_count_run(n)
    return g.node(
        [src],
        run,
        place(g, name, "bufferCount"),
        complete="manual",
        recipe=Recipe("operators.bufferCount", {"n": n}),
    )


def _n_of(config: object) -> Any:
    return config.get("n") if isinstance(config, dict) else None


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.sample": over("sample", 2, lambda _config, _at: _sample_run),
    "operators.takeUntil": over("takeUntil", 2, lambda _config, _at: _take_until_run),
    "operators.buffer": over("buffer", 2, lambda _config, _at: _buffer_run),
    "operators.bufferCount": over(
        "bufferCount", 1, lambda config, _at: _buffer_count_run(_n_of(config))
    ),
}

__all__ = ["buffer", "buffer_count", "sample", "take_until"]
