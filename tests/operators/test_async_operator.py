"""latest_async: what the canonical traces cannot show (https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

The traces run it on jobs the test settles; these hold the build-time refusals, real asyncio
runners whose results re-enter on the graph's owner thread, and a restore that needs a runner.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from threading import Thread, get_ident
from typing import Any

import pytest

from graphrefly import Graph, Message, Recipe, Signal, asyncio_runner, restore_graph
from graphrefly import operators as op
from graphrefly.exceptions import GraphReflyRestoreError, GraphReflyValueError


def _data(seen: list[Message[Any]]) -> list[object]:
    return [m[1] for m in seen if m[0] == "DATA"]


class _NoLoop:
    def spawn(self, job: Callable[[], Awaitable[None]]) -> object:  # pragma: no cover
        raise AssertionError("never spawned")


def test_runner_given_by_position_is_refused() -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(TypeError):
        op.latest_async(g, s, lambda v, _signal: v, _NoLoop())  # type: ignore[misc]


def test_f_that_is_not_callable_and_a_runner_without_spawn_are_refused() -> None:
    g = Graph()
    s = g.state(name="s")
    with pytest.raises(GraphReflyValueError, match="callback"):
        op.latest_async(g, s, 3, runner=_NoLoop())  # type: ignore[arg-type]
    with pytest.raises(GraphReflyValueError, match="spawn"):
        op.latest_async(g, s, lambda v, _signal: v, runner=object())  # type: ignore[arg-type]
    assert g.find("latestAsync") is None


def test_asyncio_runner_publishes_the_newest_job_on_the_owner_thread() -> None:
    async def main() -> tuple[list[Message[Any]], list[int], list[object], int]:
        g = Graph()
        owner = get_ident()
        s = g.state(name="s")
        threads: list[int] = []
        aborted: list[object] = []

        async def work(value: int) -> int:
            await asyncio.sleep(0.01 if value == 1 else 0)
            return value * 10

        def f(value: int, signal: Signal) -> Awaitable[int]:
            signal.on_abort(lambda: aborted.append(value))
            return work(value)

        x = op.latest_async(g, s, f, runner=asyncio_runner())
        seen: list[Message[Any]] = []

        def sink(array: Any) -> None:
            threads.append(get_ident())
            seen.extend(array)

        with x.subscribe(sink):
            s.set(1)
            s.set(2)  # aborts the job for 1
            for _ in range(100):
                if _data(seen):
                    break
                await asyncio.sleep(0.005)
            await asyncio.sleep(0.02)  # the job for 1 would have resolved by now
        return seen, threads, aborted, owner

    seen, threads, aborted, owner = asyncio.run(main())
    assert _data(seen) == [20]
    assert aborted == [1]
    assert set(threads) == {owner}


def test_a_plain_result_is_a_later_wave_and_a_failure_ends_with_its_message() -> None:
    async def main() -> tuple[list[Message[Any]], list[Message[Any]]]:
        g = Graph()
        s = g.state(name="s")

        def f(value: int, _signal: Signal) -> object:
            if value == 9:

                async def fail() -> int:
                    raise ValueError("bad")

                return fail()
            return value + 1  # a plain value is the result itself

        x = op.latest_async(g, s, f, runner=asyncio_runner())
        seen: list[Message[Any]] = []
        with x.subscribe(seen.extend):
            s.set(1)
            in_the_wave = list(seen)
            for _ in range(100):
                if _data(seen):
                    break
                await asyncio.sleep(0)
            s.set(9)
            for _ in range(100):
                if seen[-1][0] == "ERROR":
                    break
                await asyncio.sleep(0)
        return in_the_wave, seen

    in_the_wave, seen = asyncio.run(main())
    assert _data(in_the_wave) == []
    assert _data(seen) == [2]
    assert seen[-1] == ("ERROR", "bad")


class _ThreadedAsyncio:
    """Runs each job on an asyncio loop of a thread of its own."""

    def __init__(self) -> None:
        self.threads: list[Thread] = []
        self.worker_threads: list[int] = []

    def spawn(self, job: Callable[[], Awaitable[None]]) -> Thread:
        def target() -> None:
            self.worker_threads.append(get_ident())
            asyncio.run(job())  # type: ignore[arg-type]

        thread = Thread(target=target)
        self.threads.append(thread)
        thread.start()
        return thread


def test_a_job_on_another_thread_re_enters_through_the_reentry_queue() -> None:
    g = Graph()
    queue = g.reentry_queue()
    runner = _ThreadedAsyncio()
    s = g.state(name="s")

    async def f(value: int, _signal: Signal) -> int:
        await asyncio.sleep(0)
        return value * 10

    x = op.latest_async(g, s, f, runner=queue.wrap_runner(runner))
    seen: list[Message[Any]] = []
    with x.subscribe(seen.extend):
        s.set(4)
        for thread in runner.threads:
            thread.join(timeout=5)
        assert runner.worker_threads and runner.worker_threads[0] != get_ident()
        assert _data(seen) == []
        assert queue.drain() == 1
    assert _data(seen) == [40]


def test_restore_needs_a_runner() -> None:
    g = Graph()
    s = g.state(name="s")

    def f(value: int, _signal: Signal) -> int:
        return value

    x = op.latest_async(g, s, f, runner=asyncio_runner(), recipe=Recipe("f"))
    checkpoint = g.checkpoint()
    assert g.definition(x).recipe == Recipe(
        "operators.latestAsync", {"f": {"ref": "f", "config": None}}
    )
    registry = {**op.OPERATOR_RECIPES, "f": lambda _config, _at: f}
    with pytest.raises(GraphReflyRestoreError, match="runner"):
        restore_graph(checkpoint, registry=registry)


def test_async_recipes_restores_latest_async_on_its_runner() -> None:
    """graphrefly-py:D31: the registry entry bound to a runner rebuilds latest_async."""

    async def main() -> list[object]:
        runner = asyncio_runner()
        g = Graph()
        s = g.state(1, name="s")

        def f(value: int, _signal: Signal) -> int:
            return value * 10

        op.latest_async(g, s, f, runner=runner, recipe=Recipe("f"), name="x")
        checkpoint = g.checkpoint()
        registry = {**op.OPERATOR_RECIPES, **op.async_recipes(runner), "f": lambda c, at: f}
        restored = restore_graph(checkpoint, registry=registry)
        seen: list[Message[Any]] = []
        x = restored.find("x")
        assert x is not None
        x.subscribe(seen.extend)
        restored.find("s").set(2)  # type: ignore[union-attr]
        for _ in range(5):
            await asyncio.sleep(0)
            restored.reentry_queue().drain()
        return _data(seen)

    assert 20 in asyncio.run(main())
    with pytest.raises(Exception, match="AsyncRunner"):
        op.async_recipes(object())  # type: ignore[arg-type]


def test_a_lost_job_ends_latest_async_with_error() -> None:
    """A job whose coroutine is closed unfinished, not dropped on purpose, ends the operator
    as a lost job of async_node does."""

    class _Pending:
        def __await__(self) -> Any:
            while True:
                yield

    class _Held:
        def __init__(self) -> None:
            self.coroutines: list[Any] = []

        def spawn(self, job: Any) -> object:
            coroutine = job()
            coroutine.send(None)
            self.coroutines.append(coroutine)
            return object()

    runner = _Held()
    g = Graph()
    s = g.state(1, name="s")
    x = op.latest_async(g, s, lambda value, signal: _Pending(), runner=runner, name="x")
    seen: list[Message[Any]] = []
    x.subscribe(seen.extend)
    runner.coroutines[0].close()
    assert not g.closed
    assert ("ERROR", "the async job was closed before it finished") in seen


def test_a_stale_or_late_lost_job_sends_nothing() -> None:
    class _Pending:
        def __await__(self) -> Any:
            while True:
                yield

    class _Held:
        def __init__(self) -> None:
            self.coroutines: list[Any] = []

        def spawn(self, job: Any) -> object:
            coroutine = job()
            coroutine.send(None)
            self.coroutines.append(coroutine)
            return object()

    runner = _Held()
    g = Graph()
    s = g.state(1, name="s")
    x = op.latest_async(g, s, lambda value, signal: _Pending(), runner=runner, name="x")
    seen: list[Message[Any]] = []
    x.subscribe(seen.extend)
    s.set(2)  # job 1 is stale now
    runner.coroutines[0].close()
    assert not any(m[0] == "ERROR" for m in seen)
    s.error("ended")  # the operator ends; job 2 is lost after that
    runner.coroutines[1].close()
    assert [m for m in seen if m[0] == "ERROR"] == [("ERROR", "ended")]
