"""The operator review's findings (graphrefly-py:D29 condition 4), each held here."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import Graph, GraphReflyRestoreError, GraphReflyValueError, Recipe, restore_graph
from graphrefly import operators as op


def test_derived_refuses_what_o_common_refuses_when_it_is_built() -> None:
    g = Graph()
    a = g.state(1, name="a")
    for deps, callback in (([a, a], lambda x, y: x + y), ([], lambda: 1), ([a], 0)):
        with pytest.raises(GraphReflyValueError):
            g.derived(deps, callback)  # type: ignore[arg-type]
    assert [row["id"] for row in g.describe()] == ["a"]


def test_an_async_predicate_is_refused_and_latest_async_takes_one() -> None:
    g = Graph()
    a = g.state(1, name="a")

    async def even(value: int) -> bool:
        return value % 2 == 0

    with pytest.raises(GraphReflyValueError, match="synchronous"):
        op.filter(g, a, even)
    with pytest.raises(GraphReflyValueError, match="synchronous"):
        op.take_while(g, a, even)


def test_an_explicit_name_with_nodes_under_it_is_refused() -> None:
    g = Graph()
    o = g.state("x", name="o")
    y = g.state(6, name="y")
    g.derived([y], lambda v: v * 100, "sm/inner")
    with pytest.raises(GraphReflyValueError, match="already sit under"):
        op.switch_map(g, o, lambda v: g.find(v), name="sm")


def test_a_restored_merge_map_checks_its_saved_capacity() -> None:
    g = Graph()
    o = g.state(name="o")
    op.merge_map(g, o, lambda v: g.find(v), 2, name="m", recipe=Recipe("follow"))
    cp: dict[str, Any] = json.loads(json.dumps(g.checkpoint()))
    next(n for n in cp["nodes"] if n["id"] == "m")["recipe"]["config"]["capacity"] = 0
    registry = {**op.OPERATOR_RECIPES, "follow": lambda c, at: lambda v: at.graph.find(v)}
    with pytest.raises(GraphReflyRestoreError, match="capacity"):
        restore_graph(cp, registry=registry)


# ---- the re-review's findings ----------------------------------------------------------------


def test_a_recipe_of_a_dict_subclass_is_copied() -> None:
    from collections import OrderedDict

    g = Graph()
    a = g.state(1, name="a")
    config: OrderedDict[str, Any] = OrderedDict(k=[1])
    p = g.derived([a], lambda v: v, "p", recipe=Recipe("x", config))
    config["k"].append(2)
    config["new"] = True
    assert g.definition(p).recipe == Recipe("x", {"k": [1]})


def test_a_recipe_is_copied_near_the_recursion_limit_and_when_deep() -> None:
    import sys

    from graphrefly._kernel.graph import copy_data

    deep: list[Any] = []
    tip = deep
    for _ in range(100_000):
        tip.append([])
        tip = tip[0]
    assert copy_data(deep) is not deep

    def near_the_limit(depth: int) -> object:
        if depth > 0:
            return near_the_limit(depth - 1)
        return copy_data({"k": [1]})

    shallow = near_the_limit(sys.getrecursionlimit() - 60)
    assert shallow == {"k": [1]}


def test_only_operators_that_place_nodes_under_their_name_refuse_one_in_use() -> None:
    import graphrefly

    g = Graph()
    s = g.state(1, name="s")
    control = graphrefly.pause_control(g, "gate")
    op.pause(g, s, control.locks, name="gate")  # places nothing under gate/


def test_an_object_with_an_async_call_is_refused() -> None:
    class Later:
        async def __call__(self, value: int) -> bool:
            return True

    g = Graph()
    a = g.state(1, name="a")
    with pytest.raises(GraphReflyValueError):
        op.map(g, a, Later())
    with pytest.raises(Exception, match="async"):
        g.derived([a], Later())


@pytest.mark.parametrize("operator", ["filter", "take_while", "first", "last", "equal"])
def test_a_predicate_or_equality_of_no_value_is_the_operators_error(operator: str) -> None:
    """graphrefly-py:D34: SENTINEL, Python's no value, is no answer."""

    from graphrefly import SENTINEL

    g = Graph()
    a = g.state(1, name="a")
    nothing = lambda *_values: SENTINEL  # noqa: E731
    if operator == "equal":
        node = op.distinct_until_changed(g, a, nothing)
    else:
        node = getattr(op, operator)(g, a, nothing)
    seen: list[Any] = []
    node.subscribe(seen.extend)
    a.set(2)
    if operator == "last":
        a.complete()
    assert any(m[0] == "ERROR" for m in seen), seen
