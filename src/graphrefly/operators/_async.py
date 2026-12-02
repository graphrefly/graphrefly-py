"""latest_async: the async family (O-latestAsync of the root's operator contracts,
https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

``f(value, signal)`` is called in the run, for the last value of a wave, so that a throw of f is
the run's (R-failure). What it returns is the job: an awaitable the runner awaits, or a plain
value, which is the result itself. The result re-enters the graph on its owner thread through
the package's async gates (graphrefly-py:D2), as a later wave of the node (R-wave).

Only the job started last may publish. A newer value, a source INVALIDATE, the source's ERROR
and the lifetime's close each take that right from the job that holds it: its signal is
aborted, its runner task cancelled, and what it resolves or fails with afterwards is ignored. A
job that has published is done and is not aborted afterwards.

The input a job is pending for is private state, ``{"pending": [v] or [], "sourceDone": bool}``,
which a checkpoint saves; a restored operator calls f again for it, with a new signal, while its
source still holds that input (R-checkpoint@3).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from inspect import CORO_CREATED, getcoroutinestate, isawaitable, iscoroutine
from typing import Any, cast

from graphrefly import _kernel as _k
from graphrefly._async import (
    AsyncJobFactory,
    AsyncRunner,
    _AsyncCompletionGate,
    _AsyncJob,
    _lost_job,
    _QueuedCompletionGate,
    _runner_reentry_queue,
    _should_suppress_async_error,
    _start_async,
    _validate_runner,
)
from graphrefly._facade import Ctx, Dep, Graph, Node, Recipe, RecipeContext
from graphrefly._kernel.signal import Signal
from graphrefly.exceptions import GraphReflyValueError
from graphrefly.operators._common import (
    MANUAL,
    callback_of,
    callback_recipe,
    check_callable,
    place,
)

type _Gate = _AsyncCompletionGate | _QueuedCompletionGate


class _Job:
    """One job of a lifetime: its own signal, and what aborts it."""

    __slots__ = ("release", "result", "signal", "stop")

    def __init__(self) -> None:
        self.signal = Signal()
        self.result: object = None  # what f returned
        self.release: Callable[[], None] = _nothing  # forgets the lifetime's close
        self.stop: Callable[[], None] = _nothing  # cancels its runner task


def _nothing() -> None:
    return None


class _Publisher:
    """What the job's gate sends through: the run's ctx, for the job that may still publish.

    The gate calls ``down`` once, on the graph's owner thread, after its own checks; the job
    then gives up its right, the pending input is cleared, and the result goes out, followed by
    a COMPLETE in an array of its own when the source has completed.
    """

    __slots__ = ("_ctx", "_lifetime", "_publish")

    def __init__(self, ctx: Ctx, lifetime: Signal, publish: Callable[[], bool]) -> None:
        self._ctx = ctx
        self._lifetime = lifetime
        self._publish = publish

    @property
    def signal(self) -> Signal:
        return self._lifetime

    def down(self, array: Sequence[_k.Message]) -> None:
        if not self._publish():
            return
        ctx = self._ctx
        if array[0][0] != _k.DATA:
            ctx.down(list(array))  # the job's failure ends the operator
            return
        state = ctx.state
        done = isinstance(state, dict) and state.get("sourceDone") is True
        ctx.state = {"pending": [], "sourceDone": done}
        ctx.down(list(array))
        if done:
            ctx.down([(_k.COMPLETE,)])


def _same(a: object, b: object) -> bool:
    """Whether the source still holds the pending input, asked of the values as JSON."""

    try:
        return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    except (TypeError, ValueError):
        return False


def _close_unstarted(result: object) -> None:
    """Close a coroutine f returned that no task ever started, as one never awaited."""

    if iscoroutine(result) and getcoroutinestate(result) == CORO_CREATED:
        result.close()


def _latest_async(
    graph: Graph, f: Callable[[Any, Signal], Any], runner: AsyncRunner
) -> tuple[Callable[[Ctx], None], Callable[[Ctx], None]]:
    queue = _runner_reentry_queue(graph, runner)
    current: dict[Signal, _Job] = {}  # lifetime signal -> the job that may publish

    def report(error: Exception) -> None:
        graph._on_report(_k.Report("latestAsync job signal", error))

    def revoke(lifetime: Signal) -> None:
        job = current.pop(lifetime, None)
        if job is None:
            return
        job.release()
        job.signal._abort(report)
        job.stop()
        _close_unstarted(job.result)

    def start(ctx: Ctx, value: object, source_done: bool) -> None:
        lifetime = ctx.signal
        revoke(lifetime)
        ctx.state = {"pending": [value], "sourceDone": source_done}
        job = _Job()
        result = job.result = f(value, job.signal)  # a throw here is the run's (R-failure)
        current[lifetime] = job
        job.release = lifetime.on_abort(lambda: revoke(lifetime))

        def publish() -> bool:
            if current.get(lifetime) is not job:
                return False
            del current[lifetime]
            job.release()
            return True

        def body(gate: _Gate, task: _AsyncJob) -> AsyncJobFactory:
            def is_current() -> bool:
                return current.get(lifetime) is job and task.can_apply_completion()

            async def go() -> None:
                try:
                    if not task.active:
                        _close_unstarted(result)
                        return
                    settled = await result if isawaitable(result) else result
                    gate.emit(settled, is_current, final=True)
                except GeneratorExit:
                    # Closed unfinished: dropped on purpose by a newer input or a close,
                    # or lost, which ends the operator as a lost job of async_node does.
                    if not task.cancel_requested:
                        gate.error(_lost_job(GeneratorExit()), is_current)
                    raise
                except BaseException as error:
                    if _should_suppress_async_error(task, error):
                        return
                    if isinstance(error, Exception):
                        gate.error(error, is_current)
                    else:
                        gate.fatal(error, is_current)
                finally:
                    task.finish()

            return go

        publisher = _Publisher(ctx, lifetime, publish)
        stop = _start_async(graph, cast("_k.Ctx", publisher), runner, queue, body)
        if stop is None:
            _close_unstarted(result)
        elif current.get(lifetime) is job:
            job.stop = stop

    def run(ctx: Ctx) -> None:
        source = ctx.deps[0]
        lifetime = ctx.signal
        held = ctx.state
        pending: list[Any] = list(held["pending"]) if isinstance(held, dict) else []
        source_done = isinstance(held, dict) and held.get("sourceDone") is True
        if source.invalidated or _lost_its_value(ctx, source):
            revoke(lifetime)
            pending = []
        if source.invalidated:
            ctx.down([(_k.INVALIDATE,)])
        end = source.terminal
        if end is not None and end[0] == _k.ERROR:
            revoke(lifetime)
            ctx.state = {"pending": [], "sourceDone": source_done}
            ctx.down([end])
            return
        source_done = source_done or end is not None
        ctx.state = {"pending": pending, "sourceDone": source_done}
        values = [value for wave in source.waves for value in wave]
        if values:
            start(ctx, values[-1], source_done)
        elif source_done and not pending:
            ctx.down([(_k.COMPLETE,)])

    def setup(ctx: Ctx) -> None:
        # A restored operator calls f again for its pending input, while its source still
        # holds that input and has not ended with ERROR. A source that changed meanwhile
        # starts the new value's job in the run, and that one alone.
        held = ctx.state
        if not isinstance(held, dict) or not held.get("pending"):
            return
        source = ctx.deps[0]
        end = source.terminal
        pending = held["pending"][0]
        if source.has and (end is None or end[0] != _k.ERROR) and _same(source.value, pending):
            start(ctx, pending, held.get("sourceDone") is True)

    return run, setup


def _lost_its_value(ctx: Ctx, source: Dep) -> bool:
    """A restored operator's first run whose source no longer holds a value: the source was
    invalidated while the graph was saved."""

    return ctx._ctx.seed is not None and not source.has


def latest_async(
    g: Graph,
    src: Node[Any],
    f: Callable[[Any, Signal], Any],
    *,
    runner: AsyncRunner,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Node[Any]:
    """Call ``f(value, signal)`` for the latest DATA of ``src`` and send the job's one result
    as a later wave; a newer input aborts the job before it (O-latestAsync,
    https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

    ``f`` returns an awaitable, which ``runner`` awaits, or a plain value, which is the result
    itself. After the source's COMPLETE the operator waits for its job and then completes; the
    job's failure ends it with an ERROR carrying the exception's message. Given a ``recipe``
    that builds ``f``, it can be restored.
    """

    check_callable("latest_async", f, may_be_async=True)
    _validate_runner(runner)
    run, setup = _latest_async(g, f, runner)
    return g.node(
        [src],
        run,
        place(g, name, "latestAsync"),
        **MANUAL,
        setup=setup,
        recipe=callback_recipe("operators.latestAsync", "f", recipe),
    )


def async_recipes(runner: AsyncRunner) -> dict[str, Callable[[Any, RecipeContext], Any]]:
    """The registry entry that restores ``latest_async`` with its jobs on ``runner``, which
    a recipe, being JSON, cannot hold (graphrefly-py:D31): ``restore_graph(cp,
    registry={**op.OPERATOR_RECIPES, **op.async_recipes(runner)})``. Every ``latest_async``
    of that restore runs its jobs on that one runner."""

    if not callable(getattr(runner, "spawn", None)):
        msg = "async_recipes: the runner is a graphrefly.AsyncRunner"
        raise GraphReflyValueError(msg)

    def make(config: Any, at: RecipeContext) -> Any:
        saved = config.get("f") if isinstance(config, dict) else None
        return _latest_async(at.graph, callback_of(at, saved), runner)

    return {"operators.latestAsync": make}


def _needs_a_runner(_config: Any, _at: RecipeContext) -> Any:
    msg = (
        "a restored latest_async needs the runner its jobs run on: put"
        " op.async_recipes(runner) in the registry"
    )
    raise GraphReflyValueError(msg)


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.latestAsync": _needs_a_runner,
}

__all__ = ["async_recipes", "latest_async"]
