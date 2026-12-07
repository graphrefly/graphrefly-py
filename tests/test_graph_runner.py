"""The graph gives its nodes their runner (graphrefly-py:D36, graphrefly:D832).

``Graph(runner=...)`` and ``restore_graph(..., runner=...)`` take it, as they take the clock;
no node or operator takes one of its own, a graph without one refuses a node that needs one
when it is built, and a checkpoint holds neither. A runner whose jobs finish on another thread
is given as ``queued_runner(runner)``, which needs no graph.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterable, Awaitable, Callable
from threading import Event, Thread, get_ident
from typing import Any

import pytest

import graphrefly
from graphrefly import (
    Graph,
    GraphReentryQueue,
    HttpRequest,
    HttpResponse,
    HttpStreamChunkEvent,
    HttpStreamCompleteEvent,
    HttpStreamHead,
    HttpStreamHeadEvent,
    ManualClock,
    Message,
    Recipe,
    Signal,
    async_node,
    from_async_iter,
    from_awaitable,
    from_http,
    from_sse,
    restore_graph,
)
from graphrefly import operators as op
from graphrefly.exceptions import (
    GraphReflyRestoreError,
    GraphReflyRuntimeError,
    GraphReflyValueError,
)


class _Eager:
    """A runner that runs each job to its end where it is spawned, on the graph's thread."""

    def __init__(self) -> None:
        self.spawned = 0

    def spawn(self, job: Callable[[], Awaitable[None]]) -> object:
        self.spawned += 1
        asyncio.run(job())  # type: ignore[arg-type]
        return None


class _Threaded:
    """A runner whose jobs run, and finish, on a thread of their own."""

    def __init__(self) -> None:
        self.threads: list[Thread] = []
        self.worker_threads: list[int] = []
        self.errors: list[BaseException] = []

    def spawn(self, job: Callable[[], Awaitable[None]]) -> object:
        def target() -> None:
            self.worker_threads.append(get_ident())
            try:
                asyncio.run(job())  # type: ignore[arg-type]
            except BaseException as error:
                self.errors.append(error)

        thread = Thread(target=target)
        self.threads.append(thread)
        thread.start()
        return thread

    def join(self) -> None:
        for thread in self.threads:
            thread.join(timeout=5)
            assert not thread.is_alive()


class _Http:
    async def request(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse(status=200, body=request.url.encode())

    def stream(self, _request: HttpRequest) -> AsyncIterable[object]:
        async def events() -> Any:
            head = HttpStreamHead(status=200, headers=(("content-type", "text/event-stream"),))
            yield HttpStreamHeadEvent(head)
            yield HttpStreamChunkEvent(b"data: hi\n\n")
            yield HttpStreamCompleteEvent()

        return events()


async def _seven() -> int:
    return 7


async def _values() -> Any:
    yield 1
    yield 2


async def _double(value: int) -> int:
    return value * 2


def _f(value: int, _signal: Signal) -> int:
    return value * 10


def _data(seen: list[Message[Any]]) -> list[object]:
    return [m[1] for m in seen if m[0] == "DATA"]


_Build = Callable[[Graph], Any]

# Every node that needs a runner, built with none of its own.
_ASYNC_NODES: list[tuple[str, _Build]] = [
    ("from_awaitable", lambda g: from_awaitable(g, _seven, name="x")),
    ("from_async_iter", lambda g: from_async_iter(g, _values, name="x")),
    ("async_node", lambda g: async_node(g, [g.state(3, name="s")], _double, name="x")),
    ("from_http", lambda g: from_http(g, "https://example.test", driver=_Http(), name="x")),
    ("from_sse", lambda g: from_sse(g, "https://example.test", stream_driver=_Http(), name="x")),
    ("latest_async", lambda g: op.latest_async(g, g.state(3, name="s"), _f, name="x")),
]


@pytest.mark.parametrize(("where", "build"), _ASYNC_NODES, ids=[w for w, _ in _ASYNC_NODES])
def test_the_graph_runner_runs_the_jobs_of_every_async_node(where: str, build: _Build) -> None:
    runner = _Eager()
    g = Graph(runner=runner)
    node = build(g)
    seen: list[Message[Any]] = []
    with node.subscribe(seen.extend):
        assert runner.spawned == 1, where
    assert _data(seen), where


@pytest.mark.parametrize(("where", "build"), _ASYNC_NODES, ids=[w for w, _ in _ASYNC_NODES])
def test_a_graph_without_a_runner_refuses_an_async_node_when_it_is_built(
    where: str, build: _Build
) -> None:
    g = Graph()
    with pytest.raises(GraphReflyValueError, match=r"Graph\(runner=\.\.\.\)") as refused:
        build(g)
    assert where in str(refused.value)
    # Nothing of the refused node is left: at most the state the build made for it to read.
    assert [row["id"] for row in g.describe()] in ([], ["s"])
    assert g.state(name="x").name == "x"


def test_a_closed_graph_says_so_before_it_says_it_has_no_runner() -> None:
    g = Graph()
    s = g.state(3, name="s")
    g.close()
    http = _Http()
    builds: list[Callable[[], Any]] = [
        lambda: from_awaitable(g, _seven),
        lambda: from_async_iter(g, _values),
        lambda: async_node(g, [s], _double),
        lambda: from_http(g, "https://example.test", driver=http),
        lambda: from_sse(g, "https://example.test", stream_driver=http),
        lambda: op.latest_async(g, s, _f),
    ]
    for build in builds:
        with pytest.raises(GraphReflyRuntimeError, match="closed"):
            build()


def test_another_thread_is_refused_before_the_missing_runner() -> None:
    g = Graph()
    s = g.state(3, name="s")
    errors: list[BaseException] = []

    def target() -> None:
        try:
            op.latest_async(g, s, _f)
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=target)
    thread.start()
    thread.join(timeout=5)
    assert len(errors) == 1
    assert isinstance(errors[0], GraphReflyRuntimeError)
    assert "thread" in str(errors[0]) and "runner" not in str(errors[0])


def test_no_node_takes_a_runner_of_its_own() -> None:
    runner = _Eager()
    g = Graph(runner=runner)
    s = g.state(3, name="s")
    http = _Http()
    with pytest.raises(TypeError):
        from_awaitable(g, _seven, runner=runner)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        from_async_iter(g, _values, runner=runner)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        async_node(g, [s], _double, runner=runner)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        from_http(g, "https://example.test", driver=http, runner=runner)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        from_sse(  # type: ignore[call-arg]
            g, "https://example.test", stream_driver=http, runner=runner
        )
    with pytest.raises(TypeError):
        op.latest_async(g, s, _f, runner=runner)  # type: ignore[call-arg]
    # The shape that took the runner by position is gone too, with no alias.
    with pytest.raises(TypeError):
        from_awaitable(g, runner, _seven)  # type: ignore[call-arg, arg-type]
    with pytest.raises(TypeError):
        from_async_iter(g, runner, _values)  # type: ignore[call-arg, arg-type]
    with pytest.raises(TypeError):
        async_node(g, [s], runner, _double)  # type: ignore[call-arg, arg-type]
    assert runner.spawned == 0


def test_a_graph_refuses_a_runner_without_spawn() -> None:
    with pytest.raises(GraphReflyValueError, match="spawn"):
        Graph(runner=object())  # type: ignore[arg-type]
    with pytest.raises(GraphReflyValueError, match="spawn"):
        graphrefly.queued_runner(object())  # type: ignore[arg-type]


def test_async_recipes_and_wrap_runner_are_gone() -> None:
    assert not hasattr(op, "async_recipes")
    assert "async_recipes" not in op.__all__
    assert not hasattr(GraphReentryQueue, "wrap_runner")
    assert "queued_runner" in graphrefly.__all__


def _saved_latest_async(runner: Any, clock: Any = None) -> tuple[Any, dict[str, Any]]:
    g = Graph(runner=runner, clock=clock)
    s = g.state(1, name="s")
    op.latest_async(g, s, _f, name="x", recipe=Recipe("f"))
    return g.checkpoint(), {**op.OPERATOR_RECIPES, "f": lambda _config, _at: _f}


def test_a_restore_gives_the_restored_latest_async_its_runner() -> None:
    """The operator registry is static: the restored graph's runner runs the jobs."""

    checkpoint, registry = _saved_latest_async(_Eager())
    runner = _Eager()
    restored = restore_graph(checkpoint, registry=registry, runner=runner)
    x = restored.find("x")
    s = restored.find("s")
    assert x is not None and s is not None
    seen: list[Message[Any]] = []
    with x.subscribe(seen.extend):
        s.set(2)  # type: ignore[attr-defined]
    assert runner.spawned >= 1
    assert 20 in _data(seen)


def test_a_restore_without_a_runner_refuses_a_latest_async() -> None:
    checkpoint, registry = _saved_latest_async(_Eager())
    with pytest.raises(GraphReflyRestoreError, match=r"not restorable: x: .*runner=\.\.\."):
        restore_graph(checkpoint, registry=registry)


def test_a_checkpoint_holds_neither_the_clock_nor_the_runner() -> None:
    with_both, _ = _saved_latest_async(_Eager(), ManualClock())
    other_runner_no_clock, _ = _saved_latest_async(_Threaded())
    assert json.dumps(with_both, sort_keys=True) == json.dumps(
        other_runner_no_clock, sort_keys=True
    )
    text = json.dumps(with_both)
    assert "runner" not in text and "clock" not in text


def test_a_queued_runner_gives_another_threads_results_to_the_graphs_reentry_queue() -> None:
    runner = _Threaded()
    g = Graph(runner=graphrefly.queued_runner(runner))
    node = from_awaitable(g, _seven, name="x")
    seen: list[Message[Any]] = []
    with node.subscribe(seen.extend):
        runner.join()
        assert runner.worker_threads and runner.worker_threads[0] != get_ident()
        assert runner.errors == []
        queue = g.reentry_queue()
        assert queue.pending_count == 1
        assert _data(seen) == []
        assert queue.drain() == 1
    assert _data(seen) == [7]


def test_a_runner_not_said_to_be_queued_still_fails_on_another_thread() -> None:
    runner = _Threaded()
    g = Graph(runner=runner)
    node = from_awaitable(g, _seven, name="x")
    seen: list[Message[Any]] = []
    with node.subscribe(seen.extend):
        runner.join()
        assert g.reentry_queue().pending_count == 0
    assert _data(seen) == []
    assert len(runner.errors) == 1
    assert isinstance(runner.errors[0], GraphReflyRuntimeError)
    assert "owner thread" in str(runner.errors[0])
    assert "queued_runner(runner)" in str(runner.errors[0])


def test_a_restore_takes_a_queued_runner_and_drains_its_own_queue() -> None:
    """What wrap_runner could not do: it needed the graph the restore was still to build."""

    checkpoint, registry = _saved_latest_async(_Eager())

    async def slow(value: int) -> int:
        await asyncio.sleep(0)
        return value * 10

    registry["f"] = lambda _config, _at: lambda value, _signal: slow(value)
    runner = _Threaded()
    restored = restore_graph(checkpoint, registry=registry, runner=graphrefly.queued_runner(runner))
    x = restored.find("x")
    s = restored.find("s")
    assert x is not None and s is not None
    seen: list[Message[Any]] = []
    with x.subscribe(seen.extend):
        s.set(4)  # type: ignore[attr-defined]
        runner.join()
        assert runner.errors == []
        assert 40 not in _data(seen)
        assert restored.reentry_queue().drain() >= 1
    assert _data(seen)[-1] == 40


def test_one_queued_runner_serves_two_graphs_each_with_its_own_queue() -> None:
    runner = _Threaded()
    queued = graphrefly.queued_runner(runner)
    a = Graph(runner=queued)
    b = Graph(runner=queued)
    seen_a: list[Message[Any]] = []
    seen_b: list[Message[Any]] = []
    with (
        from_awaitable(a, _seven, name="x").subscribe(seen_a.extend),
        from_awaitable(b, _seven, name="x").subscribe(seen_b.extend),
    ):
        runner.join()
        assert a.reentry_queue() is not b.reentry_queue()
        assert a.reentry_queue().drain() == 1
        assert _data(seen_a) == [7]
        assert _data(seen_b) == []
        assert b.reentry_queue().drain() == 1
    assert _data(seen_b) == [7]


def test_closing_the_queue_cancels_what_is_under_way_and_later_activations_use_the_new_one() -> (
    None
):
    """A node takes the graph's queue at each activation, not when it is built: a node built
    before the host closed the queue works again on the queue the graph has then."""

    runner = _Threaded()
    g = Graph(runner=graphrefly.queued_runner(runner))
    old = from_awaitable(g, _seven, name="old")
    seen: list[Message[Any]] = []
    with old.subscribe(seen.extend):
        runner.join()
        first = g.reentry_queue()
        assert first.pending_count == 1
        first.close()  # the result that waited is dropped
        assert g.reentry_queue() is not first
        assert g.reentry_queue().drain() == 0
    assert _data(seen) == []
    with old.subscribe(seen.extend):  # a new activation, on the graph's new queue
        runner.join()
        assert g.reentry_queue().drain() == 1
    assert _data(seen) == [7]
    new = from_awaitable(g, _seven, name="new")
    with new.subscribe(seen.extend):
        runner.join()
        assert g.reentry_queue().drain() == 1
    assert _data(seen) == [7, 7]


def test_a_latest_async_goes_on_after_the_queue_was_closed_under_it() -> None:
    """Each job is started on the graph's queue of that moment: after a close the next input's
    job publishes, and the source's COMPLETE still completes the operator."""

    async def slow(value: int) -> int:
        await asyncio.sleep(0)
        return value * 10

    runner = _Threaded()
    g = Graph(runner=graphrefly.queued_runner(runner))
    s = g.state(1, name="s")
    x = op.latest_async(g, s, lambda value, _signal: slow(value), name="x")
    seen: list[Message[Any]] = []
    with x.subscribe(seen.extend):
        runner.join()
        g.reentry_queue().close()  # the job for 1 is lost with the queue
        s.set(2)
        s.complete()
        runner.join()
        assert runner.errors == []
        assert g.reentry_queue().drain() == 1
    assert _data(seen) == [20]
    assert seen[-1] == ("COMPLETE",)


def test_a_restored_latest_async_goes_on_after_the_queue_was_closed() -> None:
    checkpoint, registry = _saved_latest_async(_Eager())

    async def slow(value: int) -> int:
        await asyncio.sleep(0)
        return value * 10

    registry["f"] = lambda _config, _at: lambda value, _signal: slow(value)
    runner = _Threaded()
    restored = restore_graph(checkpoint, registry=registry, runner=graphrefly.queued_runner(runner))
    restored.reentry_queue().close()
    x = restored.find("x")
    s = restored.find("s")
    assert x is not None and s is not None
    seen: list[Message[Any]] = []
    with x.subscribe(seen.extend):
        s.set(4)  # type: ignore[attr-defined]
        runner.join()
        assert restored.reentry_queue().drain() >= 1
    assert _data(seen)[-1] == 40


def test_a_job_under_way_when_the_queue_closes_is_dropped_and_the_node_goes_on() -> None:
    """The close is a cancellation on purpose (graphrefly-py:D32): the job's late result goes
    to no queue, the node sends nothing for it, and its next input's job publishes."""

    started, release = Event(), Event()

    async def gated(value: int) -> int:
        if value == 1:
            started.set()
            release.wait(5)
        return value * 10

    runner = _Threaded()
    g = Graph(runner=graphrefly.queued_runner(runner))
    s = g.state(1, name="s")
    x = op.latest_async(g, s, lambda value, _signal: gated(value), name="x")
    seen: list[Message[Any]] = []
    with x.subscribe(seen.extend):
        assert started.wait(5)
        first = g.reentry_queue()
        first.close()  # while the job for 1 runs
        release.set()
        runner.join()
        assert runner.errors == []
        assert first.pending_count == 0
        assert g.reentry_queue().pending_count == 0
        assert _data(seen) == []
        s.set(2)
        runner.join()
        assert g.reentry_queue().drain() == 1
    assert _data(seen) == [20]


def test_an_activation_on_a_closed_graph_starts_no_job_and_makes_no_queue() -> None:
    runner = _Threaded()
    g = Graph(runner=graphrefly.queued_runner(runner))
    from_awaitable(g, _seven, name="x")
    g.close()
    # Below the facade, which refuses every request on a closed graph.
    g._kernel.subscribe("late", "x")
    assert runner.threads == []
    assert g._reentry_queue is None
    assert g._kernel.get("x").ended is None  # and the node is not ended for it
