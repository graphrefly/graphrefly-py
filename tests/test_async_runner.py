import asyncio
import sys
from collections.abc import Awaitable, Callable
from threading import Event, Thread, get_ident
from types import ModuleType
from typing import Any

import pytest

import graphrefly
from graphrefly import (
    SENTINEL,
    CallbackError,
    Ctx,
    Graph,
    GraphReflyCheckpointError,
    GraphReflyRuntimeError,
    GraphReflyValueError,
    Message,
    anyio_runner,
    async_node,
    asyncio_runner,
    from_async_iter,
    from_awaitable,
    trio_runner,
)
from graphrefly._async import _AsyncJob, _GraphReentryCompletion
from graphrefly._facade import _GraphLifetime


class ManualTask:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class ManualRunner:
    def __init__(self) -> None:
        self.jobs: list[Callable[[], Awaitable[None]]] = []
        self.tasks: list[ManualTask] = []

    def spawn(self, job: Callable[[], Awaitable[None]]) -> ManualTask:
        task = ManualTask()
        self.jobs.append(job)
        self.tasks.append(task)
        return task

    def cancel(self, task: object | None) -> None:
        if isinstance(task, ManualTask):
            task.cancel()

    def run(self, index: int) -> None:
        asyncio.run(self.jobs[index]())


class ThreadTask:
    def __init__(self, thread: Thread) -> None:
        self.thread = thread
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class ThreadedRunner:
    def __init__(self) -> None:
        self.tasks: list[ThreadTask] = []
        self.errors: list[BaseException] = []
        self.worker_threads: list[int] = []

    def spawn(self, job: Callable[[], Awaitable[None]]) -> ThreadTask:
        task: ThreadTask

        def target() -> None:
            self.worker_threads.append(get_ident())
            try:
                asyncio.run(job())
            except BaseException as error:
                self.errors.append(error)

        thread = Thread(target=target)
        task = ThreadTask(thread)
        self.tasks.append(task)
        thread.start()
        return task

    def cancel(self, task: object | None) -> None:
        if isinstance(task, ThreadTask):
            task.cancel()

    def join(self, index: int = 0) -> None:
        self.tasks[index].thread.join(timeout=5)
        assert not self.tasks[index].thread.is_alive()
        assert self.errors == []


class FakeCancelScope:
    instances: list["FakeCancelScope"] = []

    def __init__(self) -> None:
        self.cancelled = False
        self.cancel_calls = 0
        FakeCancelScope.instances.append(self)

    def __enter__(self) -> "FakeCancelScope":
        return self

    def __exit__(
        self,
        _exc_type: object,
        _exc: object,
        _traceback: object,
    ) -> bool:
        return False

    def cancel(self) -> None:
        self.cancelled = True
        self.cancel_calls += 1


class FakeStartSoonOwner:
    def __init__(self) -> None:
        self.started: list[tuple[Callable[..., Awaitable[None]], tuple[object, ...]]] = []

    def start_soon(self, async_fn: Callable[..., Awaitable[None]], *args: object) -> None:
        self.started.append((async_fn, args))

    def run(self, index: int = 0) -> None:
        async_fn, args = self.started[index]
        asyncio.run(async_fn(*args))


def install_fake_cancel_scope_module(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    FakeCancelScope.instances.clear()
    module = ModuleType(name)
    module.CancelScope = FakeCancelScope  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, name, module)


def test_from_awaitable_source_emits_data_then_complete():
    graph = Graph()
    runner = ManualRunner()
    seen: list[Message[object]] = []
    calls = 0

    def factory() -> Awaitable[int]:
        nonlocal calls
        calls += 1

        async def work() -> int:
            return 42

        return work()

    node = from_awaitable(graph, runner, factory, name="awaitable")
    with node.subscribe(seen.extend):
        assert calls == 0
        assert len(runner.jobs) == 1
        runner.run(0)
        assert node.cache() == 42

    assert calls == 1
    assert [msg[0] for msg in seen[-2:]] == ["DATA", "COMPLETE"]
    assert ("DATA", 42) in seen
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_from_async_iter_source_emits_yields_then_complete():
    graph = Graph()
    runner = ManualRunner()
    seen: list[Message[object]] = []

    async def values():
        yield "a"
        yield "b"

    node = from_async_iter(graph, runner, values, name="aiter")
    with node.subscribe(seen.extend):
        runner.run(0)
        assert node.cache() == "b"

    assert [msg[1] for msg in seen if msg[0] == "DATA"] == ["a", "b"]
    assert seen[-1] == ("COMPLETE",)


def test_asyncio_runner_uses_caller_owned_loop():
    async def main() -> None:
        graph = Graph()
        seen: list[Message[object]] = []

        async def work() -> int:
            return 9

        node = from_awaitable(graph, asyncio_runner(), work, name="asyncio_source")
        with node.subscribe(seen.extend):
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert node.cache() == 9

        assert ("DATA", 9) in seen

    asyncio.run(main())


def test_trio_runner_uses_caller_owned_nursery_start_soon(monkeypatch):
    install_fake_cancel_scope_module(monkeypatch, "trio")
    nursery = FakeStartSoonOwner()
    runner = trio_runner(nursery)
    events: list[tuple[str, bool]] = []

    async def work() -> None:
        events.append(("work", FakeCancelScope.instances[-1].cancelled))

    task = runner.spawn(work)
    runner.cancel(task)

    assert len(nursery.started) == 1
    nursery.run()
    assert events == []
    assert FakeCancelScope.instances[-1].cancel_calls == 1


def test_anyio_runner_wraps_reentry_queue_without_owning_task_group(monkeypatch):
    install_fake_cancel_scope_module(monkeypatch, "anyio")
    graph = Graph()
    queue = graph.reentry_queue()
    task_group = FakeStartSoonOwner()
    runner = queue.wrap_runner(anyio_runner(task_group))
    seen: list[Message[object]] = []

    async def work() -> int:
        return 11

    node = from_awaitable(graph, runner, work, name="anyio_source")
    with node.subscribe(seen.extend):
        assert len(task_group.started) == 1
        task_group.run()
        assert queue.pending_count == 1
        assert not node.has_value
        assert queue.drain() == 1
        assert node.cache() == 11

    assert ("DATA", 11) in seen


def test_trio_runner_wraps_reentry_queue_without_owning_nursery(monkeypatch):
    install_fake_cancel_scope_module(monkeypatch, "trio")
    graph = Graph()
    queue = graph.reentry_queue()
    nursery = FakeStartSoonOwner()
    runner = queue.wrap_runner(trio_runner(nursery))
    seen: list[Message[object]] = []

    async def work() -> int:
        return 10

    node = from_awaitable(graph, runner, work, name="trio_source")
    with node.subscribe(seen.extend):
        assert len(nursery.started) == 1
        nursery.run()
        assert queue.pending_count == 1
        assert not node.has_value
        assert queue.drain() == 1
        assert node.cache() == 10

    assert ("DATA", 10) in seen


def test_trio_runner_deactivation_cancels_private_job_scope(monkeypatch):
    install_fake_cancel_scope_module(monkeypatch, "trio")
    graph = Graph()
    nursery = FakeStartSoonOwner()
    runner = trio_runner(nursery)
    seen: list[Message[object]] = []

    async def work() -> int:
        return 12

    node = from_awaitable(graph, runner, work, name="trio_cancel")
    stop = node.subscribe(seen.extend)
    stop()
    nursery.run()

    assert FakeCancelScope.instances[-1].cancelled is True
    assert not node.has_value
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_trio_runner_rejects_wrong_thread_spawn_and_cancel(monkeypatch):
    install_fake_cancel_scope_module(monkeypatch, "trio")
    nursery = FakeStartSoonOwner()
    runner = trio_runner(nursery)
    errors: list[BaseException] = []

    async def work() -> None:
        return None

    def spawn_target() -> None:
        try:
            runner.spawn(work)
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=spawn_target)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive()

    assert len(nursery.started) == 0
    assert len(errors) == 1
    assert isinstance(errors[0], GraphReflyRuntimeError)
    assert "owner thread" in str(errors[0])

    task = runner.spawn(work)
    errors.clear()

    def cancel_target() -> None:
        try:
            runner.cancel(task)
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=cancel_target)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive()

    assert len(errors) == 1
    assert isinstance(errors[0], GraphReflyRuntimeError)
    assert FakeCancelScope.instances == []


def test_anyio_runner_graph_close_cancels_private_job_scope(monkeypatch):
    install_fake_cancel_scope_module(monkeypatch, "anyio")
    graph = Graph()
    task_group = FakeStartSoonOwner()
    runner = anyio_runner(task_group)
    seen: list[Message[object]] = []

    async def work() -> int:
        return 13

    node = from_awaitable(graph, runner, work, name="anyio_cancel")
    node.subscribe(seen.extend)
    graph.close()
    task_group.run()

    assert FakeCancelScope.instances[-1].cancelled is True
    with pytest.raises(GraphReflyRuntimeError, match="GraphReFly graph is closed"):
        _ = node.has_value
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_anyio_runner_exception_typed_cancellation_is_cleanup_not_graph_error(monkeypatch):
    install_fake_cancel_scope_module(monkeypatch, "anyio")
    graph = Graph()
    task_group = FakeStartSoonOwner()
    runner = anyio_runner(task_group)
    seen: list[Message[object]] = []

    class BackendCancelledError(Exception):
        pass

    async def work() -> int:
        raise BackendCancelledError("cancelled")

    node = from_awaitable(graph, runner, work, name="anyio_exception_cancel")
    with node.subscribe(seen.extend):
        task_group.run()

    assert not node.has_value
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_trio_anyio_adapters_are_public_without_importing_optional_dependencies():
    assert "trio_runner" in graphrefly.__all__
    assert "anyio_runner" in graphrefly.__all__
    assert callable(graphrefly.trio_runner)
    assert callable(graphrefly.anyio_runner)


def test_reentry_queue_enqueues_cross_thread_completion_and_owner_thread_drain_applies_it():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    seen: list[Message[object]] = []

    async def work() -> int:
        return 42

    node = from_awaitable(graph, queue.wrap_runner(runner), work, name="queued_awaitable")
    with node.subscribe(seen.extend):
        runner.join()
        assert runner.worker_threads[0] != get_ident()
        assert queue.pending_count == 1
        assert not node.has_value
        assert queue.drain() == 1
        assert node.cache() == 42

    assert [msg[0] for msg in seen[-2:]] == ["DATA", "COMPLETE"]
    assert ("DATA", 42) in seen


def test_reentry_queue_drain_rejects_non_owner_thread():
    graph = Graph()
    queue = graph.reentry_queue()
    errors: list[BaseException] = []

    def target() -> None:
        try:
            queue.drain()
        except BaseException as error:
            errors.append(error)

    thread = Thread(target=target)
    thread.start()
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], GraphReflyRuntimeError)
    assert "owner thread" in str(errors[0])
    assert queue.drain() == 0


def test_reentry_queue_wrapped_runner_must_belong_to_target_graph():
    graph_a = Graph()
    graph_b = Graph()
    runner = graph_a.reentry_queue().wrap_runner(ManualRunner())

    async def work() -> int:
        return 1

    with pytest.raises(GraphReflyRuntimeError, match="target Graph"):
        from_awaitable(graph_b, runner, work, name="wrong_graph_source")

    source = graph_b.state(1, name="source")
    with pytest.raises(GraphReflyRuntimeError, match="target Graph"):
        async_node(graph_b, [source], runner, work, name="wrong_graph_node")


def test_reentry_queue_closed_wrapped_runner_is_rejected_before_activation():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = queue.wrap_runner(ManualRunner())
    queue.close()

    async def work() -> int:
        return 1

    with pytest.raises(GraphReflyRuntimeError, match="queue is closed"):
        from_awaitable(graph, runner, work, name="closed_queue_source")


def test_reentry_queue_closed_after_node_construction_does_not_spawn_on_activation():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    seen: list[Message[object]] = []

    async def work() -> int:
        return 1

    node = from_awaitable(graph, queue.wrap_runner(runner), work, name="close_before_sub")
    queue.close()

    with node.subscribe(seen.extend):
        pass

    assert runner.tasks == []
    assert queue.pending_count == 0
    assert not node.has_value
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_reentry_queue_drain_respects_max_items_fifo():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    seen: list[Message[object]] = []

    async def values():
        yield "a"
        yield "b"

    node = from_async_iter(graph, queue.wrap_runner(runner), values, name="queued_iter")
    with node.subscribe(seen.extend):
        runner.join()
        assert queue.pending_count == 3
        assert queue.drain(max_items=2) == 2
        assert [msg[1] for msg in seen if msg[0] == "DATA"] == ["a", "b"]
        assert queue.pending_count == 1
        assert queue.drain(max_items=1) == 1

    assert seen[-1] == ("COMPLETE",)


def test_reentry_queue_graph_close_drops_pending_completions_without_graph_error():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    seen: list[Message[object]] = []

    async def work() -> int:
        return 7

    node = from_awaitable(graph, queue.wrap_runner(runner), work, name="queued_close")
    stop = node.subscribe(seen.extend)
    runner.join()
    assert queue.pending_count == 1

    graph.close()

    assert graph.closed is True
    assert stop.closed is True
    assert queue.closed is True
    assert queue.pending_count == 0
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_reentry_queue_fatal_completion_poison_closes_without_graph_error():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    seen: list[Message[object]] = []

    async def work() -> int:
        raise KeyboardInterrupt("stop")

    node = from_awaitable(graph, queue.wrap_runner(runner), work, name="queued_fatal")
    stop = node.subscribe(seen.extend)
    runner.join()
    assert queue.pending_count == 1

    with pytest.raises(KeyboardInterrupt, match="stop"):
        queue.drain()

    assert graph.closed is True
    assert stop.closed is True
    assert queue.closed is True
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_reentry_queue_deactivation_drops_pending_completion_without_graph_error():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    source = graph.state(1, name="source")
    seen: list[Message[object]] = []
    entered = Event()
    release = Event()

    async def compute(value: int) -> int:
        entered.set()
        assert release.wait(timeout=5)
        return value + 1

    node = async_node(graph, [source], queue.wrap_runner(runner), compute, name="queued_cleanup")
    stop = node.subscribe(seen.extend)
    assert entered.wait(timeout=5)
    assert queue.pending_count == 0

    stop()

    assert runner.tasks[0].cancelled is True
    release.set()
    runner.join()
    assert queue.drain() == 0
    assert not node.has_value
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_reentry_queue_close_cancels_active_queue_owned_job_without_graph_error():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    source = graph.state(1, name="source")
    seen: list[Message[object]] = []
    entered = Event()
    release = Event()

    async def compute(value: int) -> int:
        entered.set()
        assert release.wait(timeout=5)
        return value + 1

    node = async_node(graph, [source], queue.wrap_runner(runner), compute, name="queued_active")
    with node.subscribe(seen.extend):
        assert entered.wait(timeout=5)
        queue.close()
        assert runner.tasks[0].cancelled is True
        release.set()
        runner.join()
        assert queue.pending_count == 0
        assert not node.has_value

    assert not any(msg[0] == "ERROR" for msg in seen)


def test_async_node_stale_generation_completion_is_ignored_after_queue_drain():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    source = graph.state(1, name="source")
    seen: list[Message[object]] = []

    async def compute(value: int) -> int:
        return value * 10

    node = async_node(graph, [source], queue.wrap_runner(runner), compute, name="queued_compute")
    with node.subscribe(seen.extend):
        runner.join(0)
        source.set(2)
        runner.join(1)
        assert queue.pending_count == 2
        assert queue.drain(max_items=1) == 1
        assert not node.has_value
        assert queue.drain() == 1
        assert node.cache() == 20

    assert [msg[1] for msg in seen if msg[0] == "DATA"] == [20]


def test_reentry_queue_stale_final_completion_unregisters_gate():
    graph = Graph()
    queue = graph.reentry_queue()
    runner = ThreadedRunner()
    source = graph.state(1, name="source")

    async def compute(value: int) -> int:
        return value * 10

    node = async_node(graph, [source], queue.wrap_runner(runner), compute, name="queued_stale")
    with node.subscribe(lambda _msg: None):
        runner.join(0)
        source.set(2)
        runner.join(1)
        assert len(queue._gates) == 2
        assert queue.drain(max_items=1) == 1
        assert len(queue._gates) == 1
        assert queue.drain() == 1
        assert len(queue._gates) == 0


def test_reentry_queue_drain_continues_after_non_final_failure_for_terminal_cleanup():
    graph = Graph()
    queue = graph.reentry_queue()
    calls: list[str] = []

    class FakeGate:
        def _emit_now(
            self,
            _value: object,
            _should_apply: object,
            *,
            final: bool,
        ) -> bool:
            calls.append(f"emit:{final}")
            raise RuntimeError("emit failed")

        def _complete_now(self, _should_apply: object, *, final: bool) -> bool:
            calls.append(f"complete:{final}")
            return True

    queue._gates[0] = FakeGate()  # type: ignore[assignment]
    queue._items.append(_GraphReentryCompletion(gate_id=0, op="emit", value="bad", final=False))
    queue._items.append(_GraphReentryCompletion(gate_id=0, op="complete", final=True))

    with pytest.raises(RuntimeError, match="emit failed"):
        queue.drain()

    assert calls == ["emit:False", "complete:True"]
    assert len(queue._gates) == 0
    assert queue.pending_count == 0


def test_asyncio_runner_closes_coroutine_when_create_task_fails(recwarn):
    loop = asyncio.new_event_loop()
    loop.close()
    runner = asyncio_runner(loop)

    async def body() -> None:
        return None

    with pytest.raises(RuntimeError):
        runner.spawn(body)

    leaked = [
        warning
        for warning in recwarn
        if issubclass(warning.category, RuntimeWarning) and "never awaited" in str(warning.message)
    ]
    assert leaked == []


def test_async_node_stale_generation_completion_is_ignored():
    graph = Graph()
    runner = ManualRunner()
    source = graph.state(1, name="source")
    seen: list[Message[object]] = []

    async def compute(value: int) -> int:
        return value * 10

    node = async_node(graph, [source], runner, compute, name="async_compute")
    with node.subscribe(seen.extend):
        assert len(runner.jobs) == 1
        source.set(2)
        assert len(runner.jobs) == 2
        runner.run(1)
        assert node.cache() == 20
        runner.run(0)
        assert node.cache() == 20

    assert [msg[1] for msg in seen if msg[0] == "DATA"] == [20]


def test_async_node_deactivation_cleans_up_pending_task_without_graph_error():
    graph = Graph()
    runner = ManualRunner()
    source = graph.state(1, name="source")
    seen: list[Message[object]] = []

    async def compute(value: int) -> int:
        return value + 1

    node = async_node(graph, [source], runner, compute, name="async_cleanup")
    stop = node.subscribe(seen.extend)
    assert len(runner.tasks) == 1
    stop()

    assert runner.tasks[0].cancelled is True
    runner.run(0)
    assert not node.has_value
    assert not any(msg[0] == "ERROR" for msg in seen)


def test_async_inputs_must_be_factory_shaped():
    graph = Graph()
    runner = ManualRunner()

    async def work() -> int:
        return 1

    coroutine = work()
    try:
        with pytest.raises(GraphReflyValueError, match="factory callables"):
            from_awaitable(graph, runner, coroutine)  # type: ignore[arg-type]
    finally:
        coroutine.close()


def test_sync_callback_surfaces_reject_coroutine_functions_at_registration():
    graph = Graph()
    graph.reentry_queue()
    source = graph.state(1, name="source")

    async def async_value(_value: int = 1) -> int:
        return _value

    async def async_ctx(_ctx: Ctx) -> None:
        return None

    async def async_batch() -> None:
        return None

    async def async_subscriber(_msg: Message[object]) -> None:
        return None

    async def async_observer(_event: object) -> None:
        return None

    with pytest.raises(GraphReflyRuntimeError, match="async callbacks are deferred"):
        graph.producer(async_value)
    with pytest.raises(GraphReflyRuntimeError, match="async callbacks are deferred"):
        graph.derived([source], async_value)
    with pytest.raises(GraphReflyRuntimeError, match="async callbacks are deferred"):
        graph.effect([source], async_value)
    with pytest.raises(GraphReflyRuntimeError, match="async callbacks are deferred"):
        graph.node([source], async_ctx)
    with pytest.raises(GraphReflyRuntimeError, match="async callbacks are deferred"):
        graph.batch(async_batch)
    with pytest.raises(GraphReflyRuntimeError, match="async callbacks are deferred"):
        source.subscribe(async_subscriber)
    with pytest.raises(GraphReflyRuntimeError, match="async callbacks are deferred"):
        graph.observe([source], async_observer)


def test_sync_data_ingress_rejects_awaitables_without_leaking_warning(recwarn):
    graph = Graph()

    async def work() -> int:
        return 1

    coroutine = work()
    with pytest.raises(CallbackError, match="async callbacks are deferred"):
        graph.state(coroutine)

    source = graph.state(1, name="source")
    coroutine = work()
    with pytest.raises(CallbackError, match="async callbacks are deferred"):
        source.set(coroutine)  # type: ignore[arg-type]

    leaked = [
        warning
        for warning in recwarn
        if issubclass(warning.category, RuntimeWarning) and "never awaited" in str(warning.message)
    ]
    assert leaked == []


def test_ctx_state_emit_and_down_reject_async_material_without_leaking_warning(recwarn):
    graph = Graph()
    source = graph.state(1, name="source")

    async def work() -> int:
        return 1

    def state_body(ctx: Ctx) -> None:
        ctx.state = work()

    def emit_body(ctx: Ctx) -> None:
        ctx.emit(work())

    def down_body(ctx: Ctx) -> None:
        ctx.down([("DATA", work())])

    def sentinel_body(ctx: Ctx) -> None:
        ctx.state = SENTINEL

    bodies = {"state": state_body, "emit": emit_body, "down": down_body}
    bodies["sentinel"] = sentinel_body
    errors: dict[str, str] = {}
    for label, body in bodies.items():
        node = graph.node([source], body, name=f"bad_{label}")
        seen: list[Message[object]] = []
        with node.subscribe(seen.extend):
            pass
        (error,) = [msg for msg in seen if msg[0] == "ERROR"]
        errors[label] = error[1]

    assert all("async callbacks are deferred" in errors[k] for k in ("state", "emit", "down"))
    assert "SENTINEL" in errors["sentinel"]
    leaked = [
        warning
        for warning in recwarn
        if issubclass(warning.category, RuntimeWarning) and "never awaited" in str(warning.message)
    ]
    assert leaked == []


def test_async_job_start_cancels_task_if_lifetime_closed_during_spawn():
    lifetime = _GraphLifetime(get_ident())
    task = ManualTask()

    class ClosingRunner:
        def spawn(self, _job: Callable[[], Awaitable[None]]) -> ManualTask:
            lifetime.close()
            return task

        def cancel(self, task: object | None) -> None:
            if isinstance(task, ManualTask):
                task.cancel()

    async def body() -> None:
        return None

    job = _AsyncJob(ClosingRunner(), lifetime)
    job.start(body)

    assert task.cancelled is True
    assert job.active is False


def test_activated_sugar_keeps_no_private_state_so_checkpoint_succeeds() -> None:
    """No value-level or async sugar keeps a cleanup, a task or a lock in the node's
    private state, which would make every graph that ran it uncheckpointable; tasks
    and cleanups live in the lifetime and its closures (R-checkpoint)."""

    graph = Graph()
    runner = ManualRunner()
    a = graph.state(1, name="a")
    seen: list[int] = []
    d = graph.derived([a], lambda v: v + 1, name="d")
    e = graph.effect([d], seen.append, name="e")
    p = graph.producer(lambda: 7, name="p")

    async def later(v: int) -> int:
        return v * 2

    n = async_node(graph, [a], runner, later, name="n")

    def factory() -> Awaitable[int]:
        async def work() -> int:
            return 42

        return work()

    s = from_awaitable(graph, runner, factory, name="s")
    stops = [graph.retain(node) for node in (e, p, n, s)]
    a.set(2)
    runner.run(len(runner.jobs) - 1)
    assert seen == [2, 3] and d.cache() == 3
    for node_id in ("d", "e", "p", "n", "s"):
        assert graph._kernel.private_state(node_id) is None, node_id
    # They carry no recipe, so capture is refused for the first, as local-only (R-checkpoint@3).
    with pytest.raises(GraphReflyCheckpointError, match="^not restorable: d: local-only"):
        graph.checkpoint()
    for stop in stops:
        stop()
    graph.close()


class _HeldRunner:
    """Starts each job's coroutine and keeps it, so a test can close it unfinished."""

    def __init__(self) -> None:
        self.coroutines: list[Any] = []

    def spawn(self, job: Any) -> object:
        coroutine = job()
        coroutine.send(None)
        self.coroutines.append(coroutine)
        return object()


class _Pending:
    def __await__(self) -> Any:
        while True:
            yield


@pytest.mark.parametrize("kind", ["from_awaitable", "async_node"])
def test_a_job_whose_coroutine_is_closed_unfinished_errs_and_leaves_the_graph_open(
    kind: str,
) -> None:
    """GeneratorExit, as garbage collection raises in an abandoned task, is not fatal."""

    async def pending(*_args: object) -> object:
        return await _Pending()

    runner = _HeldRunner()
    graph = Graph()
    if kind == "from_awaitable":
        node = from_awaitable(graph, runner, pending, name="n")
    else:
        source = graph.state(1, name="s")
        node = async_node(graph, [source], runner, pending, name="n")
    seen: list[Any] = []
    node.subscribe(seen.append)
    runner.coroutines[0].close()
    # The lost job ends its node with ERROR, and the graph stays open.
    assert not graph.closed and node.status.output == "errored"
    assert seen[-1][-1] == ("ERROR", "the async job was closed before it finished")
