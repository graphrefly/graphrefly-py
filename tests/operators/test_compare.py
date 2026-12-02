"""distinctUntilChanged and pairwise: what their traces cannot show (O-distinctUntilChanged,
O-pairwise, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import (
    DATA,
    PENDING,
    RESOLVED,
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


def _at_most(previous: int, current: int) -> bool:
    return current <= previous


REGISTRY: dict[str, Any] = {**op.OPERATOR_RECIPES, "atMost": lambda _config, _at: _at_most}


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


def test_an_equality_that_is_not_callable_is_refused() -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="function"):
        op.distinct_until_changed(g, g.state(name="s"), 3)


def test_a_recipe_without_an_equality_is_refused() -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="equality"):
        op.distinct_until_changed(g, g.state(name="s"), recipe=Recipe("atMost"))


def test_an_equality_without_a_recipe_is_not_captured() -> None:
    g = Graph()
    op.distinct_until_changed(g, g.state(name="s"), _at_most, name="d")
    with pytest.raises(GraphReflyCheckpointError):
        g.checkpoint()


def test_a_restored_distinct_compares_a_structured_value_by_python_equality() -> None:
    # O-distinctUntilChanged recovery: what it compares against is kept, and == holds for a
    # list read back from the checkpoint.
    g = Graph()
    s = g.state(name="s")
    sink(op.distinct_until_changed(g, s, name="d"))
    s.set([1, 2])

    r = restored(g)
    seen = sink(r.find("d"))
    found(r, "s").set([1, 2])
    found(r, "s").set([1, 3])
    assert seen == [
        ((START,), (DATA, [1, 2])),
        ((PENDING,), (RESOLVED,)),
        ((PENDING,), (DATA, [1, 3])),
    ]


def test_a_restored_distinct_keeps_its_equality() -> None:
    g = Graph()
    s = g.state(name="s")
    sink(op.distinct_until_changed(g, s, _at_most, name="d", recipe=Recipe("atMost")))
    s.set(5)

    r = restored(g)
    seen = sink(r.find("d"))
    found(r, "s").set(4)
    found(r, "s").set(6)
    assert seen[1:] == [((PENDING,), (RESOLVED,)), ((PENDING,), (DATA, 6))]


def test_a_restored_pairwise_keeps_its_previous_value() -> None:
    g = Graph()
    s = g.state(name="s")
    sink(op.pairwise(g, s, name="p"))
    s.set(1)

    r = restored(g)
    seen = sink(r.find("p"))
    found(r, "s").set(2)
    assert seen == [((START,),), ((PENDING,), (DATA, [1, 2]))]
