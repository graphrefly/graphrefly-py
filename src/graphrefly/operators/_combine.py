"""merge, withLatestFrom, zip, concat and race: the combine family (O-merge, O-withLatestFrom,
O-zip, O-concat, O-race of the root's operator contracts, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

None takes a callback, so each node always carries a recipe of its own and can be restored.

- merge: default policies and no private state.
- withLatestFrom: manual COMPLETE, since only the primary's ends it. A secondary's latest value
  is what the kernel holds of it, which that secondary's INVALIDATE removes.
- zip: manual COMPLETE and ERROR. The queues are private state, which an INVALIDATE keeps.
- concat: depends on one source at a time and moves on by ``ctx.rewire`` when it completes.
- race: depends on every input until one delivers DATA or a terminal, then on that one alone.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Dep, Graph, Node, Recipe, RecipeContext
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import MANUAL, check_distinct, data, over, place


def _occurrences(dep: Dep) -> list[object]:
    return [value for wave in dep.waves for value in wave]


def _ended(dep: Dep, kind: str) -> bool:
    terminal = dep.terminal
    return terminal is not None and terminal[0] == kind


def _send_arrays(ctx: Ctx, dep: Dep) -> None:
    for wave in dep.waves:
        if wave:
            ctx.down(data(wave))


def _inputs(where: str, inputs: Sequence[Node[Any]]) -> list[Node[Any]]:
    """A list of at least one node, each given once (O-common@2). The operator keeps its own
    copy, so a caller that changes its list afterwards changes nothing."""

    listed = list(inputs)
    if not listed:
        msg = f"{where}: a list of at least one input"
        raise GraphReflyValueError(msg)
    check_distinct(where, listed)
    return listed


def _merge_run(ctx: Ctx) -> None:
    for dep in ctx.deps:
        _send_arrays(ctx, dep)


def _with_latest_from_run(ctx: Ctx) -> None:
    primary, *secondaries = ctx.deps
    if all(dep.has for dep in secondaries):
        latest = [dep.value for dep in secondaries]
        for wave in primary.waves:
            if wave:
                ctx.down(data([value, *latest] for value in wave))
    if _ended(primary, _k.COMPLETE):
        ctx.down([(_k.COMPLETE,)])


def _zip_run(ctx: Ctx) -> None:
    deps = ctx.deps
    saved = ctx.state if isinstance(ctx.state, dict) else None
    was_queued: list[list[object]] = saved["queues"] if saved else [[] for _ in deps]
    was_done: list[bool] = saved["done"] if saved else [False for _ in deps]
    pairs = builtins.zip(was_queued, deps, strict=True)
    queues = [[*queue, *_occurrences(dep)] for queue, dep in pairs]
    # An input replaced by a new instance is no longer counted as completed (O-zip@2).
    done = [
        (was and not dep.replaced) or _ended(dep, _k.COMPLETE)
        for was, dep in builtins.zip(was_done, deps, strict=True)
    ]
    out: list[Any] = []
    while all(queues):
        out.append((_k.DATA, [queue.pop(0) for queue in queues]))
    # No tuple can form once an input that has completed has nothing queued.
    ends = any(ended and not queue for ended, queue in builtins.zip(done, queues, strict=True))
    ctx.state = {"queues": queues, "done": done}
    # An ERROR ends zip without this run's tuples, unless one of them ended zip first.
    error = next((dep.terminal for dep in deps if _ended(dep, _k.ERROR)), None)
    if error is not None and not (ends and out):
        ctx.down([error])
        return
    if ends:
        out.append((_k.COMPLETE,))
    if out:
        ctx.down(out)


def _concat_run(graph: Graph, sources: object) -> Callable[[Ctx], None]:
    if (
        not isinstance(sources, list)
        or not sources
        or not all(isinstance(source, str) and source for source in sources)
        or len(set(sources)) != len(sources)
    ):
        msg = "concat: its sources are a list of distinct node names"
        raise GraphReflyValueError(msg)
    order: list[str] = list(sources)

    def run(ctx: Ctx) -> None:
        current = ctx.deps[0]
        saved = ctx.state
        index = saved["index"] if isinstance(saved, dict) else 0
        # A saved position that is not the source it depends on would wait for good.
        if not isinstance(index, int) or not 0 <= index < len(order) or order[index] != current.id:
            msg = "concat: its saved position is not the source it depends on"
            raise GraphReflyValueError(msg)
        _send_arrays(ctx, current)
        if _ended(current, _k.COMPLETE):
            index += 1
            if index < len(order):
                following = graph.find(order[index])
                if following is None:
                    msg = f"concat: its source {order[index]} does not exist"
                    raise GraphReflyValueError(msg)
                ctx.rewire([following])
            else:
                ctx.down([(_k.COMPLETE,)])
        ctx.state = {"index": index}

    return run


def _race_run(graph: Graph) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        deps = ctx.deps
        saved = ctx.state
        winner = saved["winner"] if isinstance(saved, dict) else None
        if winner is None:
            # The first input in declared order to deliver DATA or a terminal is selected.
            first = next((dep for dep in deps if _occurrences(dep) or dep.terminal), None)
            if first is None:
                return
            winner = first.id
            ctx.state = {"winner": winner}
            if len(deps) > 1:
                selected_node = graph.find(winner)
                if selected_node is None:  # pragma: no cover - a dependency exists
                    msg = f"race: its input {winner} does not exist"
                    raise GraphReflyValueError(msg)
                ctx.rewire([selected_node])
        selected = next(dep for dep in deps if dep.id == winner)
        if selected.invalidated:  # the selected input's alone retracts
            ctx.down([(_k.INVALIDATE,)])
        if _ended(selected, _k.ERROR):
            ctx.down([selected.terminal])  # type: ignore[list-item]
            return
        _send_arrays(ctx, selected)
        if _ended(selected, _k.COMPLETE):
            ctx.down([(_k.COMPLETE,)])

    return run


def merge(g: Graph, inputs: Sequence[Node[Any]], *, name: str | None = None) -> Node[Any]:
    """Send every input's arrays as they came, inputs in declared order within a wave; complete
    when every input has completed, and end at any input's ERROR (O-merge)."""

    deps = _inputs("merge", inputs)
    return g.node(deps, _merge_run, place(g, name, "merge"), recipe=Recipe("operators.merge"))


def with_latest_from(
    g: Graph,
    src: Node[Any],
    others: Sequence[Node[Any]],
    *,
    name: str | None = None,
) -> Node[Any]:
    """For each DATA ``v`` of ``src``, send ``[v, *the latest value of each of others]``, one
    output array for each array of ``src``. A DATA is dropped while one of ``others`` has no
    value, and their DATA alone sends nothing. ``src``'s COMPLETE ends it (O-withLatestFrom)."""

    secondaries = _inputs("withLatestFrom", others)
    deps = [src, *secondaries]
    check_distinct("withLatestFrom", deps)
    return g.node(
        deps,
        _with_latest_from_run,
        place(g, name, "withLatestFrom"),
        complete="manual",
        recipe=Recipe("operators.withLatestFrom"),
    )


def zip(  # noqa: A001 - the contract's name, in its own module
    g: Graph, inputs: Sequence[Node[Any]], *, name: str | None = None
) -> Node[Any]:
    """Queue each input's DATA and send, in one array, every tuple a run can form, one item of
    each input in declared order; end when an input that has completed has nothing queued
    (O-zip)."""

    deps = _inputs("zip", inputs)
    return g.node(
        deps,
        _zip_run,
        place(g, name, "zip"),
        complete="manual",
        error="manual",
        recipe=Recipe("operators.zip"),
    )


def concat(g: Graph, sources: Sequence[Node[Any]], *, name: str | None = None) -> Node[Any]:
    """Follow one source at a time, in the order given, moving to the next when the current
    one completes, and complete after the last (O-concat)."""

    listed = _inputs("concat", sources)
    for source in listed:
        if g.find(source.name) is not source:
            msg = f"concat: its source {source.name} is not a node of this graph"
            raise GraphReflyValueError(msg)
    names = [source.name for source in listed]
    return g.node(
        [listed[0]],
        _concat_run(g, names),
        place(g, name, "concat"),
        complete="manual",
        recipe=Recipe("operators.concat", {"sources": names}),
    )


def race(g: Graph, inputs: Sequence[Node[Any]], *, name: str | None = None) -> Node[Any]:
    """Select the first input to deliver DATA or a terminal, the first in declared order within
    a wave, and follow it alone: its arrays and its terminal (O-race)."""

    deps = _inputs("race", inputs)
    return g.node(
        deps, _race_run(g), place(g, name, "race"), recipe=Recipe("operators.race"), **MANUAL
    )


def _restore_concat(at: RecipeContext, config: object) -> Callable[[Ctx], None]:
    """A restored concat depends on the first of its sources, as building it gives it
    (R-checkpoint@4, graphrefly:D836)."""

    sources = config.get("sources") if isinstance(config, dict) else None
    run = _concat_run(at.graph, sources)
    assert isinstance(sources, list)  # _concat_run refused any other
    if at.deps != (sources[0],):
        msg = "concat: it depends on the first of its sources"
        raise GraphReflyValueError(msg)
    return run


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.merge": over("merge", None, lambda _config, _at: _merge_run),
    "operators.withLatestFrom": over(
        "withLatestFrom", None, lambda _config, _at: _with_latest_from_run, at_least=2
    ),
    "operators.zip": over("zip", None, lambda _config, _at: _zip_run),
    "operators.concat": lambda config, at: _restore_concat(at, config),
    "operators.race": over("race", None, lambda _config, at: _race_run(at.graph)),
}

__all__ = ["concat", "merge", "race", "with_latest_from", "zip"]
