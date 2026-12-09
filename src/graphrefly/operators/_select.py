"""take, skip, takeWhile, first and last: the select family (O-take, O-skip, O-takeWhile,
O-first, O-last of the root's operator contracts, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

take, takeWhile and first end themselves at a DATA: the COMPLETE goes in the array they were
sending then, and nothing after that DATA is read, not even an ERROR that follows it in the
same wave. So they have the manual ERROR policy and read the DATA of a wave that carries an
ERROR, predicates included, to see whether they end first; a wave that does not end them
ends with the ERROR alone. skip has the auto policies; last has manual COMPLETE, since its
one output is its candidate with the COMPLETE.

Progress (a count, last's candidate) is private state: an INVALIDATE keeps it, it lasts for
one activation and a checkpoint saves it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Graph, Node, Recipe, RecipeContext
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import (
    callback_of,
    callback_recipe,
    check_callable,
    check_count,
    data,
    holds,
    over,
    place,
)

type Predicate = Callable[[Any], Any]
# visit(ctx, value, out) adds what value sends to ``out`` and says whether the operator ends.
type Visit = Callable[[Ctx, Any, list[Any]], bool]


def _any(_value: object) -> bool:
    return True


def _ending(visit: Visit) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        arrays: list[list[Any]] = []
        ended = False
        for wave in source.waves:
            out: list[Any] = []
            for value in wave:
                ended = visit(ctx, value, out)
                if ended:
                    break
            if ended:
                arrays.append([*out, (_k.COMPLETE,)])
                break
            if out:
                arrays.append(out)
        end = source.terminal
        if not ended and end is not None and end[0] == _k.ERROR:
            ctx.down([end])
            return
        for array in arrays:
            ctx.down(array)

    return run


def _count(ctx: Ctx) -> int:
    state = ctx.state
    return state["seen"] if isinstance(state, dict) else 0


def _take_run(n: int) -> Callable[[Ctx], None]:
    def visit(ctx: Ctx, value: object, out: list[Any]) -> bool:
        seen = _count(ctx) + 1
        ctx.state = {"seen": seen}
        out.append((_k.DATA, value))
        return seen >= n

    counting = _ending(visit)

    def run(ctx: Ctx) -> None:
        if n == 0:  # take(0) completes on activation, whatever its source holds
            ctx.down([(_k.COMPLETE,)])
        else:
            counting(ctx)

    return run


def _skip_run(n: int) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        seen = _count(ctx)
        for wave in ctx.deps[0].waves:
            kept = wave[max(0, n - seen) :]
            seen = min(n, seen + len(wave))
            if kept:
                ctx.down(data(kept))
        ctx.state = {"seen": seen}

    return run


def _take_while_run(p: Predicate) -> Callable[[Ctx], None]:
    def visit(_ctx: Ctx, value: object, out: list[Any]) -> bool:
        if not holds(p(value)):
            return True
        out.append((_k.DATA, value))
        return False

    return _ending(visit)


def _first_run(p: Predicate) -> Callable[[Ctx], None]:
    def visit(_ctx: Ctx, value: object, out: list[Any]) -> bool:
        if not holds(p(value)):
            return False
        out.append((_k.DATA, value))
        return True

    return _ending(visit)


def _last_run(p: Predicate) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        state = ctx.state
        candidate: list[Any] = list(state["candidate"]) if isinstance(state, dict) else []
        for wave in source.waves:
            for value in wave:
                if holds(p(value)):
                    candidate = [value]
        ctx.state = {"candidate": candidate}
        end = source.terminal
        if end is not None and end[0] == _k.COMPLETE:
            ctx.down([*data(candidate), (_k.COMPLETE,)])

    return run


def _optional(where: str, ref: str, p: Predicate | None, recipe: Recipe | None) -> Recipe | None:
    """With no predicate the node always carries a recipe, ``{"p": None}``; with one, when a
    recipe for it is given."""

    if p is None:
        if recipe is not None:
            msg = f"{where}: a recipe is for a predicate, and none was given"
            raise GraphReflyValueError(msg)
        return Recipe(ref, {"p": None})
    check_callable(where, p)
    return callback_recipe(ref, "p", recipe)


def take(g: Graph, src: Node[Any], n: int, *, name: str | None = None) -> Node[Any]:
    """Send the first ``n`` DATA and complete in the array of the nth; ``take(g, src, 0)``
    completes on activation (O-take). ``n`` is an integer >= 0."""

    n = check_count("take", n)
    return g.node(
        [src],
        _take_run(n),
        place(g, name, "take"),
        error="manual",
        recipe=Recipe("operators.take", {"n": n}),
    )


def skip(g: Graph, src: Node[Any], n: int, *, name: str | None = None) -> Node[Any]:
    """Drop the first ``n`` DATA and send the rest, each in the array it came in (O-skip).
    ``n`` is an integer >= 0."""

    n = check_count("skip", n)
    return g.node(
        [src], _skip_run(n), place(g, name, "skip"), recipe=Recipe("operators.skip", {"n": n})
    )


def take_while(
    g: Graph,
    src: Node[Any],
    p: Predicate,
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Send DATA while ``p`` holds and complete at the first for which it does not, without
    sending that one; ``p`` is not called again (O-takeWhile)."""

    run = _take_while_run(check_callable("take_while", p))
    return g.node(
        [src],
        run,
        place(g, name, "takeWhile"),
        error="manual",
        recipe=callback_recipe("operators.takeWhile", "p", recipe),
    )


def first(
    g: Graph,
    src: Node[Any],
    p: Predicate | None = None,
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Send the first DATA, or the first for which ``p`` holds, and complete in the same
    array; a source that completes without one completes ``first`` without DATA (O-first)."""

    carried = _optional("first", "operators.first", p, recipe)
    return g.node(
        [src],
        _first_run(_any if p is None else p),
        place(g, name, "first"),
        error="manual",
        recipe=carried,
    )


def last(
    g: Graph,
    src: Node[Any],
    p: Predicate | None = None,
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Send the last DATA, or the last for which ``p`` held, with COMPLETE in one array when
    ``src`` completes; ``p`` is called for every DATA as it comes (O-last)."""

    carried = _optional("last", "operators.last", p, recipe)
    return g.node(
        [src],
        _last_run(_any if p is None else p),
        place(g, name, "last"),
        complete="manual",
        recipe=carried,
    )


def _config(at: RecipeContext, config: object, key: str) -> Any:
    if not isinstance(config, dict) or key not in config:
        msg = f"{at.name}: its recipe has no {key}"
        raise GraphReflyValueError(msg)
    return config[key]


def _predicate_of(config: object, at: RecipeContext) -> Predicate:
    # A saved configuration says which it was: no predicate, or a callback's recipe.
    saved = _config(at, config, "p")
    return _any if saved is None else callback_of(at, saved)


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.take": over(
        "take", 1, lambda config, at: _take_run(check_count(at.name, _config(at, config, "n")))
    ),
    "operators.skip": over(
        "skip", 1, lambda config, at: _skip_run(check_count(at.name, _config(at, config, "n")))
    ),
    "operators.takeWhile": over(
        "takeWhile",
        1,
        lambda config, at: _take_while_run(callback_of(at, _config(at, config, "p"))),
    ),
    "operators.first": over("first", 1, lambda config, at: _first_run(_predicate_of(config, at))),
    "operators.last": over("last", 1, lambda config, at: _last_run(_predicate_of(config, at))),
}

__all__ = ["first", "last", "skip", "take", "take_while"]
