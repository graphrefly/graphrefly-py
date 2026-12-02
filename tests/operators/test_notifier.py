"""The notifier family: what its traces cannot show (https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import Graph, restore_graph
from graphrefly import operators as op
from graphrefly.exceptions import GraphReflyValueError


def sink(node: Any) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []
    node.subscribe(seen.append)
    return seen


def round_trip(g: Graph) -> Graph:
    saved: dict[str, Any] = json.loads(json.dumps(g.checkpoint()))
    return restore_graph(saved, registry={**op.OPERATOR_RECIPES})


@pytest.mark.parametrize("operator", [op.sample, op.take_until, op.buffer])
def test_one_node_as_both_inputs_is_refused(operator: Any) -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="distinct"):
        operator(g, s, s)


@pytest.mark.parametrize("n", [0, -1, 1.5, True, "2", None])
def test_buffer_count_refuses_an_n_that_is_not_a_positive_count(n: Any) -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError):
        op.buffer_count(g, s, n)


def test_buffer_count_keeps_n_in_its_recipe() -> None:
    g = Graph()
    node = op.buffer_count(g, g.state(name="s"), 3)
    recipe = g.definition(node).recipe
    assert recipe is not None
    assert (recipe.ref, recipe.config) == ("operators.bufferCount", {"n": 3})


def test_restore_keeps_what_was_pending_and_collected() -> None:
    g = Graph()
    s, n = g.state(name="s"), g.state(name="n")
    c = g.state(name="c")
    for node in (
        op.sample(g, s, n, name="sa"),
        op.buffer(g, s, n, name="b"),
        op.buffer_count(g, c, 3, name="bc"),
        op.take_until(g, s, n, name="u"),
    ):
        sink(node)
    s.set("A")
    c.set(1)
    c.set(2)

    r = round_trip(g)
    seen = {name: sink(r.find(name)) for name in ("sa", "b", "bc", "u")}
    assert seen["u"][-1] == (("START",), ("DATA", "A"))
    r.find("c").set(3)  # type: ignore[union-attr]
    assert seen["bc"][-1] == (("PENDING",), ("DATA", [1, 2, 3]))
    r.find("n").set(1)  # type: ignore[union-attr]
    assert seen["sa"][-1] == (("PENDING",), ("DATA", "A"))
    assert seen["b"][-1] == (("PENDING",), ("DATA", ["A"]))
    assert seen["u"][-1] == (("PENDING",), ("COMPLETE",))
