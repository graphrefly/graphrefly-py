"""The async family's contract operator as the package's (graphrefly-py:D30), with the jobs the
test owns (operators/README.md, "Named callbacks" and "What a runner gives the operators").

A latestAsync's f is ``job``: it returns a job of the test, an awaitable that only a
``resolve`` or a ``reject`` step settles. ``into`` writes each input a job is started for to
that state, ``aborts`` each input whose job's signal was aborted, and ``throwsOn`` makes f throw
in place of starting a job. The jobs are kept in ``run.extra["jobs"]`` in the order they were
started, each under its node; a restore leaves them there, so the captured graph's jobs can
still be settled, and nothing arrives for them.

The runner the operator is given drives each job's coroutine on the graph's thread, step by
step: a settle step resumes it, so the job's result reaches the graph within the step, as a
wave of its own.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Coroutine, Generator
from types import ModuleType
from typing import Any

from graphrefly import Graph, Recipe, RecipeContext, State
from graphrefly import operators as op
from graphrefly.operators._async import _recipe_with

JOB_REF = "trace.job"
JOB_OPTIONS = ("into", "aborts", "throwsOn")


def _runner_module() -> ModuleType:
    """The trace runner, imported as ``operator_traces`` or run as the main script."""

    for name in ("operator_traces", "__main__"):
        module = sys.modules.get(name)
        if module is not None and hasattr(module, "Refused"):
            return module
    raise RuntimeError("the async adapter is loaded by scripts/operator_traces.py")


class JobFailed(Exception):
    """What a job a reject step settles fails with; its message is the step's error."""


class _Job:
    """A job the test owns: awaiting it waits until a resolve or a reject step settles it."""

    def __init__(self, node: str, given: object) -> None:
        self.node = node
        self.input = given
        self.settled = False
        self._outcome: tuple[str, object] | None = None
        self._waiter: _Task | None = None

    def __await__(self) -> Generator[_Job, None, object]:
        while self._outcome is None:
            yield self
        kind, value = self._outcome
        if kind == "reject":
            raise JobFailed(value)
        return value

    def settle(self, kind: str, value: object) -> None:
        self.settled = True
        self._outcome = (kind, value)
        waiter, self._waiter = self._waiter, None
        if waiter is not None:
            waiter.step()


class _Task:
    """One coroutine the runner drives; it waits only on jobs of the test."""

    def __init__(self, coroutine: Coroutine[Any, Any, Any]) -> None:
        self._coroutine = coroutine
        self._done = False

    def step(self) -> None:
        if self._done:
            return
        try:
            awaited = self._coroutine.send(None)
        except StopIteration:
            self._done = True
            return
        if not isinstance(awaited, _Job):
            self.cancel()
            raise RuntimeError(f"a trace job awaits only jobs of the test, not {awaited!r}")
        awaited._waiter = self

    def cancel(self) -> None:
        if not self._done:
            self._done = True
            self._coroutine.close()


class _StepRunner:
    """An AsyncRunner that runs each job's coroutine until it waits on a job of the test."""

    def spawn(self, job: Callable[[], Coroutine[Any, Any, Any]]) -> _Task:
        task = _Task(job())
        task.step()
        return task

    def cancel(self, task: object) -> None:
        if isinstance(task, _Task):
            task.cancel()


RUNNER = _StepRunner()
# The jobs of the run that built the latest latestAsync: a restore's job callbacks join them.
_CURRENT: dict[str, list[_Job]] = {"jobs": []}


def _set(graph: Graph, name: str, value: object) -> None:
    target = graph.find(name)
    assert isinstance(target, State), name
    target.set(value)


def _job_callback(config: dict[str, Any], graph: Graph) -> Callable[[Any, Any], _Job]:
    jobs = _CURRENT["jobs"]

    def job(value: Any, signal: Any) -> _Job:
        runner = _runner_module()
        if "throwsOn" in config and runner.json_equal(value, config["throwsOn"]):
            raise runner.TraceError(f"throwsOn {config['throwsOn']}")
        if "into" in config:
            _set(graph, config["into"], value)
        if "aborts" in config:
            signal.on_abort(lambda: _set(graph, config["aborts"], value))
        started = _Job(config["node"], value)
        jobs.append(started)
        return started

    return job


def _build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    if args["f"] != "job":
        raise _runner_module().Refused(f"unknown callback {args['f']} for f")
    _CURRENT["jobs"] = kit.run.extra.setdefault("jobs", [])
    config = {"node": name, **{key: args[key] for key in JOB_OPTIONS if key in args}}
    return op.latest_async(
        g,
        deps[0],
        _job_callback(config, g),
        runner=RUNNER,
        name=name,
        recipe=Recipe(JOB_REF, config),
    )


def _settle(run: Any, step: list[Any]) -> None:
    """Settle the oldest unsettled job that the node started for the input."""

    kind, node, given, value = step
    runner = _runner_module()
    for job in run.extra.get("jobs", []):
        if job.node == node and not job.settled and runner.json_equal(job.input, given):
            job.settle(kind, value)
            return
    raise runner.Refused(f"{kind}: no unsettled job of {node} for {given!r}")


def _job_factory(config: dict[str, Any], at: RecipeContext) -> Any:
    return _job_callback(config, at.graph)


BUILD = {"latestAsync": _build}
STEPS = {"resolve": _settle, "reject": _settle}
RESTORE = {"operators.latestAsync": _recipe_with(RUNNER), JOB_REF: _job_factory}
