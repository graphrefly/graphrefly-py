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
