"""The time operators: what the canonical traces cannot show (https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

The traces run their behavior on a ManualClock; these hold the build-time refusals, the
default names and recipes, and a restore that needs a clock.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from graphrefly import Graph, ManualClock, Message, asyncio_clock, restore_graph
from graphrefly import operators as op
from graphrefly.exceptions import GraphReflyRestoreError, GraphReflyValueError

TIME_OPERATORS = [
    (op.debounce, "debounce"),
    (op.throttle, "throttle"),
    (op.audit_time, "auditTime"),
    (op.delay, "delay"),
    (op.buffer_time, "bufferTime"),
    (op.timeout, "timeout"),
]


@pytest.mark.parametrize(("operator", "contract"), TIME_OPERATORS)
@pytest.mark.parametrize("ms", [0, -5, 1.5, 100.0, True, "100", None])
def test_ms_that_is_not_a_positive_integer_is_refused(
    operator: Any, contract: str, ms: object
) -> None:
    g = Graph(clock=ManualClock())
    s = g.state(1, name="s")
    with pytest.raises(GraphReflyValueError, match="ms is a positive integer"):
        operator(g, s, ms)
    assert g.find(contract) is None


@pytest.mark.parametrize(("operator", "contract"), TIME_OPERATORS)
def test_a_graph_without_a_clock_refuses_a_time_operator(operator: Any, contract: str) -> None:
    g = Graph()
    s = g.state(1, name="s")
    with pytest.raises(GraphReflyValueError, match="clock"):
        operator(g, s, 100)
    assert g.find(contract) is None


@pytest.mark.parametrize(("operator", "contract"), TIME_OPERATORS)
def test_default_name_and_recipe(operator: Any, contract: str) -> None:
    g = Graph(clock=ManualClock())
    s = g.state(1, name="s")
    node = operator(g, s, 100)
    assert node.name == contract
    recipe = g.definition(node).recipe
    assert recipe is not None
    assert (recipe.ref, recipe.config) == (f"operators.{contract}", {"ms": 100})


def test_restore_needs_a_clock_and_restarts_the_pending_interval_in_full() -> None:
    g = Graph(clock=ManualClock())
    s = g.state(name="s")
    x = op.debounce(g, s, 100, name="x")
    with x.subscribe(lambda _array: None):
        s.set(1)
        checkpoint = g.checkpoint()

    with pytest.raises(GraphReflyRestoreError, match="clock"):
        restore_graph(checkpoint, registry=op.OPERATOR_RECIPES)

    clock = ManualClock()
    restored = restore_graph(checkpoint, registry=op.OPERATOR_RECIPES, clock=clock)
    seen: list[Message[Any]] = []
    node = restored.find("x")
    assert node is not None
    with node.subscribe(seen.extend):
        clock.advance(99)
        assert ("DATA", 1) not in seen
        clock.advance(1)
    assert ("DATA", 1) in seen


def test_debounce_on_an_asyncio_clock_fires_on_the_graph_thread() -> None:
    async def main() -> list[Message[Any]]:
        g = Graph(clock=asyncio_clock())
        s = g.state(name="s")
        x = op.debounce(g, s, 1)
        seen: list[Message[Any]] = []
        with x.subscribe(seen.extend):
            s.set(1)
            s.set(2)
            for _ in range(100):
                if ("DATA", 2) in seen:
                    break
                await asyncio.sleep(0.005)
        return seen

    seen = asyncio.run(main())
    assert [m for m in seen if m[0] == "DATA"] == [("DATA", 2)]
