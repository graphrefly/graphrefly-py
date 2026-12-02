"""The higher-order family: what its traces cannot show (https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import Graph, ManualClock, Recipe, RecipeContext, restore_graph
from graphrefly import operators as op
from graphrefly.exceptions import GraphReflyValueError

HIGHER_ORDER = [op.switch_map, op.merge_map, op.concat_map, op.exhaust_map]


def sink(node: Any) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []
    node.subscribe(seen.append)
    return seen


def follow_registry(calls: list[object]) -> dict[str, Any]:
    """A registry whose ``test.follow`` returns the node its argument names, and records it."""

    def factory(_config: object, at: RecipeContext) -> Any:
        def follow(value: object) -> Any:
            calls.append(value)
            return at.graph.find(str(value))

        return follow

    return {**op.OPERATOR_RECIPES, "test.follow": factory}


def round_trip(g: Graph, calls: list[object]) -> Graph:
    saved: dict[str, Any] = json.loads(json.dumps(g.checkpoint()))
    return restore_graph(saved, registry=follow_registry(calls), clock=ManualClock())


@pytest.mark.parametrize("operator", HIGHER_ORDER)
def test_a_project_that_is_not_callable_is_refused(operator: Any) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="function"):
        operator(g, g.state(name="o"), "not a function")


@pytest.mark.parametrize("capacity", [0, -1, 1.5, True, "2"])
def test_a_merge_map_capacity_that_is_not_a_positive_integer_is_refused(capacity: Any) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="capacity"):
        op.merge_map(g, g.state(name="o"), g.find, capacity)


@pytest.mark.parametrize("operator", HIGHER_ORDER)
def test_a_node_of_another_graph_is_no_node_of_this_one(operator: Any) -> None:
    g, other = Graph(), Graph()
    foreign = other.state(1, name="A")
    o = g.state(name="o")
    seen = sink(operator(g, o, lambda _v: foreign))
    o.set("A")
    assert seen[-1][-1][0] == "ERROR"


@pytest.mark.parametrize(
    ("operator", "ref"),
    [
        (op.switch_map, "operators.switchMap"),
        (op.merge_map, "operators.mergeMap"),
        (op.concat_map, "operators.concatMap"),
        (op.exhaust_map, "operators.exhaustMap"),
    ],
)
def test_a_recipe_is_kept_only_with_one_for_project(operator: Any, ref: str) -> None:
    g = Graph()
    o = g.state(name="o")
    assert g.definition(operator(g, o, g.find)).recipe is None
    recipe = g.definition(operator(g, o, g.find, recipe=Recipe("test.follow"))).recipe
    assert recipe is not None and recipe.ref == ref
    assert recipe.config["project"] == {"ref": "test.follow", "config": None}  # type: ignore[index]


def test_a_restored_switch_map_follows_its_inner_without_calling_project() -> None:
    g = Graph()
    a, _b, o = g.state("a1", name="A"), g.state("b1", name="B"), g.state(name="o")
    sink(op.switch_map(g, o, g.find, name="x", recipe=Recipe("test.follow")))
    o.set("A")
    a.set("a2")

    calls: list[object] = []
    r = round_trip(g, calls)
    seen = sink(r.find("x"))
    assert seen == [(("START",), ("DATA", "a2"))]
    assert calls == []
    r.find("A").set("a3")  # type: ignore[union-attr]
    assert seen[-1] == (("PENDING",), ("DATA", "a3"))
    r.find("o").set("B")  # type: ignore[union-attr]
    assert calls == ["B"]
    assert seen[-1] == (("PENDING",), ("DATA", "b1"))
    r.find("A").set("a4")  # type: ignore[union-attr]
    assert seen[-1] == (("PENDING",), ("DATA", "b1"))


def test_a_restored_merge_map_keeps_its_capacity_and_waiting_values() -> None:
    g = Graph()
    a, _b, o = g.state("a1", name="A"), g.state("b1", name="B"), g.state(name="o")
    sink(op.merge_map(g, o, g.find, 1, name="x", recipe=Recipe("test.follow")))
    o.set("A")
    o.set("B")  # waits: the capacity is one
    a.set("a2")

    calls: list[object] = []
    r = round_trip(g, calls)
    seen = sink(r.find("x"))
    assert seen == [(("START",), ("DATA", "a2"))]
    r.find("A").complete()  # type: ignore[union-attr]
    assert calls == ["B"]
    assert seen[-1] == (("PENDING",), ("DATA", "b1"))
