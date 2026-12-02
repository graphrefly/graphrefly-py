"""scan and reduce: what their traces cannot show (O-scan, O-reduce,
https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import (
    COMPLETE,
    DATA,
    PENDING,
    RESOLVED,
    SENTINEL,
    START,
    Graph,
    GraphReflyCheckpointError,
    GraphReflyValueError,
    Node,
    Recipe,
    State,
    restore_graph,
)
from graphrefly import operators as op


def _sum(acc: int, value: int) -> int:
    return acc + value


def _append(acc: list[Any], value: Any) -> list[Any]:
    return [*acc, value]


REGISTRY: dict[str, Any] = {
    **op.OPERATOR_RECIPES,
    "sum": lambda _config, _at: _sum,
    "append": lambda _config, _at: _append,
}


def sink(node: Node[Any] | None) -> list[tuple[Any, ...]]:
    assert node is not None
    seen: list[tuple[Any, ...]] = []
    node.subscribe(seen.append)
    return seen


def found(graph: Graph, name: str) -> State[Any]:
    node = graph.find(name)
    assert isinstance(node, State)
    return node


def restored(graph: Graph) -> Graph:
    return restore_graph(json.loads(json.dumps(graph.checkpoint())), registry=REGISTRY)


@pytest.mark.parametrize("operator", [op.scan, op.reduce])
def test_a_reducer_that_is_not_callable_is_refused(operator: Any) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="function"):
        operator(g, g.state(name="s"), 3, 0)


@pytest.mark.parametrize("operator", [op.scan, op.reduce])
def test_the_seed_is_required(operator: Any) -> None:
    g = Graph()
    with pytest.raises(TypeError):
        operator(g, g.state(name="s"), _sum)
    with pytest.raises(GraphReflyValueError, match="seed"):
        operator(g, g.state(name="t"), _sum, SENTINEL)


@pytest.mark.parametrize("operator", [op.scan, op.reduce])
def test_a_callback_recipe_must_be_a_recipe(operator: Any) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="recipe"):
        operator(g, g.state(name="s"), _sum, 0, recipe={"ref": "sum"})


def test_without_a_recipe_scan_is_not_captured() -> None:
    g = Graph()
    op.scan(g, g.state(name="s"), _sum, 0, name="a")
    with pytest.raises(GraphReflyCheckpointError):
        g.checkpoint()


def test_restored_scan_and_reduce_go_on_from_their_accumulators() -> None:
    g = Graph()
    s = g.state(name="s")
    sink(op.scan(g, s, _sum, 10, name="a", recipe=Recipe("sum")))
    sink(op.reduce(g, s, _sum, 10, name="r", recipe=Recipe("sum")))
    s.set(1)
    s.set(2)

    r = restored(g)
    seen_a, seen_r = sink(r.find("a")), sink(r.find("r"))
    found(r, "s").set(3)
    found(r, "s").complete()
    assert seen_a == [((START,), (DATA, 13)), ((PENDING,), (DATA, 16)), ((PENDING,), (COMPLETE,))]
    assert seen_r == [
        ((START,),),
        ((PENDING,), (RESOLVED,)),
        ((PENDING,), (DATA, 16), (COMPLETE,)),
    ]


def test_a_restored_reduce_starts_again_from_its_saved_seed_after_it_deactivates() -> None:
    g = Graph()
    s = g.state(name="s")
    sink(op.reduce(g, s, _append, [], name="r", recipe=Recipe("append")))
    s.set(1)

    r = restored(g)
    node = r.find("r")
    assert node is not None
    stop = node.subscribe(lambda _array: None)
    stop()
    seen = sink(node)
    found(r, "s").complete()
    assert seen == [((START,),), ((PENDING,), (DATA, [1]), (COMPLETE,))]
