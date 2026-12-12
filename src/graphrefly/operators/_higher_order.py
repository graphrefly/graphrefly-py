"""switch_map, merge_map, concat_map and exhaust_map: the higher-order family (O-switchMap,
O-mergeMap, O-concatMap, O-exhaustMap of the root's operator contracts,
https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

``project(value)`` returns a Node, and only a Node (graphrefly:D829). The operator follows it
through an inner node of its own, ``<name>/inner``, ``<name>/inner1``, ..., a relay over the
returned node; a graph cannot delete a node, so a slot's node is given a new instance when it
is used again. The operator depends on its outer and on every inner it holds; a change of
the held inners is one ``ctx.rewire``, made after the wave, so what an inner holds when it is
attached arrives as a wave of its own.

In a run the held inners' DATA goes out first and the slots of those that ended are freed;
then outer values are admitted. After the outer's COMPLETE the operator ends when it holds
no inner. switch_map settles its selection before anything of the held inner is sent.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Graph, Node, Recipe, RecipeContext, _Admitting
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import (
    MANUAL,
    callback_of,
    check_callable,
    data,
    over,
    place,
    restored_over,
)

#: The recipe of an inner: a relay over the node a callback returned.
RELAY_REF = "operators.relay"

_REFS = {
    "switch": "operators.switchMap",
    "merge": "operators.mergeMap",
    "concat": "operators.concatMap",
    "exhaust": "operators.exhaustMap",
}


def relay(ctx: Ctx) -> None:
    """An inner's function: send its one input's DATA, each array as it came."""

    for wave in ctx.deps[0].waves:
        if wave:
            ctx.down(data(wave))


def node_result(graph: Graph, where: str, result: object) -> Node[Any]:
    """A callback's result that must be a Node of this graph; anything else is the
    operator's ERROR (O-common@2, graphrefly:D829)."""

    if not isinstance(result, Node) or result._graph is not graph:
        msg = f"{where}: the callback's result is not a Node of this graph: {result!r}"
        raise GraphReflyValueError(msg)
    return result


def place_relay(graph: Graph, name: str, follows: Node[Any]) -> Node[Any]:
    """The relay at ``name`` over ``follows``: made the first time, a new instance after."""

    existing = graph.find(name)
    if existing is None:
        return graph.node([follows], relay, name, recipe=Recipe(RELAY_REF))
    graph.replace(existing, [follows], relay, recipe=Recipe(RELAY_REF))
    return existing


def errored(dep: Any) -> bool:
    """Whether an input ended with ERROR in this run."""

    terminal = dep.terminal
    return terminal is not None and terminal[0] == _k.ERROR


def _run(
    graph: Graph,
    name: str,
    source_id: str,
    mode: str,
    capacity: int | None,
    project: Callable[[Any], Any],
) -> _Admitting:
    """The operator's function. Private state is ``{"inners", "queue", "done"}``: the inners
    held, each ``{"node", "follows"}``, in the order they were accepted; the outer values that
    wait, unprojected; and whether the outer has completed."""

    bound = (capacity or float("inf")) if mode == "merge" else 1

    def slot(k: int) -> str:
        return f"{name}/inner{k or ''}"

    def projected(value: object) -> Node[Any]:
        return node_result(graph, name, project(value))

    def run(ctx: Ctx) -> None:
        st: dict[str, Any] = (
            ctx.state if isinstance(ctx.state, dict) else {"inners": [], "queue": [], "done": False}
        )
        deps = ctx.deps
        source = deps[0]
        inners: list[dict[str, str]] = list(st["inners"])
        queue: list[object] = list(st["queue"])
        changed = False
        values = [value for wave in source.waves for value in wave]

        if any(dep.invalidated for dep in deps):
            ctx.down([(_k.INVALIDATE,)])
        if errored(source):
            ctx.down([source.terminal])  # type: ignore[list-item]
            return

        # switch: the selection is settled before anything of the held inner is sent.
        selected: Node[Any] | None = None
        if mode == "switch":
            # A restored switch whose outer holds no value now had its outer invalidated
            # while the graph was saved, which releases the selection; the output stays.
            if source.invalidated or (ctx._ctx.seed is not None and not source.has):
                changed = bool(inners)
                inners = []
            if values:
                candidate = projected(values[-1])
                if all(x["follows"] != candidate.name for x in inners):
                    selected = candidate
            if selected is not None:
                inners = []

        by_id = {dep.id: dep for dep in deps}
        held = [by_id[x["node"]] for x in inners if x["node"] in by_id]
        error = next((dep.terminal for dep in held if errored(dep)), None)
        if error is not None:
            ctx.down([error])
            return
        for dep in held:
            for wave in dep.waves:
                if wave:
                    ctx.down(data(wave))
        ended = {dep.id for dep in held if dep.terminal is not None}
        if ended:
            inners = [x for x in inners if x["node"] not in ended]
            changed = True

        if selected is not None:
            place_relay(graph, slot(0), selected)
            inners = [{"node": slot(0), "follows": selected.name}]
            changed = True
        elif mode == "exhaust":
            if not inners and values:
                queue = [values[0]]
        elif mode != "switch":
            queue = [*queue, *values]
        while queue and len(inners) < bound:
            candidate = projected(queue[0])
            queue = queue[1:]
            if any(x["follows"] == candidate.name for x in inners):
                continue  # a definition already held adds no inner and takes no slot
            taken = {x["node"] for x in inners}
            k = 0
            while slot(k) in taken:
                k += 1
            place_relay(graph, slot(k), candidate)
            inners = [*inners, {"node": slot(k), "follows": candidate.name}]
            changed = True

        done = bool(st["done"]) or source.terminal is not None
        ctx.state = {"inners": inners, "queue": queue, "done": done}
        if changed:
            nodes = [graph.find(source.id), *(graph.find(x["node"]) for x in inners)]
            ctx.rewire([node for node in nodes if node is not None])
        if done and not inners:
            ctx.down([(_k.COMPLETE,)])  # a waiting value implies a held inner

    def admits(_state: object, deps: Sequence[str], computed: AbstractSet[str]) -> bool:
        # Its source, then inners, each a computed node at a position of its own. The inners the
        # state holds are not compared: a refused rewire, as to an inner that depends on the
        # operator, leaves the state ahead of the dependencies.
        def at_a_position(node: str) -> bool:
            k = node.removeprefix(slot(0)) or "0"
            return k.isdecimal() and int(k) < bound and node == slot(int(k)) and node in computed

        held = deps[1:]
        return (
            list(deps[:1]) == [source_id]
            and len(set(held)) == len(held)
            and all(at_a_position(node) for node in held)
        )

    return _Admitting(run, admits)


def _build(
    g: Graph,
    outer: Node[Any],
    project: Callable[[Any], Any],
    mode: str,
    capacity: int | None,
    name: str | None,
    recipe: Recipe | None,
    default: str,
) -> Node[Any]:
    check_callable(default, project)
    node_name = place(g, name, default, places_under=True)
    ref = _REFS[mode]
    saved: Recipe | None = None
    if recipe is not None:
        if not isinstance(recipe, Recipe) or not isinstance(recipe.ref, str) or not recipe.ref:
            msg = f"{ref}: a callback's recipe is a graphrefly.Recipe with a non-empty ref"
            raise GraphReflyValueError(msg)
        config: dict[str, Any] = {"project": {"ref": recipe.ref, "config": recipe.config}}
        if mode == "merge":
            config["capacity"] = capacity
        saved = Recipe(ref, config)
    # A fresh activation starts with no inner: the rewire belongs to the lifetime.
    return g.node(
        [outer],
        _run(g, node_name, g._node_id(outer), mode, capacity, project),
        node_name,
        recipe=saved,
        **MANUAL,
    )


def switch_map(
    g: Graph,
    outer: Node[Any],
    project: Callable[[Any], Any],
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Follow the Node ``project`` returns for the latest outer value, releasing the one
    before it, and send its DATA (O-switchMap). After the outer's COMPLETE it ends when the
    selected inner ends, or at once when none is selected. Given a ``recipe`` that builds
    ``project``, it can be restored."""

    return _build(g, outer, project, "switch", None, name, recipe, "switchMap")


def merge_map(
    g: Graph,
    outer: Node[Any],
    project: Callable[[Any], Any],
    capacity: int | None = None,
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Project every outer value to a Node and send the DATA of every inner held
    (O-mergeMap). ``capacity``, a positive integer, bounds the inners held; outer values
    beyond it wait in order, unprojected. Without one there is no bound."""

    if capacity is not None and (
        isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1
    ):
        msg = "mergeMap: capacity must be a positive integer or None"
        raise GraphReflyValueError(msg)
    return _build(g, outer, project, "merge", capacity, name, recipe, "mergeMap")


def concat_map(
    g: Graph,
    outer: Node[Any],
    project: Callable[[Any], Any],
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Hold one inner at a time: project an outer value when none is held and keep later
    ones in order, unprojected, until the held inner ends (O-concatMap)."""

    return _build(g, outer, project, "concat", None, name, recipe, "concatMap")


def exhaust_map(
    g: Graph,
    outer: Node[Any],
    project: Callable[[Any], Any],
    *,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Project an outer value only when no inner is held, and ignore the outer values that
    arrive while one is (O-exhaustMap)."""

    return _build(g, outer, project, "exhaust", None, name, recipe, "exhaustMap")


def _restore(mode: str) -> Callable[[Any, RecipeContext], Any]:
    def factory(config: Any, at: RecipeContext) -> Any:
        restored_over(at, 1)
        capacity = config.get("capacity") if mode == "merge" else None
        if capacity is not None and (
            isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1
        ):
            msg = f"{at.name}: its saved capacity is not a positive integer"
            raise GraphReflyValueError(msg)
        project = callback_of(at, config.get("project"))
        return _run(at.graph, at.name, at.deps[0], mode, capacity, project)

    return factory


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    # Built over the one node a callback returned (place_relay), and refused over any other
    # number (R-checkpoint@4).
    RELAY_REF: over(1, lambda _config, _at: relay),
    **{ref: _restore(mode) for mode, ref in _REFS.items()},
}

__all__ = ["concat_map", "exhaust_map", "merge_map", "switch_map"]
