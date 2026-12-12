"""catch_error, retry and repeat: the recover family (O-catchError, O-retry, O-repeat of the
root's operator contracts, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

catch_error is one node that follows its source and, at the source's ERROR, the Node the
handler returns, through a relay of its own at ``<name>/inner``; the switch is one
``ctx.rewire``, made after the wave. Private state says whether it has switched, so a
restored one is on its replacement and its handler is not called again.

retry and repeat are the restart owner of R-restart@3, the restart module's
(:func:`graphrefly.restartable`), over an inner that the caller's builder places at
``<name>/inner``. They return the owner Node; ``graphrefly.restartable_of(g, name)`` gives
its handle. A retry's delay runs on the graph's clock (graphrefly-py:D26).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from collections.abc import Set as AbstractSet
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Graph, Node, Recipe, RecipeContext, State, _Admitting
from graphrefly._modules import MODULE_RECIPES, RetryPolicy, _owner
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import (
    MANUAL,
    callback_of,
    callback_recipe,
    check_callable,
    check_distinct,
    data,
    over,
    place,
)
from graphrefly.operators._higher_order import errored, node_result, place_relay

#: ``inner(g, deps, name)`` places one computed node of the set at ``name`` and returns it.
type InnerBuilder = Callable[[Graph, list[Node[Any]], str], Node[Any]]

_OWNER_REF = "restart.owner"


# ---- catch_error -----------------------------------------------------------------------------


def _catch_run(
    graph: Graph, name: str, source_id: str, handler: Callable[[Any], Any]
) -> _Admitting:
    inner_name = f"{name}/inner"

    def run(ctx: Ctx) -> None:
        switched = isinstance(ctx.state, dict) and ctx.state.get("switched") is True
        deps = ctx.deps
        followed = deps[0]
        if switched:
            followed = next((dep for dep in deps if dep.id == inner_name), followed)
        ctx.state = {"switched": switched}
        if followed.invalidated:
            ctx.down([(_k.INVALIDATE,)])
        end = followed.terminal
        if switched and errored(followed):
            # The replacement is followed as any input is: its ERROR ends the branch
            # without that wave's DATA (O-common@2).
            ctx.down([end])  # type: ignore[list-item]
            return
        # The source's DATA of the wave of its ERROR is sent first (O-catchError).
        for wave in followed.waves:
            if wave:
                ctx.down(data(wave))
        if end is None:
            return
        if end[0] == _k.COMPLETE or switched:
            ctx.down([(_k.COMPLETE,)])
            return
        replacement = node_result(graph, name, handler(end[1]))  # type: ignore[misc]
        ctx.rewire([place_relay(graph, inner_name, replacement)])
        ctx.state = {"switched": True}

    def admits(state: object, deps: Sequence[str], computed: AbstractSet[str]) -> bool:
        # Its source, or, once it switched, its replacement, a computed node.
        switched = isinstance(state, dict) and state.get("switched") is True
        if switched and list(deps) == [inner_name]:
            return inner_name in computed
        return list(deps) == [source_id]

    return _Admitting(run, admits)


def catch_error(
    g: Graph,
    src: Node[Any],
    handler: Callable[[Any], Any],
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Follow ``src``; at its ERROR call ``handler(error)`` once and follow the Node it
    returns from then on (O-catchError). DATA already sent stays sent; a COMPLETE passes
    without the handler; it switches at most once. Given a ``recipe`` that builds
    ``handler``, it can be restored, on its replacement if it had switched."""

    run_name = place(g, name, "catchError", places_under=True)
    check_callable("catchError", handler)
    run = _catch_run(g, run_name, g._node_id(src), handler)
    return g.node(
        [src],
        run,
        run_name,
        recipe=callback_recipe("operators.catchError", "handler", recipe),
        **MANUAL,
    )


# ---- retry and repeat ------------------------------------------------------------------------


def _owned(
    g: Graph,
    deps: Iterable[Node[Any]],
    inner: InnerBuilder,
    rounds: int,
    policy: RetryPolicy,
    name: str | None,
    default: str,
) -> Node[Any]:
    """The owner and its inner on ``g`` (R-restart@3), as ``restartable`` places them, with
    the inner placed by ``inner``."""

    check_callable(default, inner)
    dep_list = list(deps)
    if not dep_list:
        msg = f"{default}: its inner has one dependency at least"
        raise GraphReflyValueError(msg)
    check_distinct(default, dep_list)
    prefix = place(g, name, default, places_under=True)
    dep_ids = [g._node_id(dep) for dep in dep_list]
    # Refuses a retry that waits on a graph without a clock, before anything is placed.
    run, setup = _owner(g, prefix, dep_ids, rounds, policy)
    inner_name = f"{prefix}/inner"
    before = {described["id"] for described in g.describe()}
    built = inner(g, list(dep_list), inner_name)
    placed = {described["id"] for described in g.describe()} - before
    if (
        placed != {inner_name}
        or not isinstance(built, Node)
        or isinstance(built, State)  # it has no instance a restart could renew (R-restart@3)
        or built.name != inner_name
    ):
        msg = (
            f"{default} {prefix}: its inner builder must place exactly one node, a computed one, "
            f"at {inner_name}, and return it; it placed {sorted(placed)} and returned {built!r}"
        )
        raise GraphReflyValueError(msg)
    restart_state = g.state(name=f"{prefix}/restart")
    inner_recipe = g.definition(built).recipe
    return g.node(
        [*dep_list, built, restart_state],
        run,
        prefix,
        setup=setup,
        recipe=None
        if inner_recipe is None
        else Recipe(_OWNER_REF, {"deps": dep_ids, "rounds": rounds, "retry": policy.to_json()}),
        **MANUAL,
    )


def retry(
    g: Graph,
    deps: Iterable[Node[Any]],
    inner: InnerBuilder,
    max_attempts: int = 1,
    initial_ms: float = 0,
    factor: float = 1,
    max_ms: float | None = None,
    *,
    name: str | None = None,
) -> Node[Any]:
    """Start the inner again when it ends with an ERROR the policy retries, after the
    policy's delay (O-retry). ``max_attempts`` counts every attempt, the first included;
    after attempt n fails the next waits ``initial_ms * factor ** (n - 1)`` ms, at most
    ``max_ms``, on the graph's clock. ``inner(g, deps, name)`` places the inner, one node
    over ``deps``, at ``<name>/inner``. Returns the owner;
    ``graphrefly.restartable_of(g, name)`` gives its handle."""

    policy = RetryPolicy(max_attempts, initial_ms, factor, max_ms)
    return _owned(g, deps, inner, 1, policy, name, "retry")


def repeat(
    g: Graph,
    deps: Iterable[Node[Any]],
    inner: InnerBuilder,
    rounds: int = 1,
    retry: RetryPolicy | None = None,
    *,
    name: str | None = None,
) -> Node[Any]:
    """Start the inner again when it completes normally, until ``rounds``, a positive
    integer that counts every round, are used (O-repeat). With a ``retry`` policy an ERROR is
    retried as :func:`retry` does, each round with a fresh attempt budget. Returns the owner;
    ``graphrefly.restartable_of(g, name)`` gives its handle."""

    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        msg = "repeat: rounds must be a positive integer"
        raise GraphReflyValueError(msg)
    if retry is not None and not isinstance(retry, RetryPolicy):
        msg = "repeat: retry is a graphrefly.RetryPolicy or None"
        raise GraphReflyValueError(msg)
    policy = retry if retry is not None else RetryPolicy()
    return _owned(g, deps, inner, rounds, policy, name, "repeat")


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.catchError": over(
        1,
        lambda config, at: _catch_run(
            at.graph, at.name, at.deps[0], callback_of(at, config.get("handler"))
        ),
    ),
    # The restart module's owner, so OPERATOR_RECIPES alone restores a retry or a repeat.
    _OWNER_REF: MODULE_RECIPES[_OWNER_REF],
}

__all__ = ["catch_error", "repeat", "retry"]
