"""The public Python facade on the Python kernel (graphrefly-py:D2, D4, D5).

The kernel scenarios are qualified in tests/kernel; these tests cover the facade:
its API shape, value boundary, exception taxonomy, host lifetime and checkpoint.
"""

from __future__ import annotations

import functools
import gc
import logging
import operator
import threading
from collections.abc import Callable
from typing import Any

import pytest

import graphrefly
from graphrefly import (
    COMPLETE,
    DATA,
    SENTINEL,
    CallbackError,
    Ctx,
    Graph,
    GraphEvent,
    GraphReflyCheckpointError,
    GraphReflyNoDataError,
    GraphReflyRestoreError,
    GraphReflyRuntimeError,
    GraphReflyValueError,
    HostReport,
    Message,
    Node,
    NodeStatus,
    Recipe,
    RecipeContext,
    Signal,
    State,
    SubscriberCallbackError,
    Subscription,
)

Arrays = list[tuple[Message[Any], ...]]


def kinds(arrays: Arrays) -> list[list[str]]:
    return [[m[0] for m in array] for array in arrays]


def data(arrays: Arrays) -> list[object]:
    return [m[1] for array in arrays for m in array if m[0] == "DATA"]


# ---- package surface ------------------------------------------------------------


def test_package_surface_is_the_d4_api() -> None:
    # The whole surface, exactly: a removed name fails here without a separate list.
    expected = {
        # the clock (graphrefly-py:D26) and the modules (graphrefly-py:D28)
        "AsyncioClock",
        "Clock",
        "ManualClock",
        "asyncio_clock",
        "MODULE_RECIPES",
        "Pausable",
        "PauseControl",
        "Pullable",
        "Restartable",
        "RetryPolicy",
        "history",
        "pausable",
        "pausable_of",
        "pause_control",
        "pullable",
        "pullable_of",
        "restartable",
        "restartable_of",
        # graph and nodes
        "Graph",
        "Node",
        "State",
        "Ctx",
        "Dep",
        "Subscription",
        "Signal",
        "NodeStatus",
        "NodeDefinition",
        "GraphEvent",
        "HostReport",
        "SENTINEL",
        "Sentinel",
        # messages
        "START",
        "PENDING",
        "DATA",
        "RESOLVED",
        "INVALIDATE",
        "COMPLETE",
        "ERROR",
        "Message",
        "DataMessage",
        "ErrorMessage",
        "ControlMessage",
        # checkpoint and restore
        "GraphCheckpoint",
        "Recipe",
        "RecipeContext",
        "RecipeFactory",
        "restore_graph",
        # async and network
        "AsyncRunner",
        "from_awaitable",
        "from_async_iter",
        "async_node",
        "asyncio_runner",
        "trio_runner",
        "anyio_runner",
        "queued_runner",
        "GraphReentryQueue",
        "from_http",
        "from_sse",
        "HttpRequest",
        "HttpResponse",
        "HttpStreamHead",
        "HttpStreamDriverEvent",
        "HttpStreamHeadEvent",
        "HttpStreamChunkEvent",
        "HttpStreamCompleteEvent",
        "HttpStreamErrorEvent",
        "LocalHttpDriver",
        "LocalHttpStreamDriver",
        "SseEvent",
        # wire, in the D803 shape (graphrefly-py:D8)
        "wire_edge_group_out",
        "wire_edge_group_in",
        "frame_source",
        "frame_sink",
        "wire_bridge",
        "wire_bridge_ack_driver",
        "WireEdgeArrays",
        "WireEdgeCause",
        "WireEdgeGroupIn",
        "WireEdgeGroupIssue",
        "WireBridge",
        "WireBridgeIssue",
        "WireBridgeEvent",
        "WireBridgeIndexedEvent",
        "WireBridgeStatus",
        "WireBridgeAckTimeout",
        "WireBridgeAckDriver",
        "WireBridgeAckDriverIssue",
        "WireBridgeAckDriverStatus",
        # exceptions
        "GraphReflyError",
        "GraphReflyRuntimeError",
        "GraphReflyValueError",
        "GraphReflyCheckpointError",
        "GraphReflyRestoreError",
        "GraphReflyNoDataError",
        "CallbackError",
        "SubscriberCallbackError",
        # version
        "version",
        "__version__",
    }
    assert set(graphrefly.__all__) == expected


def test_the_package_imports_no_native_module() -> None:
    import sys

    assert not hasattr(graphrefly, "_native")
    assert "graphrefly._native" not in sys.modules


def test_host_input_lives_only_on_state() -> None:
    for name in ("set", "invalidate", "complete", "error", "down"):
        assert not hasattr(Node, name)
    for name in ("set", "invalidate", "complete", "error"):
        assert hasattr(State, name)
    for name in ("invalidate", "pause", "resume", "set", "down"):
        assert not hasattr(Graph, name)
    for name in ("on_invalidate", "on_deactivation", "request_pull", "rewire_next", "up"):
        assert not hasattr(Ctx, name)


def test_graph_has_no_graph_name_constructor_or_property() -> None:
    with pytest.raises(TypeError):
        Graph("removed")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        Graph(name="removed")  # type: ignore[call-arg]
    with Graph() as graph:
        assert not hasattr(graph, "name")
        assert not hasattr(graph, "_name")
        checkpoint = graph.checkpoint()
    with pytest.raises(TypeError):
        graphrefly.restore_graph(checkpoint, registry={}, name="removed")


@pytest.mark.parametrize("restored", [False, True])
def test_graph_report_keyword_still_delivers_subscriber_failures(restored: bool) -> None:
    reports: list[HostReport] = []
    with Graph() as original:
        original.state(1, name="source")
        checkpoint = original.checkpoint()
    graph = (
        graphrefly.restore_graph(checkpoint, registry={}, report=reports.append)
        if restored
        else Graph(report=reports.append)
    )
    with graph:
        node = graph.find("source") if restored else graph.state(1, name="source")
        assert node is not None and node.name == "source"
        assert not hasattr(graph, "name")

        def fail(_: object) -> None:
            raise RuntimeError("report preserved")

        node.subscribe(fail)
        assert len(reports) == 1
        assert isinstance(reports[0].error, SubscriberCallbackError)
        assert str(reports[0].error) == "report preserved"


def test_no_equality_dedup_surface() -> None:
    from inspect import signature

    assert "equals" not in signature(Graph.node).parameters
    assert "equals" not in signature(Graph.derived).parameters


# ---- values and arrays ------------------------------------------------------------


def test_subscribe_gets_one_tuple_per_array_starting_with_start() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        d = g.derived([a], lambda v: v * 2, name="d")
        seen: Arrays = []
        d.subscribe(seen.append)
        a.set(3)
        assert seen == [
            (("START",), ("DATA", 2)),
            (("PENDING",), ("DATA", 6)),
        ]


def test_none_is_valid_data_and_absence_is_not_none() -> None:
    with Graph() as g:
        a = g.state(None, name="a")
        assert a.cache() is None and a.has_value
        empty = g.state(name="empty")
        assert not empty.has_value
        with pytest.raises(GraphReflyNoDataError):
            empty.cache()
        assert empty.cache("fallback") == "fallback"
        with pytest.raises(GraphReflyValueError, match="SENTINEL"):
            a.set(SENTINEL)
        with pytest.raises(GraphReflyValueError, match="SENTINEL"):
            g.state(SENTINEL)


def test_set_with_a_callable_computes_from_the_current_value() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        seen: Arrays = []
        a.subscribe(seen.append)
        a.set(lambda v: v + 1)
        a.set(lambda v: v)  # returns its argument: nothing is written
        empty = g.state(name="empty")
        got: list[object] = []
        empty.set(lambda v: got.append(v) or 5)
        assert got == [SENTINEL] and empty.cache() == 5
        a.set(lambda _: print)  # a callable value is written wrapped
        assert a.cache() is print
        assert data(seen) == [1, 2, print]


def test_invalidate_complete_and_error_are_state_host_inputs() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        seen: Arrays = []
        a.subscribe(seen.append)
        a.invalidate()
        assert not a.has_value
        a.set(2)
        a.complete()
        assert a.status == NodeStatus("ready", "completed", "active")
        with pytest.raises(GraphReflyRuntimeError, match="has ended"):
            a.set(3)
        b = g.state(0, name="b")
        b.error({"code": 7})
        assert b.status.output == "errored"
        with pytest.raises(GraphReflyValueError):
            g.state(0).error(True)
        assert kinds(seen)[1:] == [
            ["PENDING", "INVALIDATE"],
            ["PENDING", "DATA"],
            ["PENDING", "COMPLETE"],
        ]


def test_batch_returns_its_result_commits_once_and_a_raising_body_commits_nothing() -> None:
    with Graph() as g:
        a = g.state(0, name="a")
        seen: Arrays = []
        a.subscribe(seen.append)

        def body() -> str:
            a.set(1)
            a.set(2)
            return "done"

        assert g.batch(body) == "done"
        assert seen[-1] == (("PENDING",), ("DATA", 1), ("DATA", 2))

        class Boom(Exception):
            pass

        def failing() -> None:
            a.set(3)
            raise Boom

        with pytest.raises(Boom):
            g.batch(failing)
        assert a.cache() == 2

        async def async_body() -> None:
            return None

        with pytest.raises(GraphReflyRuntimeError, match="async"):
            g.batch(async_body)  # type: ignore[arg-type]


# ---- advanced nodes and Ctx ----------------------------------------------------------


def test_node_ctx_reads_inputs_and_emits_one_array_per_call() -> None:
    with Graph() as g:
        a = g.state(None, name="a")
        b = g.state(name="b")
        reads: list[tuple[object, ...]] = []

        @g.node([a, b])
        def n(ctx: Ctx) -> None:
            first, second = ctx.deps
            reads.append(
                (
                    len(ctx.deps),
                    (first.id, first.has, first.value),
                    (second.id, second.has, second.value),
                    [dep.waves for dep in ctx.deps],
                )
            )
            ctx.emit(None, 1)
            ctx.emit(2)

        seen: Arrays = []
        n.subscribe(seen.append)
        assert n.name == "n"
        # None is DATA; a dependency without a value reads as SENTINEL (graphrefly-py:D12).
        assert reads == [(2, ("a", True, None), ("b", False, SENTINEL), [[[None]], []])]
        assert seen == [(("START",), ("DATA", 2))]  # the last array with DATA
        b.set("x")
        assert seen[-2:] == [
            (("PENDING",), ("DATA", None), ("DATA", 1)),
            (("PENDING",), ("DATA", 2)),
        ]


def test_ctx_deps_terminal_and_invalidated_reads() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        seen: list[object] = []

        def n(ctx: Ctx) -> None:
            (dep,) = ctx.deps
            seen.append((dep.terminal, dep.invalidated))
            with pytest.raises(IndexError):
                ctx.deps[5]  # noqa: B018
            assert not hasattr(ctx, "data") and not hasattr(ctx, "terminal")

        node = g.node([a], n, complete="manual", invalidate="manual")
        node.subscribe(lambda _: None)
        a.invalidate()
        a.complete()
        assert seen == [(None, False), (None, True), (("COMPLETE",), False)]


def test_ctx_down_sends_mixed_arrays_and_rejects_kernel_only_types() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        rejected: list[str] = []

        def n(ctx: Ctx) -> None:
            for bad in ([("START",)], [("PENDING",)], [("RESOLVED",)], ("DATA", 1)):
                try:
                    ctx.down(bad)  # type: ignore[arg-type]
                except GraphReflyValueError as error:
                    rejected.append(str(error))
            ctx.down([(DATA, ctx.deps[0].value), (COMPLETE,)])

        node = g.node([a], n)
        seen: Arrays = []
        node.subscribe(seen.append)
        assert len(rejected) == 4  # three kernel-only types, and a message that is no list
        assert seen == [(("START",), ("DATA", 1), ("COMPLETE",))]


def test_a_callback_exception_is_the_nodes_error_with_its_message() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        boom = ValueError("boom")

        def n(ctx: Ctx) -> None:
            raise boom

        node = g.node([a], n)
        seen: Arrays = []
        node.subscribe(seen.append)
        (start, error) = seen[0]
        assert start == ("START",)
        # The payload is the exception's message (R-failure@5, graphrefly-py:D23).
        assert error == ("ERROR", "boom")
        assert node.status.output == "errored"


def test_an_uncaught_rejected_down_is_the_nodes_error() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        node = g.node([a], lambda ctx: ctx.down([("START",)]))
        seen: Arrays = []
        node.subscribe(seen.append)
        error = seen[0][1]
        assert error[0] == "ERROR" and isinstance(error[1], str) and "START" in error[1]


def test_async_callbacks_are_rejected_at_registration() -> None:
    async def callback(*_: object) -> None:
        return None

    with Graph() as g:
        a = g.state(1)
        with pytest.raises(GraphReflyRuntimeError, match="async"):
            g.derived([a], callback)
        with pytest.raises(GraphReflyRuntimeError, match="async"):
            g.node([a], callback)
        with pytest.raises(GraphReflyRuntimeError, match="async"):
            a.subscribe(callback)


def test_an_awaitable_returned_by_a_callback_is_an_error_without_leaking_it() -> None:
    async def later() -> None:
        return None

    with Graph() as g:
        a = g.state(1)
        node = g.node([a], lambda ctx: later())
        seen: Arrays = []
        node.subscribe(seen.append)
        error = seen[0][1]
        assert error == ("ERROR", "async callbacks are deferred to a later adapter slice")


def test_setup_runs_once_per_lifetime_and_its_cleanup_at_close() -> None:
    log: list[str] = []
    with Graph() as g:
        a = g.state(1, name="a")

        def setup(ctx: Ctx) -> Any:
            log.append("setup")
            assert isinstance(ctx.signal, Signal)
            ctx.signal.on_abort(lambda: log.append("abort"))
            return lambda: log.append(f"cleanup state={ctx.state}")

        def n(ctx: Ctx) -> None:
            ctx.state = ctx.deps[0].value

        node = g.node([a], n, setup=setup)
        stop = node.subscribe(lambda _: None)
        a.set(2)
        stop()
        assert log == ["setup", "abort", "cleanup state=2"]


def test_a_cleanup_failure_goes_to_the_host_reporter_not_the_node() -> None:
    reports: list[HostReport] = []
    with Graph(report=reports.append) as g:
        a = g.state(1)

        def setup(ctx: Ctx) -> Any:
            def cleanup() -> None:
                raise RuntimeError("cleanup failed")

            return cleanup

        node = g.node([a], lambda ctx: None, setup=setup)
        node.subscribe(lambda _: None)()
        assert [(r.source, str(r.error)) for r in reports] == [
            (f"cleanup {node.name}", "cleanup failed")
        ]
        assert node.status.output == "open"


def test_policies_quiet_and_manual_invalidate() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        runs: list[list[bool]] = []

        def n(ctx: Ctx) -> None:
            runs.append([ctx.deps[0].invalidated])

        node = g.node([a], n, invalidate="manual")
        node.subscribe(lambda _: None)
        a.invalidate()
        assert runs == [[False], [True]]
        with pytest.raises(GraphReflyValueError):
            g.node([a], n, complete="sometimes")  # type: ignore[arg-type]
        quiet = g.node([a], lambda ctx: None, quiet=True)
        assert g.definition(quiet).quiet is True


def test_ctx_rewire_replace_and_definition() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        b = g.state(10, name="b")
        kept: list[Ctx] = []

        def total(ctx: Ctx) -> None:
            kept.append(ctx)
            ctx.emit(sum(d.value if d.has else 0 for d in ctx.deps))

        n = g.node([a], total, name="n", recipe=Recipe("total"))
        n.subscribe(lambda _: None)
        kept[-1].rewire([a, b])
        assert n.cache() == 11
        definition = g.definition(n)
        assert definition.deps == (a,) and definition.callback is total
        assert definition.recipe == Recipe("total")
        assert [entry["deps"] for entry in g.describe() if entry["id"] == "n"] == [["a", "b"]]
        g.replace(n, [b], lambda ctx: ctx.emit(ctx.deps[0].value * 2))
        assert n.cache() == 20
        assert g.definition(n).recipe is None
        with pytest.raises(GraphReflyRuntimeError, match="not a computed node"):
            g.replace(a, [], lambda ctx: None)


# ---- describe and observe ------------------------------------------------------------


def test_describe_is_exactly_the_topology_of_each_node() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        d = g.derived([a], lambda v: v, name="d")
        assert g.describe() == [
            {"id": "a", "kind": "state", "deps": [], "quiet": False},
            {"id": "d", "kind": "node", "deps": ["a"], "quiet": False},
        ]
        assert d.status.lifecycle == "inactive"  # describe activates nothing


def test_observe_is_a_subscriber_with_one_event_per_array() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        d = g.derived([a], lambda v: v + 1, name="d")
        events: list[GraphEvent] = []
        stop = g.observe([a, d], events.append)
        assert d.status.lifecycle == "active"  # observing a cold node activates it
        assert [(e.id, e.msgs) for e in events] == [
            ("a", (("START",), ("DATA", 1))),
            ("d", (("START",), ("DATA", 2))),
        ]
        events.clear()
        a.set(2)
        assert [(e.id, e.msgs) for e in events] == [
            ("a", (("PENDING",), ("DATA", 2))),
            ("d", (("PENDING",), ("DATA", 3))),
        ]
        assert not hasattr(events[0], "seq")
        stop()
        assert d.status.lifecycle == "inactive"
        events.clear()
        a.set(3)
        assert events == []
        with pytest.raises(GraphReflyValueError, match="each node once"):
            g.observe([a, a], events.append)


def test_an_observer_stopped_in_its_callback_gets_nothing_more() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        b = g.derived([a], lambda v: v * 10, name="b")
        events: list[GraphEvent] = []

        def once(event: GraphEvent) -> None:
            events.append(event)
            if event.msgs[0] == ("PENDING",):
                stop()  # during the wave: b's array must not follow

        stop = g.observe([a, b], once)
        a.set(2)
        assert [(e.id, e.msgs) for e in events][2:] == [("a", (("PENDING",), ("DATA", 2)))]


def test_an_observer_failure_goes_to_the_reporter() -> None:
    reports: list[HostReport] = []
    with Graph(report=reports.append) as g:
        a = g.state(1)

        def failing(event: GraphEvent) -> None:
            if event.msgs[0] != ("START",):
                raise RuntimeError("observer failed")

        g.observe([a], failing)
        a.set(2)
        assert [(type(r.error), str(r.error)) for r in reports] == [
            (SubscriberCallbackError, "observer failed")
        ]
        assert reports[0].source.startswith("sink ")


# ---- subscriber boundary -----------------------------------------------------------------


def test_a_subscriber_failure_goes_to_the_reporter_and_nothing_keeps_it() -> None:
    reports: list[HostReport] = []
    with Graph(report=reports.append) as g:
        a = g.state(0)
        later: Arrays = []

        def failing(_: object) -> None:
            raise ValueError("sink failed")

        stop = a.subscribe(failing)
        a.subscribe(later.append)
        for v in range(40):
            a.set(v + 1)
        assert len(reports) == 41  # START and 40 waves; R-failure: no history is kept
        assert all(isinstance(r.error, SubscriberCallbackError) for r in reports)
        assert isinstance(reports[0].error.original, ValueError)  # type: ignore[attr-defined]
        assert reports[0].source.startswith("sink ")
        assert not hasattr(stop, "callback_errors")
        assert a.status.output == "open" and later[-1][-1] == ("DATA", 40)


def test_without_a_reporter_a_subscriber_failure_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with Graph() as g:
        a = g.state(0)

        def failing(_: object) -> None:
            raise ValueError("sink failed")

        with caplog.at_level(logging.ERROR, logger="graphrefly"):
            a.subscribe(failing)
        assert [r.getMessage() for r in caplog.records] == [
            "graphrefly sink sink#1 failed: SubscriberCallbackError('sink failed')"
        ]


@pytest.mark.parametrize("fatal", [KeyboardInterrupt, SystemExit])
def test_a_fatal_in_a_subscriber_propagates_and_poisons_the_facade(
    fatal: type[BaseException],
) -> None:
    g = Graph()
    a = g.state(0)

    def sink(array: tuple[Message[int], ...]) -> None:
        if array[0] == ("PENDING",):
            raise fatal

    stop = a.subscribe(sink)
    with pytest.raises(fatal):
        a.set(1)
    assert g.closed and stop.closed
    with pytest.raises(GraphReflyRuntimeError, match="fatal"):
        a.cache()


@pytest.mark.parametrize("fatal", [KeyboardInterrupt, RecursionError, MemoryError])
@pytest.mark.parametrize("where", ["callback", "setup", "batch-commit", "cleanup"])
def test_a_fatal_from_a_callback_propagates_without_a_graph_error(
    where: str, fatal: type[BaseException]
) -> None:
    g = Graph()
    a = g.state(0, name="a")
    armed = [False]

    def boom() -> None:
        if armed[0]:
            armed[0] = False
            raise fatal

    def setup(ctx: Ctx) -> Any:
        if where == "setup":
            boom()
        return (lambda: boom()) if where == "cleanup" else None

    def n(ctx: Ctx) -> None:
        if where in ("callback", "batch-commit"):
            boom()
        ctx.emit(ctx.deps[0].value)

    node = g.node([a], n, setup=setup)
    seen: Arrays = []
    armed[0] = where == "setup"
    if where == "setup":
        with pytest.raises(fatal):
            node.subscribe(seen.append)
    else:
        stop = node.subscribe(seen.append)
        armed[0] = True
        with pytest.raises(fatal):
            if where == "callback":
                a.set(1)
            elif where == "batch-commit":
                g.batch(lambda: a.set(1))
            else:
                stop()
    assert g.closed
    assert not any(m[0] == "ERROR" for array in seen for m in array)


# ---- host lifetime -----------------------------------------------------------------------


def test_close_releases_subscriptions_and_rejects_later_use() -> None:
    g = Graph()
    a = g.state(1, name="a")
    stop = a.subscribe(lambda _: None)
    g.close()
    g.close()
    assert g.closed and stop.closed
    stop()
    with pytest.raises(GraphReflyRuntimeError, match="graph is closed"):
        a.cache()
    with pytest.raises(GraphReflyRuntimeError, match="graph is closed"):
        g.state(2)


def test_a_dropped_subscription_handle_stays_subscribed_until_close() -> None:
    g = Graph()
    a = g.state(1, name="a")
    seen: Arrays = []
    a.subscribe(seen.append)
    gc.collect()
    a.set(2)
    assert data(seen) == [1, 2]
    g.close()
    assert g.closed


def test_subscribe_observe_and_retain_return_a_stop_to_call() -> None:
    """The shared shape is a function to call (graphrefly-py:D16); ``with`` and
    ``closed`` are Python extensions, and there is no ``unsubscribe``. The stop of a
    subscribe or a retain is an unsubscribe request: called during a wave, it takes
    effect when the wave ends (R-request-order, C-33; graphrefly-py:D17)."""

    with Graph() as g:
        a = g.state(1, name="a")

        def two_arrays(ctx: Ctx) -> None:  # two arrays in one run
            ctx.down([(DATA, ctx.deps[0].value)])
            ctx.down([(DATA, -1)])

        b = g.node([a], two_arrays, name="b")
        seen: Arrays = []

        def stop_on_the_wave(array: tuple[Any, ...]) -> None:
            seen.append(array)
            if array[0] == ("PENDING",):
                stop()  # during the wave: it waits until the wave ends

        stop = b.subscribe(stop_on_the_wave)
        a.set(2)
        assert seen == [
            (("START",), ("DATA", -1)),
            (("PENDING",), ("DATA", 2)),
            (("PENDING",), ("DATA", -1)),  # the same wave's second array still arrives
        ]
        a.set(4)
        assert len(seen) == 3 and stop.closed  # nothing after the wave ended

        c = g.derived([a], lambda v: v, name="c")
        release = g.retain(c)

        def release_on_the_wave(array: tuple[Any, ...]) -> None:
            if array[0] == ("PENDING",):
                release()

        stop_a = a.subscribe(release_on_the_wave)
        a.set(5)
        assert c.status.lifecycle == "inactive"  # gone once the wave ended
        stop_a()
        for handle in (a.subscribe(lambda _: None), g.observe([a], lambda _: None), g.retain(b)):
            assert callable(handle) and not hasattr(handle, "unsubscribe")
            handle()
            handle()  # idempotent
            assert handle.closed


def test_retain_is_a_subscription_that_ignores_what_it_receives() -> None:
    with Graph() as g:
        a = g.state(1)
        runs: list[int] = []
        d = g.derived([a], lambda v: runs.append(v) or v)
        release = g.retain(d)
        gc.collect()
        a.set(2)
        assert runs == [1, 2] and d.cache() == 2
        assert isinstance(release, Subscription)
        release()
        release()  # idempotent
        a.set(3)
        assert runs == [1, 2] and release.closed
        assert d.status.lifecycle == "inactive"
        with g.retain(d) as scoped:
            assert not scoped.closed and d.status.lifecycle == "active"
        assert scoped.closed and d.status.lifecycle == "inactive"
        release_d = g.retain(d)
        g.close()  # a retain is closed with the graph's other subscriptions
        assert release_d.closed
    other = Graph()
    with pytest.raises(GraphReflyRuntimeError, match="node must belong"):
        other.retain(d)
    other.close()


def test_close_uses_the_reverse_resource_stack_and_continues_after_an_error() -> None:
    g = Graph()
    order: list[str] = []

    class Resource:
        def __init__(self, label: str, raises: bool = False) -> None:
            self.label = label
            self.raises = raises

        def _close_from_graph(self) -> None:
            order.append(self.label)
            if self.raises:
                raise RuntimeError(self.label)

    for label, raises in (("first", False), ("second", False), ("third", True)):
        g._lifetime.register_resource(Resource(label, raises))
    with pytest.raises(RuntimeError, match="third"):
        g.close()
    assert order == ["third", "second", "first"]


def test_a_graph_is_bound_to_its_owner_thread() -> None:
    g = Graph()
    a = g.state(1)
    errors: list[BaseException] = []

    def other() -> None:
        try:
            a.cache()
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=other)
    thread.start()
    thread.join()
    assert len(errors) == 1 and isinstance(errors[0], GraphReflyRuntimeError)
    g.close()


def test_find_returns_the_nodes_own_handle_and_a_state_as_state() -> None:
    with Graph() as g:
        a = g.state(1, name="a")
        d = g.derived([a], lambda v: v, name="d")
        assert g.find("a") is a and isinstance(g.find("a"), State)
        assert g.find("d") is d and not isinstance(g.find("d"), State)
        assert g.find("missing") is None
        assert d.status.lifecycle == "inactive"  # find activates nothing (R-graph-surface)


def test_node_names_are_unique_and_auto_names_are_reserved() -> None:
    with Graph() as g:
        g.state(1, name="a")
        with pytest.raises(GraphReflyValueError, match="already used"):
            g.state(2, name="a")
        with pytest.raises(GraphReflyValueError, match="#"):
            g.state(2, name="#1")
        assert g.state(3).name.startswith("#")


# ---- checkpoint and restore ---------------------------------------------------------------


def _registry() -> dict[str, Any]:
    def total(config: object, at: RecipeContext) -> Any:
        def run(ctx: Ctx) -> None:
            ctx.state = (ctx.state or 0) + 1
            ctx.emit(sum(d.value if d.has else 0 for d in ctx.deps) + (config or 0))

        return run

    return {"total": total}


def _no_make(ref: str, config: object, name: str) -> Any:
    raise AssertionError("not restoring")


def test_checkpoint_and_restore_graph_round_trip() -> None:
    reg = _registry()
    g = Graph()
    a = g.state(1, name="a")
    built = reg["total"](100, RecipeContext(g, "t", _no_make))
    t = g.node([a], built, name="t", recipe=Recipe("total", 100))
    t.subscribe(lambda _: None)
    a.set(2)
    cp = g.checkpoint()
    r = graphrefly.restore_graph(cp, registry=reg)
    assert r.describe() == g.describe()
    restored = r.find("t")
    assert restored is not None and not isinstance(restored, State)
    seen: Arrays = []
    restored.subscribe(seen.append)
    assert seen == [(("START",), ("DATA", 102))]
    state = r.find("a")
    assert isinstance(state, State)  # a restored state is writable through its State
    state.set(5)
    assert restored.cache() == 105
    g.close()
    r.close()


def test_a_node_that_cannot_be_restored_is_refused_as_not_restorable() -> None:
    """``not restorable: <id>: <reason>``, as a package error with no lower-level one in
    its place: a local-only node fails at restore, private state that is not JSON at
    capture."""

    with Graph() as g:
        g.state((1, 2), name="tuple")
        with pytest.raises(GraphReflyCheckpointError) as caught:
            g.checkpoint()
        assert str(caught.value) == "not restorable: tuple: its retained values are not JSON"
    with Graph() as g:
        a = g.state(1, name="a")

        def keep(ctx: Ctx) -> None:
            ctx.state = {"lock": threading.Lock()}

        g.retain(g.node([a], keep, name="k", recipe=Recipe("keep")))
        with pytest.raises(GraphReflyCheckpointError) as caught:
            g.checkpoint()
        assert str(caught.value) == "not restorable: k: its private state is not JSON"
        assert type(caught.value) is GraphReflyCheckpointError
    with Graph() as g:
        a = g.state(1)
        g.node([a], lambda ctx: None, name="raw")
        with pytest.raises(GraphReflyCheckpointError, match="^not restorable: raw: local-only"):
            g.checkpoint()  # refused at capture (R-checkpoint@3)
        g.replace(g.find("raw"), [a], lambda ctx: None, recipe=Recipe("r"))  # type: ignore[arg-type]
        cp = g.checkpoint()
        cp["nodes"][1] = {
            "id": "raw",
            "kind": "node",
            "deps": cp["nodes"][1]["deps"],
            "local": True,
        }
        with pytest.raises(GraphReflyRestoreError) as refused:
            graphrefly.restore_graph(cp, registry={})
        assert str(refused.value) == (
            "not restorable: raw: local-only, built or replaced without a recipe"
        )
        assert type(refused.value) is GraphReflyRestoreError
        with pytest.raises(GraphReflyRestoreError, match="checkpoint@1"):
            graphrefly.restore_graph({"nodes": []}, registry={})


def test_callback_error_is_public_taxonomy() -> None:
    assert issubclass(CallbackError, graphrefly.GraphReflyError)
    assert issubclass(SubscriberCallbackError, CallbackError)


@pytest.mark.parametrize("part", ["value", "state", "error"])
def test_local_only_nodes_still_refuse_non_json_at_capture(part: str) -> None:
    with Graph() as g:

        def run(ctx: Ctx) -> None:
            if part == "value":
                ctx.emit(object())
            elif part == "state":
                ctx.state = object()
            else:
                ctx.down([("ERROR", object())])

        g.retain(g.node([], run, name="local"))
        reason = {
            "value": "its retained values are not JSON",
            "state": "its private state is not JSON",
            "error": "its ERROR payload is not JSON",
        }[part]
        with pytest.raises(GraphReflyCheckpointError) as caught:
            g.checkpoint()
        assert str(caught.value) == f"not restorable: local: {reason}"


def test_a_local_only_json_node_is_refused_at_capture() -> None:
    with Graph() as g:
        g.retain(g.node([], lambda ctx: ctx.emit({"ok": [1]}), name="local"))
        with pytest.raises(GraphReflyCheckpointError) as caught:
            g.checkpoint()
        assert str(caught.value) == (
            "not restorable: local: local-only, built or replaced without a recipe"
        )


# ---- review fixes: close, definition, recipes and set(fn) -----------------------------


def test_a_cleanup_that_graph_close_runs_can_still_use_its_ctx() -> None:
    reports: list[HostReport] = []
    g = Graph(report=reports.append)
    a = g.state(1)
    read: list[object] = []

    def setup(ctx: Ctx) -> Any:
        ctx.state = "kept"
        return lambda: read.append(ctx.state)

    g.node([a], lambda ctx: None, setup=setup).subscribe(lambda _: None)
    g.close()
    assert read == ["kept"] and reports == []  # R-lifetime: the cleanup reads its state


def test_definition_follows_the_instance_the_kernel_runs() -> None:
    reports: list[HostReport] = []
    g = Graph(report=reports.append)
    a = g.state(1, name="a")
    b = g.state(2, name="b")

    def old(ctx: Ctx) -> None:
        ctx.emit("old")

    def new(ctx: Ctx) -> None:
        ctx.emit("new")

    n = g.node([a], old, name="n")
    m = g.node([a], old, name="m")
    n.subscribe(lambda _: None)

    def body() -> None:
        g.replace(n, [b], new)
        raise RuntimeError("abort")

    with pytest.raises(RuntimeError):
        g.batch(body)  # a body that throws drops its replace (R-request-order)
    assert g.definition(n).callback is old and n.cache() == "old"

    def cycle() -> None:
        g.replace(n, [m], new)
        g.replace(m, [n], new)  # valid when asked for, refused when it runs

    g.batch(cycle)
    assert g.definition(n).callback is new and g.definition(n).deps == (m,)
    assert g.definition(m).callback is old and g.definition(m).deps == (a,)
    assert [r.source for r in reports] == ["queued request"]


def test_a_recipe_factory_can_make_another_registered_recipe() -> None:
    def plus(config: Any, at: RecipeContext) -> Any:
        return lambda ctx: ctx.emit(ctx.deps[0].value + config)

    def twice(config: Any, at: RecipeContext) -> Any:
        inner, _setup = at.make("plus", config, at.name)
        return inner

    reg: dict[str, Any] = {"plus": plus, "twice": twice}
    g = Graph()

    def make(ref: str, config: object, name: str) -> Any:
        return reg[ref](config, RecipeContext(g, name, make)), None

    a = g.state(1, name="a")
    t = g.node([a], twice(5, RecipeContext(g, "t", make)), name="t", recipe=Recipe("twice", 5))
    t.subscribe(lambda _: None)
    r = graphrefly.restore_graph(g.checkpoint(), registry=reg)
    restored = r.find("t")
    assert restored is not None
    restored.subscribe(lambda _: None)
    assert restored.cache() == 6
    callback = r.definition(restored).callback
    assert callback is not None and callable(callback)


def test_set_takes_functions_methods_and_partials_as_updaters_others_as_values() -> None:
    g = Graph()
    s = g.state(0)
    s.set(str)  # a class is a value, as Graph.state(str) takes it
    assert s.cache() is str

    class Callable_:
        def __call__(self, value: object) -> object:
            return "called"

    instance = Callable_()
    s.set(instance)
    assert s.cache() is instance
    s.set(lambda _: 2)
    s.set(functools.partial(operator.add, 3))
    assert s.cache() == 5
    t = g.state("ab")
    t.set(str.upper)  # a method
    assert t.cache() == "AB"


@pytest.mark.parametrize(
    ("start", "updater"),
    [
        (5, lambda v: v + 0),
        (1000, lambda v: v + 0),  # CPython caches small ints only: no difference
        (1.5, lambda v: v + 0.0),
        (float("nan"), lambda v: v * 1.0),
        ("text", lambda v: "".join(list(v))),
        (b"x", lambda v: bytes(bytearray(v))),
        (True, lambda v: bool(v)),
    ],
)
def test_an_updater_returning_an_equal_scalar_writes_nothing(
    start: object, updater: Callable[[Any], object]
) -> None:
    g = Graph()
    s = g.state(start)
    seen: Arrays = []
    s.subscribe(seen.append)
    s.set(updater)
    assert len(seen) == 1  # only START


def test_an_updater_returning_minus_zero_for_zero_or_an_equal_list_writes() -> None:
    g = Graph()
    s = g.state(0.0)
    seen: Arrays = []
    s.subscribe(seen.append)
    s.set(lambda value: -value)
    assert seen[-1][-1] == ("DATA", -0.0)
    s.set(lambda value: 1)
    s.set(lambda value: True)  # True is not the int 1
    assert seen[-1][-1] == ("DATA", True)
    lst = g.state([1])
    seen.clear()
    lst.subscribe(seen.append)
    lst.set(lambda value: list(value))  # an equal list is a new value
    assert len(seen) == 2


def test_derived_and_effect_keep_what_arrived_while_their_gate_was_closed() -> None:
    # Q1 of the D797 review: the first-run gate lives in derived and effect, and
    # inputs that arrive while it is closed are kept, not dropped.
    g = Graph()
    a = g.state(0, name="a")
    b = g.state(name="b")  # empty: the gate stays closed
    runs: list[tuple[object, object]] = []
    acted: list[tuple[object, object]] = []

    def pair(x: object, y: object) -> tuple[object, object]:
        runs.append((x, y))
        return (x, y)

    d = g.derived([a, b], pair)
    e = g.effect([a, b], lambda x, y: acted.append((x, y)))
    d.subscribe(lambda _: None)
    e.subscribe(lambda _: None)
    a.set(1)
    a.set(2)  # arrives while gated
    assert runs == [] and acted == []
    b.set("x")  # only b sends in this wave; a's latest value is still there
    assert runs == [(2, "x")] and acted == [(2, "x")]
    assert d.cache() == (2, "x")
    raw: list[list[list[object]]] = []
    n = g.node([a, b], lambda ctx: raw.append([dep.waves for dep in ctx.deps]))
    n.subscribe(lambda _: None)
    assert raw == [[[[2]], [["x"]]]]  # Graph.node has no gate (graphrefly-py:D4)


# ---- R-primary-api-clean@2: value-level sugar takes and gives values ------------------


def test_value_sugar_sees_only_values_whatever_the_protocol_does() -> None:
    """derived and effect never see PENDING, RESOLVED, START, INVALIDATE or a terminal,
    and never write a message: their callbacks get dependency values only."""

    with Graph() as g:
        a = g.state(1, name="a")
        b = g.state(10, name="b")

        def odd(ctx: Ctx) -> None:  # sends nothing on an even value: a RESOLVED below
            for wave in ctx.deps[0].waves:
                for value in wave:
                    if value % 2:
                        ctx.emit(value)

        m = g.node([a], odd, name="m")
        calls: list[tuple[object, ...]] = []

        def total(x: int, y: int) -> int:
            calls.append((x, y))
            return x + y

        d = g.derived([m, b], total, name="d")
        effects: list[tuple[object, ...]] = []
        g.retain(g.effect([d], lambda v: effects.append((v,))))
        a.set(2)  # m resolves: no new value, so neither callback runs
        a.set(3)
        b.invalidate()  # d's INVALIDATE: the gate holds, nothing runs
        b.set(20)
        b.complete()  # a terminal alone: the sugar's gate holds
        a.set(5)
        a.error(RuntimeError("down"))  # auto ERROR ends d without a run
        assert calls == [(1, 10), (3, 10), (3, 20), (5, 20)]
        assert effects == [(11,), (13,), (23,), (25,)]
        seen = [value for call in calls + effects for value in call]
        assert all(type(value) is int for value in seen)
        assert all(value is not SENTINEL for value in seen)
        assert d.status.output == "errored"


# ---- recipes on the value-level sugar --------------------------------------------------


def test_derived_effect_and_producer_take_a_recipe_and_restore_as_the_same_sugar() -> None:
    runs: list[str] = []
    effects: list[int] = []

    def plus(config: object, at: RecipeContext) -> Callable[..., object]:
        assert isinstance(config, int)

        def add(v: int) -> int:
            runs.append(at.name)
            return v + config

        return add

    registry: dict[str, Any] = {
        "plus": plus,
        "log": lambda config, at: effects.append,
        "seven": lambda config, at: lambda: 7,
    }
    g = Graph()
    a = g.state(1, name="a")
    d = g.derived([a], plus(10, RecipeContext(g, "d", _no_make)), "d", recipe=Recipe("plus", 10))
    e = g.effect([d], effects.append, "e", recipe=Recipe("log"))
    p = g.producer(lambda: 7, "p", recipe=Recipe("seven"))
    assert g.definition(d).recipe == Recipe("plus", 10)
    for node in (e, p):
        g.retain(node)
    a.set(2)
    assert d.cache() == 12 and effects == [11, 12] and p.cache() == 7
    checkpoint = g.checkpoint()
    g.close()

    runs.clear()
    effects.clear()
    r = graphrefly.restore_graph(checkpoint, registry=registry)
    rd, re_, rp = r.find("d"), r.find("e"), r.find("p")
    assert rd is not None and re_ is not None and rp is not None
    for node in (re_, rp):
        r.retain(node)
    assert runs == [] and effects == [] and rd.cache() == 12  # nothing ran on restore
    ra = r.find("a")
    assert isinstance(ra, State)
    ra.set(5)
    assert rd.cache() == 15 and effects == [15] and rp.cache() == 7  # the same gate again
    r.close()


def test_a_restored_derived_whose_dependency_only_ended_does_not_recompute() -> None:
    calls: list[tuple[int, int]] = []

    def total(config: object, at: RecipeContext) -> Callable[..., int]:
        def add(x: int, y: int) -> int:
            calls.append((x, y))
            return x + y

        return add

    g = Graph()
    a = g.state(1, name="a")
    b = g.state(2, name="b")
    d = g.derived([a, b], total(None, RecipeContext(g, "d", _no_make)), "d", recipe=Recipe("t"))
    g.retain(d)
    checkpoint = g.checkpoint()
    g.close()
    for node in checkpoint["nodes"]:
        if node["id"] == "b":
            node["saved"]["ended"] = ["COMPLETE"]  # b ended since, with the same value
    calls.clear()
    r = graphrefly.restore_graph(checkpoint, registry={"t": total})
    rd = r.find("d")
    assert rd is not None
    r.retain(rd)
    assert calls == [] and rd.cache() == 3  # an end alone brings no new value
    r.close()


def test_dependency_views_expire_after_their_own_setup_or_function_invocation() -> None:
    message = "ctx.deps is only available during setup or function invocation"
    kept: list[Ctx] = []
    views: list[graphrefly.Dep] = []
    snapshots: list[list[list[object]]] = []
    cleanup: list[object] = []

    def expired() -> None:
        for ctx in kept:
            with pytest.raises(GraphReflyRuntimeError) as caught:
                _ = ctx.deps
            assert str(caught.value) == message
        for dep in views:
            for name in ("id", "waves", "terminal", "value", "has", "invalidated"):
                with pytest.raises(GraphReflyRuntimeError) as caught:
                    getattr(dep, name)
                assert str(caught.value) == message

    with Graph() as g:
        s = g.state(1, name="s")

        def setup(ctx: Ctx) -> Callable[[], None]:
            assert ctx.deps[0].id == "s"
            ctx.state = 42
            return lambda: cleanup.append(ctx.state)

        def run(ctx: Ctx) -> None:
            expired()  # a new invocation cannot reopen an earlier ctx or Dep
            kept.append(ctx)
            views.append(ctx.deps[0])
            snapshots.append(ctx.deps[0].waves)
            ctx.emit(ctx.deps[0].value)

        n = g.node([s], run, setup=setup, invalidate="manual")
        stop = g.retain(n)
        expired()
        s.set(2)
        expired()
        assert snapshots == [[[1]], [[2]]]
        assert kept[0].state == 42 and not kept[0].signal.aborted
        kept[0].emit(9)  # output remains lifetime-scoped
        assert n.cache() == 9
        stop()
        expired()
        assert cleanup == [42] and kept[0].signal.aborted


def test_nested_recipe_lookup_uses_the_same_node_refusal() -> None:
    with Graph() as g:
        n = g.node([], lambda ctx: ctx.emit(1), name="n", recipe=Recipe("outer"))
        g.retain(n)

        def outer(config: object, at: RecipeContext) -> Any:
            return at.make("missing", None, at.name)

        with pytest.raises(GraphReflyRestoreError) as caught:
            graphrefly.restore_graph(g.checkpoint(), registry={"outer": outer})
        assert (
            str(caught.value) == "not restorable: n: missing recipe missing"
        )  # names the reference


@pytest.mark.parametrize("made", [None, (lambda ctx: None, 7), (), (1, 2, 3)])
def test_restore_attributes_invalid_public_factory_results_to_the_node(made: Any) -> None:
    with Graph() as g:
        g.node([], lambda ctx: None, name="n", recipe=Recipe("bad"))
        with pytest.raises(GraphReflyRestoreError) as caught:
            graphrefly.restore_graph(g.checkpoint(), registry={"bad": lambda config, at: made})
        assert str(caught.value) == (
            "not restorable: n: recipe bad must give a callback, or a (callback, setup) pair"
        )


@pytest.mark.parametrize("sugar", ["derived", "effect", "producer"])
def test_restore_attributes_sugar_setup_refusals_to_the_node(sugar: str) -> None:
    with Graph() as g:
        if sugar == "producer":
            g.producer(lambda: None, name="n", recipe=Recipe("bad"))
        else:
            a = g.state(1, name="a")
            getattr(g, sugar)([a], lambda _v: None, name="n", recipe=Recipe("bad"))
        with pytest.raises(GraphReflyRestoreError) as caught:
            graphrefly.restore_graph(
                g.checkpoint(),
                registry={"bad": lambda config, at: (lambda: None, lambda ctx: None)},
            )
        assert str(caught.value) == (
            f"not restorable: n: recipe bad for the {sugar} n gives a setup; sugar has none"
        )


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (ValueError("factory failed"), "not restorable: n: factory failed"),
        (GraphReflyRestoreError("factory failed"), "not restorable: n: factory failed"),
        (
            GraphReflyRestoreError("not restorable: nested: missing recipe"),
            "not restorable: nested: missing recipe",
        ),
    ],
)
def test_restore_attributes_factory_exceptions_without_double_wrapping(
    error: Exception, message: str
) -> None:
    def factory(config: object, at: RecipeContext) -> Any:
        raise error

    with Graph() as g:
        g.node([], lambda ctx: None, name="n", recipe=Recipe("bad"))
        with pytest.raises(GraphReflyRestoreError) as caught:
            graphrefly.restore_graph(g.checkpoint(), registry={"bad": factory})
        assert str(caught.value) == message


def test_restore_does_not_convert_fatal_factory_failure_to_a_node_refusal() -> None:
    error = MemoryError("out of memory")

    def factory(config: object, at: RecipeContext) -> Any:
        raise error

    with Graph() as g:
        g.node([], lambda ctx: None, name="n", recipe=Recipe("bad"))
        with pytest.raises(MemoryError) as caught:
            graphrefly.restore_graph(g.checkpoint(), registry={"bad": factory})
        assert caught.value is error


@pytest.mark.parametrize(
    ("deps", "reason"),
    [
        (["absent"], "depends on absent, which is not in the checkpoint"),
        (["n"], "depends on itself"),
    ],
)
def test_restore_attributes_topology_refusals_to_the_known_node(
    deps: list[str], reason: str
) -> None:
    with Graph() as g:
        g.node([], lambda ctx: None, name="n", recipe=Recipe("r"))
        checkpoint = g.checkpoint()
        checkpoint["nodes"][0]["deps"] = deps
        with pytest.raises(GraphReflyRestoreError) as caught:
            graphrefly.restore_graph(
                checkpoint, registry={"r": lambda config, at: lambda ctx: None}
            )
        assert str(caught.value) == f"not restorable: n: {reason}"


@pytest.mark.parametrize(
    ("target", "path", "replacement"),
    [
        ("s", ("saved",), "delete"),
        ("s", ("saved",), None),
        ("s", ("saved", "values"), "delete"),
        ("s", ("saved", "values"), 17),
        ("s", ("saved", "ended"), "delete"),
        ("s", ("saved", "ended"), ["DATA", 23]),
        ("s", ("saved", "ended"), ["ERROR"]),
        ("s", ("saved", "ended"), ["ERROR", 23, 99]),
        ("s", ("saved", "ended"), ["ERROR", True]),
        ("s", ("saved", "ended"), ["COMPLETE", 99]),
        ("s", ("deps",), ["n"]),
        ("n", ("id",), "delete"),
        ("n", ("id",), 7),
        ("n", ("id",), "s"),
        ("n", ("kind",), "delete"),
        ("n", ("kind",), "derived"),
        ("n", ("deps",), "delete"),
        ("n", ("deps",), "s"),
        ("n", ("deps",), ["missing"]),
        ("n", ("deps",), ["n"]),
        ("n", ("recipe",), "delete"),
        ("n", ("recipe", "config"), "delete"),
        ("n", ("policies",), "delete"),
        ("n", ("policies", "quiet"), "delete"),
        ("n", ("policies", "quiet"), 1),
        ("n", ("policies", "complete"), "delete"),
        ("n", ("policies", "error"), "delete"),
        ("n", ("policies", "invalidate"), "delete"),
        ("n", ("policies", "complete"), "sometimes"),
        ("n", ("policies", "error"), None),
        ("n", ("policies", "invalidate"), True),
        ("n", ("saved",), "delete"),
        ("n", ("saved", "values"), "delete"),
        ("n", ("saved", "ended"), "delete"),
        ("n", ("saved", "ended"), ["RESOLVED"]),
        ("n", ("saved", "inputs"), "delete"),
        ("n", ("saved", "inputs", 0, "has"), "delete"),
        ("n", ("saved", "inputs", 0, "values"), "delete"),
        ("n", ("saved", "inputs", 0, "ended"), "delete"),
        ("n", ("saved", "inputs", 0, "ended"), ["COMPLETE", 3]),
        ("n", ("saved", "deps"), ["missing"]),
        ("n", ("saved", "deps"), ["n"]),
    ],
)
def test_restore_admits_all_records_before_graph_construction_or_factory_side_effects(
    monkeypatch: pytest.MonkeyPatch, target: str, path: tuple[Any, ...], replacement: Any
) -> None:
    from graphrefly import _facade

    with Graph() as g:
        g.node([], lambda ctx: None, name="first", recipe=Recipe("r"))
        s = g.state(17, name="s")
        n = g.node([s], lambda ctx: ctx.emit(ctx.deps[0].value), name="n", recipe=Recipe("r"))
        g.retain(n)  # open, so its record holds what it received (R-checkpoint@3)
        checkpoint = g.checkpoint()
    record = next(node for node in checkpoint["nodes"] if node["id"] == target)
    for key in path[:-1]:
        record = record[key]
    if replacement == "delete":
        del record[path[-1]]
    else:
        record[path[-1]] = replacement
    calls: list[str] = []

    def forbidden_graph(*args: Any, **kwargs: Any) -> Any:
        calls.append("graph")
        raise AssertionError("invalid snapshot reached graph construction")

    def forbidden_factory(config: object, at: RecipeContext) -> Any:
        calls.append("factory")
        raise AssertionError("invalid snapshot reached factory")

    monkeypatch.setattr(_facade, "Graph", forbidden_graph)
    with pytest.raises(GraphReflyRestoreError):
        graphrefly.restore_graph(checkpoint, registry={"r": forbidden_factory})
    assert calls == []


def test_empty_received_records_are_explicit_and_cold_snapshot_stays_cold() -> None:
    with Graph() as g:
        a = g.state(name="a")
        n = g.node([a], lambda ctx: None, name="n", recipe=Recipe("r"))
        g.node([], lambda ctx: None, name="cold", recipe=Recipe("r"))
        g.retain(n)
        checkpoint = g.checkpoint()
    saved = next(node for node in checkpoint["nodes"] if node["id"] == "n")["saved"]
    assert saved["inputs"] == [{"has": False, "values": [], "ended": None}]
    runs = []
    restored = graphrefly.restore_graph(
        checkpoint, registry={"r": lambda config, at: lambda ctx: runs.append(at.name)}
    )
    assert runs == []
    assert (
        next(node for node in restored.checkpoint()["nodes"] if node["id"] == "cold")["saved"]
        is None
    )
    restored.close()
