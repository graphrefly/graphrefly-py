"""R-checkpoint@6: what capture gives of a graph whose every recipe is how its instance was built is
restored. Every public function that builds a node with a recipe has a case here, cold (nothing
subscribed) and live (every node subscribed, then written to).

Compared, the same in every package: the restore succeeds, and the restored graph's capture equals
the first one, each node's record in full and the creation order too. Where a replace moved a
dependency behind its dependent, restore builds it first (R-checkpoint), so there the records are
compared by id. A graph refuses an empty name, so no case has one.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from graphrefly import (
    MODULE_RECIPES,
    Graph,
    ManualClock,
    Node,
    Recipe,
    RetryPolicy,
    State,
    history,
    pausable,
    pausable_of,
    pause_control,
    pullable,
    restartable,
    restore_graph,
)
from graphrefly import operators as op


class _Runner:
    """A runner that keeps the jobs it is given and runs none."""

    def spawn(self, job: Callable[[], Awaitable[None]]) -> object:
        return None


def _forward(ctx: Any) -> None:
    for values in ctx.deps[0].waves:
        if values:
            ctx.down([("DATA", value) for value in values])


def _fail(_value: Any) -> Any:
    raise RuntimeError("no")


def _add(p: Any, q: Any) -> Any:
    return p + q


def _same(value: Any) -> Any:
    return value


def _yes(_value: Any) -> bool:
    return True


def _no(_value: Any) -> bool:
    return False


def _equal(p: Any, q: Any) -> bool:
    return bool(p == q)


def _job(value: Any, _signal: Any) -> Any:
    return value


def _page(_ctx: Any, _params: Any) -> None:
    return None


def _one() -> int:
    return 1


_HOST: dict[str, Callable[..., Any]] = {
    "same": _same,
    "yes": _yes,
    "no": _no,
    "add": _add,
    "equal": _equal,
    "job": _job,
    "page": _page,
    "forward": _forward,
    "fail": _fail,
    "one": _one,
}
_REGISTRY: dict[str, Any] = {
    **op.OPERATOR_RECIPES,
    **MODULE_RECIPES,
    **{ref: lambda _config, _at, f=f: f for ref, f in _HOST.items()},
    "toB": lambda _config, at: lambda _value: at.graph.find("b"),
}


def _node(g: Graph, name: str) -> Node[Any]:
    node = g.find(name)
    assert node is not None
    return node


def _state(g: Graph, name: str) -> State[Any]:
    node = _node(g, name)
    assert isinstance(node, State)
    return node


type Build = Callable[[Graph, Node[Any], Node[Any]], object]


def _higher(build: Callable[..., object], name: str = "op", **options: Any) -> Build:
    """A higher-order operator or catch_error over ``a``, each of its inners ``b``."""

    return lambda g, a, b: build(g, a, lambda _v: b, name=name, recipe=Recipe("toB"), **options)


def _inner(ref: str) -> Callable[[Graph, list[Node[Any]], str], Node[Any]]:
    return lambda g, deps, name: op.map(g, deps[0], _HOST[ref], name=name, recipe=Recipe(ref))


def _sugar(g: Graph, a: Node[Any], _b: Node[Any]) -> None:
    g.producer(_one, "p", recipe=Recipe("one"))
    g.derived([a], _same, "d", recipe=Recipe("same"))
    g.effect([a], _same, "e", recipe=Recipe("same"))
    g.node([a], _forward, "n", recipe=Recipe("forward"))


def _shared_locks(g: Graph, a: Node[Any], b: Node[Any]) -> None:
    control = pause_control(g, "both")
    pausable(g, a, "op", control)
    pausable(g, b, "op2", control)


def _switched(g: Graph, a: Node[Any], b: Node[Any]) -> None:
    bad = op.map(g, a, _fail, name="bad", recipe=Recipe("fail"))
    op.catch_error(g, bad, lambda _e: b, name="op", recipe=Recipe("toB"))


_CASES: dict[str, Build] = {
    "state": lambda g, _a, _b: (g.state({"x": 1}, "s"), g.state(name="unset")),
    "node, producer, derived and effect": _sugar,
    "map": lambda g, a, _b: op.map(g, a, _same, name="op", recipe=Recipe("same")),
    "filter": lambda g, a, _b: op.filter(g, a, _yes, name="op", recipe=Recipe("yes")),
    "tap": lambda g, a, _b: op.tap(g, a, _same, name="op", recipe=Recipe("same")),
    "scan": lambda g, a, _b: op.scan(g, a, _add, 0, name="op", recipe=Recipe("add")),
    "reduce": lambda g, a, _b: op.reduce(g, a, _add, 0, name="op", recipe=Recipe("add")),
    "distinct_until_changed": lambda g, a, _b: op.distinct_until_changed(g, a, name="op"),
    "distinct_until_changed with its own comparison": lambda g, a, _b: op.distinct_until_changed(
        g, a, _equal, name="op", recipe=Recipe("equal")
    ),
    "pairwise": lambda g, a, _b: op.pairwise(g, a, name="op"),
    "take": lambda g, a, _b: op.take(g, a, 9, name="op"),
    "take, ended": lambda g, a, _b: op.take(g, a, 2, name="op"),
    "skip": lambda g, a, _b: op.skip(g, a, 1, name="op"),
    "take_while": lambda g, a, _b: op.take_while(g, a, _yes, name="op", recipe=Recipe("yes")),
    "first": lambda g, a, _b: op.first(g, a, name="op"),
    "first with a predicate": lambda g, a, _b: op.first(g, a, _no, name="op", recipe=Recipe("no")),
    "last": lambda g, a, _b: op.last(g, a, name="op"),
    "last with a predicate": lambda g, a, _b: op.last(g, a, _yes, name="op", recipe=Recipe("yes")),
    "merge": lambda g, a, b: op.merge(g, [a, b], name="op"),
    "with_latest_from": lambda g, a, b: op.with_latest_from(g, a, [b], name="op"),
    "zip": lambda g, a, b: op.zip(g, [a, b], name="op"),
    "concat": lambda g, a, b: op.concat(g, [a, b], name="op"),
    "concat, at its second source": lambda g, a, b: op.concat(g, [a, b], name="op"),
    "race": lambda g, a, b: op.race(g, [a, b], name="op"),
    "sample": lambda g, a, b: op.sample(g, a, b, name="op"),
    "take_until": lambda g, a, _b: op.take_until(g, a, g.state(name="stop"), name="op"),
    "buffer": lambda g, a, b: op.buffer(g, a, b, name="op"),
    "buffer_count": lambda g, a, _b: op.buffer_count(g, a, 3, name="op"),
    "valve": lambda g, a, b: op.valve(g, a, b, name="op"),
    "pause": lambda g, a, _b: op.pause(g, a, g.state(["l"], "locks"), name="op"),
    "switch_map": _higher(op.switch_map),
    "switch_map, its name a path": _higher(op.switch_map, "x/inner0/y"),
    "switch_map, its name two lines": _higher(op.switch_map, "x\ny"),
    "merge_map": _higher(op.merge_map),
    "merge_map, bounded": _higher(op.merge_map, capacity=1),
    "concat_map": _higher(op.concat_map),
    "exhaust_map": _higher(op.exhaust_map),
    "catch_error": _higher(op.catch_error),
    "catch_error, switched": _switched,
    "latest_async": lambda g, a, _b: op.latest_async(g, a, _job, name="op", recipe=Recipe("job")),
    "debounce": lambda g, a, _b: op.debounce(g, a, 5, name="op"),
    "throttle": lambda g, a, _b: op.throttle(g, a, 5, name="op"),
    "audit_time": lambda g, a, _b: op.audit_time(g, a, 5, name="op"),
    "delay": lambda g, a, _b: op.delay(g, a, 5, name="op"),
    "buffer_time": lambda g, a, _b: op.buffer_time(g, a, 5, name="op"),
    "timeout": lambda g, a, _b: op.timeout(g, a, 5, name="op"),
    "retry": lambda g, a, _b: op.retry(g, [a], _inner("same"), max_attempts=2, name="op"),
    "retry, waiting": lambda g, a, _b: op.retry(
        g, [a], _inner("fail"), max_attempts=9, initial_ms=1000, name="op"
    ),
    "repeat": lambda g, a, _b: op.repeat(
        g, [a], lambda g, deps, name: op.take(g, deps[0], 1, name=name), rounds=2, name="op"
    ),
    "pausable": lambda g, a, _b: pausable(g, a, "op"),
    "pausable, its locks held": lambda g, a, _b: pausable(g, a, "op"),
    "two pausables sharing their locks": _shared_locks,
    "history": lambda g, a, _b: history(g, a, 2, "op"),
    "pullable": lambda g, a, _b: pullable(g, a, _page, "op", recipe=Recipe("page")),
    "restartable": lambda g, a, _b: restartable(
        g, [a], _forward, "op", recipe=Recipe("forward"), rounds=2, retry=RetryPolicy(2)
    ),
}
#: What a live graph does besides the writes to ``a`` and ``b``.
_DRIVES: dict[str, Callable[[Graph], object]] = {
    "concat, at its second source": lambda g: _state(g, "a").complete(),
    "pausable, its locks held": lambda g: pausable_of(g, "op").pause("l"),
}


def _built(name: str, how: str) -> Graph:
    g = Graph(runner=_Runner(), clock=ManualClock(), report=lambda _report: None)
    a = g.state(1, "a")
    b = g.state(2, "b")
    _CASES[name](g, a, b)
    if how == "live":
        _live(g, [row["id"] for row in g.describe()])
        a.set(3)
        b.set(4)
        _DRIVES.get(name, lambda _g: None)(g)
    return g


def _live(g: Graph, names: list[str]) -> None:
    for name in names:
        _node(g, name).subscribe(lambda _arrays: None)


def _round_trip(g: Graph) -> tuple[Any, Any]:
    """Capture, restore, capture again; gives both captures as JSON text reads them."""

    first = json.loads(json.dumps(g.checkpoint()))
    restored = restore_graph(first, registry=_REGISTRY, runner=_Runner(), clock=ManualClock())
    return first, json.loads(json.dumps(restored.checkpoint()))


def _by_id(checkpoint: Any) -> dict[str, Any]:
    return {node["id"]: node for node in checkpoint["nodes"]}


def test_every_built_in_recipe_is_in_a_case() -> None:
    built = set()
    for name in _CASES:
        for how in ("cold", "live"):
            for node in _built(name, how).checkpoint()["nodes"]:
                recipe = node.get("recipe")
                if recipe is not None:
                    built.add(recipe["ref"])
    assert {*op.OPERATOR_RECIPES, *MODULE_RECIPES} - built == set()


@pytest.mark.parametrize("how", ["cold", "live"])
@pytest.mark.parametrize("name", list(_CASES))
def test_every_build_function_captured_restored_and_captured_again(name: str, how: str) -> None:
    first, second = _round_trip(_built(name, how))
    assert second == first


@pytest.mark.parametrize("how", ["cold", "live"])
def test_a_node_replaced_by_another_definition_over_a_node_made_after_it(how: str) -> None:
    g = Graph()
    a = g.state(1, "a")
    op.pairwise(g, a, name="x")
    later = op.distinct_until_changed(g, a, name="later")
    own = g.definition(op.take(g, a, 5, name="own"))
    assert own.callback is not None
    g.replace(_node(g, "x"), [later], own.callback, setup=own.setup, recipe=own.recipe)
    if how == "live":
        _live(g, ["x"])
        a.set(2)
    first, second = _round_trip(g)
    assert _by_id(second) == _by_id(first)


def test_a_chain_deeper_than_the_call_stack_each_dependency_made_after_its_dependent() -> None:
    depth = 12_000
    g = Graph()
    a = g.state(1, "a")
    nodes = [op.pairwise(g, a, name=f"n{i}") for i in range(depth)]
    own = g.definition(nodes[0])
    assert own.callback is not None
    for node, dependency in zip(nodes, nodes[1:], strict=False):
        g.replace(node, [dependency], own.callback, setup=own.setup, recipe=own.recipe)
    first, second = _round_trip(g)
    assert len(first["nodes"]) == depth + 1
    assert _by_id(second) == _by_id(first)
