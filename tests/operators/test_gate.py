"""The gate family: what its traces cannot show (https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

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


@pytest.mark.parametrize("operator", [op.valve, op.pause])
def test_one_node_as_both_inputs_is_refused(operator: Any) -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="distinct"):
        operator(g, s, s)


def test_each_has_a_recipe_of_its_own() -> None:
    g = Graph()
    s, c = g.state(name="s"), g.state(name="c")
    for node, ref in (
        (op.valve(g, s, c), "operators.valve"),
        (op.pause(g, s, c), "operators.pause"),
    ):
        recipe = g.definition(node).recipe
        assert recipe is not None and recipe.ref == ref


def test_restore_keeps_what_a_pause_held_and_where_a_valve_is() -> None:
    g = Graph()
    s, locks = g.state(name="s"), g.state(["L"], name="locks")
    v, open_ = g.state(name="v"), g.state(True, name="open")
    sink(op.pause(g, s, locks, name="p"))
    sink(op.valve(g, v, open_, name="vl"))
    s.set(1)
    s.set(2)

    r = round_trip(g)
    seen_p, seen_v = sink(r.find("p")), sink(r.find("vl"))
    assert seen_p[-1] == (("START",),)
    r.find("locks").set([])  # type: ignore[union-attr]
    assert seen_p[-2:] == [(("PENDING",), ("DATA", 1)), (("PENDING",), ("DATA", 2))]
    r.find("v").set(7)  # type: ignore[union-attr]
    assert seen_v[-1] == (("PENDING",), ("DATA", 7))
