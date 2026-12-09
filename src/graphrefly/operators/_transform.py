"""map, filter and tap: the transform family (O-map, O-filter, O-tap of the root's operator
contracts, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from graphrefly._facade import Ctx, Graph, Node, Recipe, RecipeContext
from graphrefly.operators._common import (
    a_value,
    callback_of,
    callback_recipe,
    check_callable,
    data,
    holds,
    over,
    place,
)


def _map_run(f: Callable[[Any], Any]) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        for wave in ctx.deps[0].waves:
            if wave:
                ctx.down(data(a_value(f(value)) for value in wave))

    return run


def _filter_run(p: Callable[[Any], Any]) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        for wave in ctx.deps[0].waves:
            kept = [value for value in wave if holds(p(value))]
            if kept:
                ctx.down(data(kept))

    return run


def _tap_run(f: Callable[[Any], Any]) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        for wave in ctx.deps[0].waves:
            if not wave:
                continue
            for value in wave:
                f(value)
            ctx.down(data(wave))

    return run


def map(  # noqa: A001 - the contract's name, in its own module
    g: Graph,
    src: Node[Any],
    f: Callable[[Any], Any],
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Send ``f(v)`` for every DATA ``v`` of ``src``, one output array for each input array
    (O-map). Given a ``recipe`` that builds ``f``, it can be restored."""

    run = _map_run(check_callable("map", f))
    return g.node(
        [src], run, place(g, name, "map"), recipe=callback_recipe("operators.map", "f", recipe)
    )


def filter(  # noqa: A001 - the contract's name, in its own module
    g: Graph,
    src: Node[Any],
    p: Callable[[Any], Any],
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Send the DATA for which ``p`` holds, each in the array it came in; an array left with
    no DATA is not sent (O-filter)."""

    run = _filter_run(check_callable("filter", p))
    return g.node(
        [src],
        run,
        place(g, name, "filter"),
        recipe=callback_recipe("operators.filter", "p", recipe),
    )


def tap(
    g: Graph,
    src: Node[Any],
    f: Callable[[Any], Any],
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Call ``f(v)`` once for every DATA and send the DATA on unchanged; what ``f`` returns
    is not read (O-tap)."""

    run = _tap_run(check_callable("tap", f))
    return g.node(
        [src], run, place(g, name, "tap"), recipe=callback_recipe("operators.tap", "f", recipe)
    )


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.map": over("map", 1, lambda config, at: _map_run(callback_of(at, config.get("f")))),
    "operators.filter": over(
        "filter", 1, lambda config, at: _filter_run(callback_of(at, config.get("p")))
    ),
    "operators.tap": over("tap", 1, lambda config, at: _tap_run(callback_of(at, config.get("f")))),
}

__all__ = ["filter", "map", "tap"]
