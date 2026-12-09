"""scan and reduce: the accumulate family (O-scan, O-reduce of the root's operator contracts,
https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

The accumulator is private state, ``{"acc": ...}``, so the auto INVALIDATE policy does what
both contracts say: the output is retracted, the accumulator is kept and the reducer is not
called. It lasts for one activation and a checkpoint saves it; the seed, which a deactivated
operator starts again from, goes in the operator's recipe.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Graph, Node, Recipe, RecipeContext
from graphrefly._sentinel import SENTINEL
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import (
    a_value,
    callback_of,
    callback_recipe,
    check_callable,
    data,
    place,
    restored_over,
)

type Reducer = Callable[[Any, Any], Any]


def _start(ctx: Ctx, seed: object) -> object:
    state = ctx.state
    return state["acc"] if isinstance(state, dict) else seed


def _scan_run(f: Reducer, seed: object) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        acc = _start(ctx, seed)
        for wave in ctx.deps[0].waves:
            if not wave:
                continue
            out = []
            for value in wave:
                acc = a_value(f(acc, value))
                out.append(acc)
            ctx.down(data(out))
        ctx.state = {"acc": acc}

    return run


def _reduce_run(f: Reducer, seed: object) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        acc = _start(ctx, seed)
        for wave in source.waves:
            for value in wave:
                acc = a_value(f(acc, value))
        ctx.state = {"acc": acc}
        end = source.terminal
        if end is not None and end[0] == _k.COMPLETE:
            ctx.down([(_k.DATA, acc), (_k.COMPLETE,)])

    return run


def _seeded(where: str, seed: object) -> object:
    if seed is SENTINEL:
        msg = f"{where}: a seed is required, and SENTINEL is not a value"
        raise GraphReflyValueError(msg)
    return seed


def _recipe(ref: str, seed: object, recipe: Recipe | None) -> Recipe | None:
    carried = callback_recipe(ref, "f", recipe)
    if carried is None:
        return None
    assert isinstance(carried.config, dict)
    return Recipe(ref, {**carried.config, "seed": seed})


def scan(
    g: Graph,
    src: Node[Any],
    f: Reducer,
    seed: object,
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Send ``f(acc, v)`` for every DATA ``v``, starting from ``seed``, each intermediate in
    the array its input came in; the seed is not sent (O-scan). ``f`` returns the next
    accumulator and does not change the one it is given. Given a ``recipe`` that builds ``f``,
    it can be restored."""

    run = _scan_run(check_callable("scan", f), _seeded("scan", seed))
    return g.node(
        [src], run, place(g, name, "scan"), recipe=_recipe("operators.scan", seed, recipe)
    )


def reduce(
    g: Graph,
    src: Node[Any],
    f: Reducer,
    seed: object,
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Accumulate as :func:`scan` does and send nothing until ``src`` completes; then send
    the result with COMPLETE in one array. An empty source gives ``seed`` (O-reduce)."""

    run = _reduce_run(check_callable("reduce", f), _seeded("reduce", seed))
    return g.node(
        [src],
        run,
        place(g, name, "reduce"),
        complete="manual",
        recipe=_recipe("operators.reduce", seed, recipe),
    )


def _restore(
    ref: str, build: Callable[[Reducer, object], Callable[[Ctx], None]]
) -> Callable[[Any, RecipeContext], Any]:
    def factory(config: Any, at: RecipeContext) -> Any:
        restored_over(at, ref.removeprefix("operators."), 1)
        if not isinstance(config, dict) or "seed" not in config:
            msg = f"{at.name}: its {ref} recipe has no seed"
            raise GraphReflyValueError(msg)
        return build(callback_of(at, config.get("f")), config["seed"])

    return factory


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.scan": _restore("operators.scan", _scan_run),
    "operators.reduce": _restore("operators.reduce", _reduce_run),
}

__all__ = ["reduce", "scan"]
