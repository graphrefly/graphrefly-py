"""distinctUntilChanged and pairwise: the compare family (O-distinctUntilChanged, O-pairwise of
the root's operator contracts, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

Each keeps one value in private state, as a list of zero or one: the last DATA sent, or the
previous DATA read. It lasts for one activation and a checkpoint saves it.
distinctUntilChanged has the manual INVALIDATE policy, since a source INVALIDATE also clears
what it compares against; pairwise has the auto policies, which keep its previous value.
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Graph, Node, Recipe, RecipeContext
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import (
    callback_of,
    callback_recipe,
    check_callable,
    data,
    holds,
    over,
    place,
    restored_over,
)

type Equal = Callable[[Any, Any], Any]


def _held(ctx: Ctx, key: str) -> list[Any]:
    state = ctx.state
    return list(state[key]) if isinstance(state, dict) else []


def _distinct_run(equal: Equal) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        last = _held(ctx, "last")
        if source.invalidated:
            last = []
            ctx.down([(_k.INVALIDATE,)])
        for wave in source.waves:
            kept = []
            for value in wave:
                if last and holds(equal(last[0], value)):
                    continue
                kept.append(value)
                last = [value]
            if kept:
                ctx.down(data(kept))
        ctx.state = {"last": last}

    return run


def _pairwise_run(ctx: Ctx) -> None:
    previous = _held(ctx, "previous")
    for wave in ctx.deps[0].waves:
        pairs = []
        for value in wave:
            if previous:
                pairs.append([previous[0], value])
            previous = [value]
        if pairs:
            ctx.down(data(pairs))
    ctx.state = {"previous": previous}


def distinct_until_changed(
    g: Graph,
    src: Node[Any],
    equal: Equal | None = None,
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Send a DATA only when it differs from the last DATA sent, each in the array it came
    in; the first passes (O-distinctUntilChanged). Two values are the same when
    ``equal(last_sent, candidate)`` holds or, without ``equal``, when they are ``==``
    (graphrefly-py:D33): so 1, 1.0 and True are the same value, equal lists are the same
    value, and a NaN is never the same as itself; give ``equal=`` for another reading. An
    equality that raises, returns SENTINEL or returns what has no truth value ends the
    operator with ERROR (D34).

    Without ``equal`` it is always restorable; with one, when ``recipe`` builds it."""

    if equal is None:
        if recipe is not None:
            msg = "distinct_until_changed: a recipe is for an equality, and none was given"
            raise GraphReflyValueError(msg)
        carried: Recipe | None = Recipe("operators.distinctUntilChanged", {"equal": None})
        run = _distinct_run(operator.eq)
    else:
        carried = callback_recipe("operators.distinctUntilChanged", "equal", recipe)
        run = _distinct_run(check_callable("distinct_until_changed", equal))
    return g.node(
        [src],
        run,
        place(g, name, "distinctUntilChanged"),
        invalidate="manual",
        recipe=carried,
    )


def pairwise(g: Graph, src: Node[Any], *, name: str | None = None) -> Node[Any]:
    """Send ``[previous, current]`` for every DATA from the second on, in the array of its
    second value; the first DATA of an activation only becomes the previous one (O-pairwise)."""

    return g.node(
        [src],
        _pairwise_run,
        place(g, name, "pairwise"),
        recipe=Recipe("operators.pairwise", None),
    )


def _restore_distinct(config: Any, at: RecipeContext) -> Any:
    restored_over(at, "distinctUntilChanged", 1)
    # A saved configuration says which it was: no equality, or a callback's recipe.
    if not isinstance(config, dict) or "equal" not in config:
        msg = f"{at.name}: its recipe says neither an equality nor that there is none"
        raise GraphReflyValueError(msg)
    if config["equal"] is None:
        return _distinct_run(operator.eq)
    return _distinct_run(callback_of(at, config["equal"]))


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.distinctUntilChanged": _restore_distinct,
    "operators.pairwise": over("pairwise", 1, lambda _config, _at: _pairwise_run),
}

__all__ = ["distinct_until_changed", "pairwise"]
