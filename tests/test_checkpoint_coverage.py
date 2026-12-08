"""What a checkpoint does with the host-source and wire factories (graphrefly-py:D39).

None of the ten is restorable: each is refused at capture as ``not restorable: <id>:
<reason>``. A transport source says that a live connection is not restored; the others
give the general reasons of R-checkpoint@3.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

import pytest

import graphrefly as api
from graphrefly import (
    DATA,
    Ctx,
    Graph,
    GraphReflyCheckpointError,
    GraphReflyError,
    ManualClock,
    Node,
    Recipe,
    restore_graph,
)
from graphrefly import operators as op
from graphrefly._kernel import KernelError

LIVE = "a live connection is not restored"
LOCAL = "local-only, built or replaced without a recipe"
RETAINED = "its retained values are not JSON"
PRIVATE = "its private state is not JSON"
REQUIRED = "this graph requires a recipe on every computed node"


class StepRunner:
    """Keeps each job until ``run``, which finishes them on the calling thread."""

    def __init__(self) -> None:
        self.jobs: list[Callable[[], Coroutine[Any, Any, None]]] = []

    def spawn(self, job: Callable[[], Coroutine[Any, Any, None]]) -> None:
        self.jobs.append(job)

    def run(self) -> None:
        jobs, self.jobs = self.jobs, []
        for job in jobs:
            asyncio.run(job())


class Driver:
    """An HTTP driver that answers at once and reads no network."""

    def __init__(self) -> None:
        self.calls = 0

    async def request(self, request: api.HttpRequest) -> api.HttpResponse:
        self.calls += 1
        return api.HttpResponse(200, (), b"ok")

    def stream(self, request: api.HttpRequest) -> AsyncIterator[Any]:
        self.calls += 1

        async def events() -> AsyncIterator[Any]:
            head = api.HttpStreamHead(200, (("content-type", "text/event-stream"),))
            yield api.HttpStreamHeadEvent(head)
            yield api.HttpStreamChunkEvent(b"data: hi\n\n")

        return events()


def graph() -> tuple[Graph, StepRunner]:
    runner = StepRunner()
    return Graph(runner=runner, clock=ManualClock()), runner


def refused(g: Graph) -> str:
    with pytest.raises(GraphReflyCheckpointError) as caught:
        g.checkpoint()
    return str(caught.value)


def hold(*nodes: Node[Any]) -> None:
    for node in nodes:
        node.subscribe(lambda arrays: None)


async def seven() -> int:
    return 7


async def one_value() -> AsyncIterator[int]:
    yield 1


async def double(value: int) -> int:
    return value * 2


def http(g: Graph) -> Node[Any]:
    return api.from_http(g, "https://example.test", driver=Driver(), name="x")


def sse(g: Graph) -> Node[Any]:
    return api.from_sse(g, "https://example.test", stream_driver=Driver(), name="x")


def frames(g: Graph) -> Node[Any]:
    return api.frame_source(g, lambda deliver: None, name="x")


TRANSPORT = [("from_http", http), ("from_sse", sse), ("frame_source", frames)]
BUILD = pytest.mark.parametrize("build", [b for _, b in TRANSPORT], ids=[n for n, _ in TRANSPORT])


# ---- transport sources: a live connection is not restored (D39 (1) to (4)) ------------


@BUILD
def test_a_transport_source_is_refused_as_a_live_connection(
    build: Callable[[Graph], Node[Any]],
) -> None:
    g, _ = graph()
    build(g)
    assert refused(g) == f"not restorable: x: {LIVE}"


def test_a_frame_source_that_holds_a_json_frame_is_still_a_live_connection() -> None:
    g, _ = graph()
    delivers: list[Callable[[object], None]] = []

    def open_transport(deliver: Callable[[object], None]) -> None:
        delivers.append(deliver)

    node = api.frame_source(g, open_transport, name="x")
    hold(node)
    delivers[0]("frame")
    assert node.cache() == "frame"
    assert refused(g) == f"not restorable: x: {LIVE}"


@pytest.mark.parametrize("build", [http, sse], ids=["from_http", "from_sse"])
def test_what_is_not_json_is_named_before_the_live_connection(
    build: Callable[[Graph], Node[Any]],
) -> None:
    g, runner = graph()
    node = build(g)
    hold(node)
    runner.run()
    assert node.has_value
    assert refused(g) == f"not restorable: x: {RETAINED}"


@BUILD
def test_a_transport_source_shows_no_recipe(build: Callable[[Graph], Node[Any]]) -> None:
    g, _ = graph()
    node = build(g)
    assert g.definition(node).recipe is None


@BUILD
def test_a_graph_that_requires_recipes_refuses_a_transport_source(
    build: Callable[[Graph], Node[Any]],
) -> None:
    g = Graph(runner=StepRunner(), clock=ManualClock(), require_recipe=True)
    with pytest.raises(GraphReflyError, match=REQUIRED):
        build(g)
    assert g.describe() == []
    assert g.checkpoint()["nodes"] == []


def test_a_replace_with_a_recipe_takes_the_refusal_away() -> None:
    def forward(ctx: Ctx) -> None:
        for wave in ctx.deps[0].waves:
            if wave:
                ctx.down([(DATA, value) for value in wave])

    g, _ = graph()
    src = g.state(1, name="src")
    node = frames(g)
    assert refused(g) == f"not restorable: x: {LIVE}"
    g.replace(node, [src], forward)
    assert refused(g) == f"not restorable: x: {LOCAL}"
    g.replace(node, [src], forward, recipe=Recipe("forward"))
    assert g.definition(node).recipe == Recipe("forward")
    saved = g.checkpoint()
    restored = restore_graph(saved, registry={"forward": lambda config, at: forward})
    again = restored.find("x")
    assert again is not None
    hold(again)
    assert again.cache() == 1


def test_a_recipe_with_a_reference_is_a_recipe_whatever_else_it_holds() -> None:
    # Nothing in a recipe is a reason: a checkpoint whose recipe also holds a key named
    # notRestorable restores to a node that shows its recipe and is saved again.
    def forward(ctx: Ctx) -> None:
        for wave in ctx.deps[0].waves:
            if wave:
                ctx.down([(DATA, value) for value in wave])

    registry = {"forward": lambda config, at: forward}
    g, _ = graph()
    g.node([g.state(1, name="src")], forward, name="d", recipe=Recipe("forward"))
    saved: dict[str, Any] = json.loads(json.dumps(g.checkpoint()))
    recipe = next(node["recipe"] for node in saved["nodes"] if node["id"] == "d")
    recipe["notRestorable"] = "INJECTED"
    for require in (False, True):
        restored = restore_graph(saved, registry=registry, require_recipe=require)
        d = restored.find("d")
        assert d is not None
        assert restored.definition(d).recipe == Recipe("forward")
        again = restore_graph(restored.checkpoint(), registry=registry)
        node = again.find("d")
        assert node is not None
        hold(node)
        assert node.cache() == 1


def test_a_recipe_without_a_reference_in_a_checkpoint_is_a_missing_recipe() -> None:
    g, _ = graph()
    g.node([g.state(1, name="src")], lambda ctx: None, name="d", recipe=Recipe("r"))
    saved: dict[str, Any] = json.loads(json.dumps(g.checkpoint()))
    node = next(node for node in saved["nodes"] if node["id"] == "d")
    node["recipe"] = {"notRestorable": LIVE}
    with pytest.raises(api.GraphReflyRestoreError) as caught:
        restore_graph(saved, registry={"r": lambda config, at: lambda ctx: None})
    assert str(caught.value) == "not restorable: d: missing recipe"


@BUILD
def test_the_reason_is_kept_apart_from_the_recipe(build: Callable[[Graph], Node[Any]]) -> None:
    # The kernel holds no recipe for such a node: the reason is a field of its own.
    g, _ = graph()
    build(g)
    definition = g._kernel.definition("x")
    assert definition.recipe is None
    assert definition.refusal == LIVE


def test_what_looks_like_a_reason_in_the_recipe_is_a_recipe_without_a_reference() -> None:
    g, _ = graph()
    g._kernel.node("m", [], lambda ctx: None, recipe={"notRestorable": "x"})
    assert refused(g) == "not restorable: m: missing recipe"


def test_a_recipe_is_read_before_the_reason() -> None:
    g, _ = graph()
    g._kernel.node("m", [], lambda ctx: None, recipe={"ref": "r", "config": None}, refusal="x")
    saved = g.checkpoint()
    assert [node["recipe"] for node in saved["nodes"]] == [{"ref": "r", "config": None}]
    assert "x" not in json.dumps(saved["nodes"][0]["recipe"])


def test_the_kernel_of_a_graph_that_requires_recipes_refuses_a_reason_alone() -> None:
    g = Graph(require_recipe=True)
    with pytest.raises(KernelError, match=REQUIRED):
        g._kernel.node("m", [], lambda ctx: None, refusal="x")
    assert g.describe() == []


def test_a_retried_transport_source_keeps_its_reason_when_it_is_renewed() -> None:
    class Failing(Driver):
        async def request(self, request: api.HttpRequest) -> api.HttpResponse:
            self.calls += 1
            raise OSError("down")

    g, runner = graph()
    driver = Failing()

    def inner(graph_: Graph, deps: list[Node[Any]], name: str) -> Node[Any]:
        return api.from_http(graph_, "https://example.test", driver=driver, name=name)

    owner = op.retry(g, [g.state(0, name="t")], inner, max_attempts=2, name="r")
    assert refused(g) == f"not restorable: r/inner: {LIVE}"
    hold(owner)
    runner.run()  # the first attempt fails, and the owner renews its inner
    assert driver.calls == 1
    runner.run()
    assert driver.calls == 2  # the renewed inner ran its own request
    assert g.definition(owner).recipe is None
    assert refused(g) == f"not restorable: r/inner: {LIVE}"


def test_no_driver_is_called_by_a_refused_capture() -> None:
    g, _ = graph()
    driver = Driver()
    opened: list[object] = []
    api.from_http(g, "https://example.test", driver=driver, name="h")
    api.from_sse(g, "https://example.test", stream_driver=driver, name="s")
    api.frame_source(g, opened.append, name="f")
    assert refused(g) == f"not restorable: h: {LIVE}"
    assert driver.calls == 0
    assert opened == []


# ---- async sources: no recipe argument, local-only (D39 (5)) ---------------------------


def awaitable(g: Graph) -> Node[Any]:
    return api.from_awaitable(g, seven, name="x")


def async_iter(g: Graph) -> Node[Any]:
    return api.from_async_iter(g, one_value, name="x")


def async_over_state(g: Graph) -> Node[Any]:
    return api.async_node(g, [g.state(3, name="s")], double, name="x")


ASYNC = [
    ("from_awaitable", awaitable, 7),
    ("from_async_iter", async_iter, 1),
    ("async_node", async_over_state, 6),
]


@pytest.mark.parametrize(
    ("build", "value"), [(b, v) for _, b, v in ASYNC], ids=[n for n, _, _ in ASYNC]
)
def test_an_async_source_is_local_only_idle_and_live(
    build: Callable[[Graph], Node[Any]], value: int
) -> None:
    g, runner = graph()
    node = build(g)
    assert refused(g) == f"not restorable: x: {LOCAL}"
    hold(node)
    runner.run()
    assert node.cache() == value
    assert refused(g) == f"not restorable: x: {LOCAL}"


@pytest.mark.parametrize(
    "call",
    [
        lambda g: api.from_awaitable(g, seven, recipe=Recipe("r")),  # type: ignore[call-arg]
        lambda g: api.from_async_iter(g, one_value, recipe=Recipe("r")),  # type: ignore[call-arg]
        lambda g: api.async_node(g, [], double, recipe=Recipe("r")),  # type: ignore[call-arg]
        lambda g: api.from_http(g, "https://example.test", recipe=Recipe("r")),  # type: ignore[call-arg]
        lambda g: api.from_sse(g, "https://example.test", recipe=Recipe("r")),  # type: ignore[call-arg]
        lambda g: api.frame_source(g, lambda deliver: None, recipe=Recipe("r")),  # type: ignore[call-arg]
    ],
    ids=[
        "from_awaitable",
        "from_async_iter",
        "async_node",
        "from_http",
        "from_sse",
        "frame_source",
    ],
)
def test_no_host_source_takes_a_recipe(call: Callable[[Graph], object]) -> None:
    g, _ = graph()
    with pytest.raises(TypeError, match="recipe"):
        call(g)
    assert g.describe() == []


# ---- wire factories: today's refusals stay, the redesign waits (D39 (6)) ---------------


def test_a_wire_edge_group_out_is_refused() -> None:
    g, _ = graph()
    edge = g.state(name="edge")
    out = api.wire_edge_group_out(g, group="g", edges={"e": edge}, name="x")
    assert g.definition(out).recipe is None
    assert refused(g) == f"not restorable: x: {LOCAL}"
    hold(out)
    assert refused(g) == f"not restorable: x: {RETAINED}"


def test_a_wire_edge_group_in_is_refused() -> None:
    g, _ = graph()
    group = api.wire_edge_group_in(g, group="g", frames=g.state(name="f"), edges=["e"], name="x")
    nodes = [group.gate, *group.inbound.values(), group.issues]
    assert all(g.definition(node).recipe is None for node in nodes)
    assert refused(g) == f"not restorable: x: {LOCAL}"
    hold(*nodes)
    assert refused(g) == f"not restorable: x: {PRIVATE}"


def test_a_wire_bridge_is_refused() -> None:
    g, _ = graph()
    api.wire_bridge(g, session_id="s1", name="x")
    computed = [
        node for node in map(g.find, ids(g)) if node is not None and node.name != "x/ackTimeouts"
    ]
    assert len(computed) == 8
    assert all(g.definition(node).recipe is None for node in computed)
    assert refused(g) == f"not restorable: x: {PRIVATE}"


def test_a_wire_bridge_ack_driver_is_refused_at_its_bridge_and_carries_no_recipe() -> None:
    g, _ = graph()
    bridge = api.wire_bridge(g, session_id="s1", name="t")
    clock = g.state(0, name="clock")
    driver = api.wire_bridge_ack_driver(g, bridge, clock=clock, timeout_ms=10, name="x")
    # The bridge is built first, so a capture names it. None of the driver's own nodes
    # carries a recipe, so none of them could be saved either.
    assert refused(g) == f"not restorable: t: {PRIVATE}"
    core = g.find("x")
    assert core is not None
    for node in (core, driver.timeouts, driver.status, driver.issues):
        assert g.definition(node).recipe is None


def ids(g: Graph) -> list[str]:
    return [row["id"] for row in g.describe()]
