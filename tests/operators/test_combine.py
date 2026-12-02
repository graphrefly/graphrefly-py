"""The combine family: what its traces cannot show (https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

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


@pytest.mark.parametrize("operator", [op.merge, op.zip, op.concat, op.race])
def test_an_input_given_twice_is_refused(operator: Any) -> None:
    g = Graph()
    a = g.state(name="a")
    with pytest.raises(GraphReflyValueError, match="distinct"):
        operator(g, [a, a])


@pytest.mark.parametrize("operator", [op.merge, op.zip, op.concat, op.race])
def test_no_inputs_is_refused(operator: Any) -> None:
    with pytest.raises(GraphReflyValueError, match="at least one"):
        operator(Graph(), [])


def test_with_latest_from_refuses_its_primary_among_the_others_and_no_others() -> None:
    g = Graph()
    p = g.state(name="p")
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="distinct"):
        op.with_latest_from(g, p, [s, p])
    with pytest.raises(GraphReflyValueError, match="at least one"):
        op.with_latest_from(g, p, [])


def test_concat_refuses_a_source_of_another_graph() -> None:
    g = Graph()
    other = Graph().state(name="x")
    a = g.state(name="a")
    with pytest.raises(GraphReflyValueError):
        op.concat(g, [a, other])


def test_each_has_a_recipe_of_its_own() -> None:
    g = Graph()
    a = g.state(name="a")
    b = g.state(name="b")
    refs = {
        op.merge(g, [a, b]).name: "operators.merge",
        op.zip(g, [a, b]).name: "operators.zip",
        op.concat(g, [a, b]).name: "operators.concat",
        op.race(g, [a, b]).name: "operators.race",
        op.with_latest_from(g, a, [b]).name: "operators.withLatestFrom",
    }
    for name, ref in refs.items():
        node = g.find(name)
        assert node is not None
        recipe = g.definition(node).recipe
        assert recipe is not None and recipe.ref == ref
    concat = g.find("concat")
    assert concat is not None
    assert g.definition(concat).recipe.config == {"sources": ["a", "b"]}  # type: ignore[union-attr]


def test_restore_keeps_zip_queues_concat_position_and_race_selection() -> None:
    g = Graph()
    a, b = g.state(name="a"), g.state(name="b")
    c1, c2 = g.state(name="c1"), g.state(name="c2")
    d, e = g.state(name="d"), g.state(name="e")
    op.zip(g, [a, b], name="z")
    op.concat(g, [c1, c2], name="x")
    op.race(g, [d, e], name="r")
    for name in ("z", "x", "r"):
        node = g.find(name)
        assert node is not None
        sink(node)
    a.set(1)
    c1.complete()
    e.set("e1")

    r = round_trip(g)
    z, x, race = (r.find(name) for name in ("z", "x", "r"))
    assert z is not None and x is not None and race is not None
    seen_z, seen_x, seen_r = sink(z), sink(x), sink(race)
    assert seen_x[-1] == (("START",),)
    assert seen_r[-1] == (("START",), ("DATA", "e1"))
    r.find("b").set(10)  # type: ignore[union-attr]
    assert seen_z[-1] == (("PENDING",), ("DATA", [1, 10]))
    r.find("c2").set(5)  # type: ignore[union-attr]
    assert seen_x[-1] == (("PENDING",), ("DATA", 5))
    before = len(seen_r)
    r.find("d").set("d1")  # type: ignore[union-attr]
    assert len(seen_r) == before
