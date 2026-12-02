"""take, skip, takeWhile, first and last: what their traces cannot show (O-take, O-skip,
O-takeWhile, O-first, O-last, https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import (
    COMPLETE,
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


def _even(value: int) -> bool:
    return value % 2 == 0


REGISTRY: dict[str, Any] = {**op.OPERATOR_RECIPES, "even": lambda _config, _at: _even}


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


@pytest.mark.parametrize("operator", [op.take, op.skip])
@pytest.mark.parametrize("n", [-1, 1.5, True, "2", None])
def test_an_n_that_is_not_a_count_is_refused(operator: Any, n: object) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="n must be"):
        operator(g, g.state(name="s"), n)


@pytest.mark.parametrize("operator", [op.take_while, op.first, op.last])
def test_a_predicate_that_is_not_callable_is_refused(operator: Any) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="function"):
        operator(g, g.state(name="s"), 3)


@pytest.mark.parametrize("operator", [op.first, op.last])
def test_a_recipe_without_a_predicate_is_refused(operator: Any) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="predicate"):
        operator(g, g.state(name="s"), recipe=Recipe("even"))


@pytest.mark.parametrize("operator", [op.take_while, op.first, op.last])
def test_a_predicate_without_a_recipe_is_not_captured(operator: Any) -> None:
    g = Graph()
    operator(g, g.state(name="s"), _even, name="x")
    with pytest.raises(GraphReflyCheckpointError):
        g.checkpoint()


def test_take_zero_completes_on_activation_on_a_source_that_holds_nothing() -> None:
    g = Graph()
    seen = sink(op.take(g, g.state(name="s"), 0, name="t"))
    assert seen == [((START,), (COMPLETE,))]


def test_restored_take_and_skip_keep_their_counts() -> None:
    g = Graph()
    s = g.state(name="s")
    sink(op.take(g, s, 2, name="t"))
    sink(op.skip(g, s, 2, name="k"))
    s.set(1)

    r = restored(g)
    seen_t, seen_k = sink(r.find("t")), sink(r.find("k"))
    found(r, "s").set(2)
    found(r, "s").set(3)
    assert seen_t == [((START,), (DATA, 1)), ((PENDING,), (DATA, 2), (COMPLETE,))]
    assert seen_k == [((START,),), ((PENDING,), (RESOLVED,)), ((PENDING,), (DATA, 3))]


def test_restored_first_and_last_keep_their_predicates_and_last_its_candidate() -> None:
    g = Graph()
    s = g.state(name="s")
    sink(op.first(g, s, name="f"))
    sink(op.last(g, s, _even, name="l", recipe=Recipe("even")))
    s.set(2)

    r = restored(g)
    seen_l = sink(r.find("l"))
    found(r, "s").set(3)
    found(r, "s").complete()
    assert seen_l == [((START,),), ((PENDING,), (RESOLVED,)), ((PENDING,), (DATA, 2), (COMPLETE,))]
    assert r.definition(r.find("f")).recipe == Recipe("operators.first", {"p": None})
