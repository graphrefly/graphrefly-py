"""The recover family: what its traces cannot show (https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import (
    Graph,
    ManualClock,
    Recipe,
    RecipeContext,
    RetryPolicy,
    restartable_of,
    restore_graph,
)
from graphrefly import operators as op
from graphrefly.exceptions import GraphReflyValueError


def sink(node: Any) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []
    node.subscribe(seen.append)
    return seen


def double_unless_3(value: int) -> int:
    if value == 3:
        msg = "three"
        raise ValueError(msg)
    return value * 2


def map_inner(g: Graph, deps: list[Any], name: str) -> Any:
    return op.map(g, deps[0], double_unless_3, name=name, recipe=Recipe("test.double"))


def registry(handled: list[object]) -> dict[str, Any]:
    def fallback(_config: object, at: RecipeContext) -> Any:
        def handler(error: object) -> Any:
            handled.append(error)
            return at.graph.find("F")

        return handler

    return {
        **op.OPERATOR_RECIPES,
        "test.double": lambda _config, _at: double_unless_3,
        "test.fallback": fallback,
    }


def round_trip(g: Graph, handled: list[object], clock: ManualClock) -> Graph:
    saved: dict[str, Any] = json.loads(json.dumps(g.checkpoint()))
    return restore_graph(saved, registry=registry(handled), clock=clock)


# ---- build-time refusals ---------------------------------------------------------------------


def test_a_handler_that_is_not_callable_is_refused() -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match="function"):
        op.catch_error(g, g.state(name="s"), "not a function")


@pytest.mark.parametrize("operator", [op.retry, op.repeat])
def test_an_inner_builder_that_places_no_node_is_refused(operator: Any) -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="exactly one node"):
        operator(g, [s], lambda _g, deps, _name: deps[0], name="x")


@pytest.mark.parametrize("operator", [op.retry, op.repeat])
def test_an_inner_builder_that_places_its_node_elsewhere_is_refused(operator: Any) -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="x/inner"):
        operator(g, [s], lambda g_, deps, _name: op.map(g_, deps[0], abs, name="y"), name="x")


@pytest.mark.parametrize("operator", [op.retry, op.repeat])
def test_an_inner_builder_that_places_a_state_is_refused(operator: Any) -> None:
    """A restart renews the inner's instance (R-restart@3), and a state has none to renew."""

    g = Graph()
    a = g.state(name="a")
    with pytest.raises(GraphReflyValueError, match="exactly one node, a computed one, at r/inner"):
        operator(g, [a], lambda g_, _deps, name: g_.state(7, name=name), name="r")
    assert g.find("r") is None


@pytest.mark.parametrize("operator", [op.retry, op.repeat])
def test_an_inner_builder_that_places_two_nodes_is_refused(operator: Any) -> None:
    def two(g_: Graph, deps: list[Any], name: str) -> Any:
        first = op.map(g_, deps[0], abs, name=f"{name}-first")
        return op.map(g_, first, abs, name=name)

    g = Graph()
    with pytest.raises(GraphReflyValueError, match="exactly one node"):
        operator(g, [g.state(name="s")], two, name="x")


@pytest.mark.parametrize("operator", [op.retry, op.repeat])
def test_an_inner_builder_that_is_not_callable_or_no_deps_is_refused(operator: Any) -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="function"):
        operator(g, [s], "not a function")
    with pytest.raises(GraphReflyValueError, match="one dependency"):
        operator(g, [], map_inner)
    with pytest.raises(GraphReflyValueError, match="distinct"):
        operator(g, [s, s], map_inner)


def test_a_retry_that_waits_needs_a_graph_with_a_clock() -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="clock"):
        op.retry(g, [s], map_inner, max_attempts=2, initial_ms=10)
    with pytest.raises(GraphReflyValueError, match="clock"):
        op.repeat(g, [s], map_inner, 2, RetryPolicy(max_attempts=2, initial_ms=10))
    op.retry(g, [s], map_inner, max_attempts=2)  # no delay: no clock needed


@pytest.mark.parametrize(
    "policy",
    [{"max_attempts": 0}, {"initial_ms": -1}, {"factor": 0.5}, {"max_ms": -1}],
)
def test_a_retry_policy_out_of_range_is_refused(policy: dict[str, Any]) -> None:
    g = Graph(clock=ManualClock())
    with pytest.raises(GraphReflyValueError):
        op.retry(g, [g.state(name="s")], map_inner, **policy)


@pytest.mark.parametrize(("rounds", "retry"), [(0, None), (True, None), (2, {"max_attempts": 2})])
def test_repeat_refuses_rounds_that_are_no_count_and_a_policy_that_is_none(
    rounds: Any, retry: Any
) -> None:
    g = Graph(clock=ManualClock())
    with pytest.raises(GraphReflyValueError):
        op.repeat(g, [g.state(name="s")], map_inner, rounds, retry)


# ---- the handle and the recipes --------------------------------------------------------------


@pytest.mark.parametrize("operator", [op.retry, op.repeat])
def test_restartable_of_gives_the_owner_handle(operator: Any) -> None:
    g = Graph()
    s = g.state(1, name="s")
    owner = operator(g, [s], map_inner, name="x")
    handle = restartable_of(g, "x")
    assert handle.node is g.find("x") and owner.name == "x"
    assert handle.inner.name == "x/inner"
    seen, inner_seen = sink(owner), sink(handle.inner)
    assert seen[-1] == (("START",), ("DATA", 2))
    handle.restart()  # a new attempt: a new instance of the inner
    assert inner_seen[-1] == (("START",), ("DATA", 2))


def test_the_owner_has_a_recipe_only_when_its_inner_has_one() -> None:
    g = Graph()
    s = g.state(name="s")
    bare = op.retry(g, [s], lambda g_, deps, name: op.map(g_, deps[0], abs, name=name))
    assert g.definition(bare).recipe is None
    kept = op.repeat(g, [s], map_inner, 3).name
    recipe = g.definition(g.find(kept)).recipe  # type: ignore[arg-type]
    assert recipe is not None and recipe.ref == "restart.owner"
    assert recipe.config["rounds"] == 3  # type: ignore[index]


def test_a_retry_restored_while_it_waited_waits_its_delay_again_in_full() -> None:
    clock = ManualClock()
    g = Graph(clock=clock)
    s = g.state(name="s")
    sink(op.retry(g, [s], map_inner, max_attempts=2, initial_ms=100, name="x"))
    s.set(1)
    s.set(3)  # the first attempt fails; the retry waits 100 ms
    clock.advance(60)

    restored_clock = ManualClock()
    r = round_trip(g, [], restored_clock)
    seen = sink(r.find("x"))
    assert seen == [(("START",), ("DATA", 2))]
    r.find("s").set(4)  # type: ignore[union-attr]
    restored_clock.advance(99)
    assert seen[-1] == (("PENDING",), ("RESOLVED",))
    restored_clock.advance(1)
    assert seen[-1] == (("PENDING",), ("DATA", 8))
    assert restartable_of(r, "x").inner.name == "x/inner"


def test_a_catch_error_restored_on_its_replacement_does_not_call_the_handler_again() -> None:
    g = Graph()
    s, f = g.state(name="s"), g.state("f1", name="F")
    handled: list[object] = []

    def handler(error: object) -> Any:
        handled.append(error)
        return f

    sink(op.catch_error(g, s, handler, name="x", recipe=Recipe("test.fallback")))
    s.set(1)
    s.error("bad")
    assert handled == ["bad"]

    again: list[object] = []
    r = round_trip(g, again, ManualClock())
    seen = sink(r.find("x"))
    assert seen == [(("START",), ("DATA", "f1"))]
    r.find("F").set("f2")  # type: ignore[union-attr]
    assert seen[-1] == (("PENDING",), ("DATA", "f2"))
    r.find("F").error("worse")  # type: ignore[union-attr]
    assert seen[-1] == (("PENDING",), ("ERROR", "worse"))
    assert again == []
