"""The pause, history, demand and restart modules (graphrefly-py:D28) and the clocks
(graphrefly-py:D26), qualified against C-30, C-31, C-32, C-43, C-45, C-46 and C-60 (2) to (4)
of graphrefly spec/conformance.jsonl at the root commit the CI workflow reads."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import pytest

import graphrefly
from graphrefly import (
    COMPLETE,
    DATA,
    ERROR,
    INVALIDATE,
    MODULE_RECIPES,
    PENDING,
    RESOLVED,
    START,
    Ctx,
    Graph,
    ManualClock,
    Node,
    Recipe,
    RetryPolicy,
    history,
    pausable,
    pausable_of,
    pullable,
    pullable_of,
    restartable,
    restartable_of,
    restore_graph,
)
from graphrefly import operators as op

Arrays = list[tuple[Any, ...]]


def sink(node: Node[Any]) -> Arrays:
    seen: Arrays = []
    node.subscribe(seen.append)
    return seen


def after(seen: Arrays, step: Any) -> Arrays:
    start = len(seen)
    step()
    return seen[start:]


def forward(ctx: Ctx) -> None:
    for wave in ctx.deps[0].waves:
        if wave:
            ctx.down([(DATA, value) for value in wave])


def round_trip(graph: Graph) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(json.dumps(graph.checkpoint()))
    return loaded


# ---- C-30: a pausable holds arrays until the last lock is released ----------------------------


def test_c30_held_arrays_go_out_in_one_wave_each_as_it_arrived() -> None:
    g = Graph()
    a = g.state(1, name="a")
    runs: list[int] = []

    def times10(ctx: Ctx) -> None:
        runs.append(1)
        if ctx.deps[0].has:
            ctx.emit(ctx.deps[0].value * 10)  # type: ignore[operator]

    x = g.node([a], times10, name="x", invalidate="manual")
    p = pausable(g, x, name="p")
    seen = sink(p.node)
    lock = p.pause()
    assert after(seen, lambda: (a.set(2), a.set(3))) == [((PENDING,), (RESOLVED,))] * 2
    runs.clear()
    assert after(seen, lambda: p.resume(lock)) == [
        ((PENDING,), (DATA, 20)),
        ((PENDING,), (DATA, 30)),
    ]
    assert runs == []  # x is not rerun


def test_c30_locks_are_sets_with_a_function_and_the_lock_state_is_the_only_copy() -> None:
    g = Graph()
    a = g.state(1, name="a")
    p = pausable(g, a, name="p")
    taken: list[str] = []
    first = p.pause()
    seen: Arrays = []

    def on_array(array: tuple[Any, ...]) -> None:
        seen.append(array)
        if array[-1][0] == DATA and not taken:
            taken.extend([p.pause("l1"), p.pause("l2")])

    p.node.subscribe(on_array)
    a.set(2)
    p.resume(first)  # the resume wave sends DATA 2; the sink re-pauses twice
    assert p.locks.cache() == ["l1", "l2"]
    a.set(4)
    p.resume("l1")
    assert seen[-1][-1] != (DATA, 4)  # still held under l2
    count = len(seen)
    p.resume("nobody")  # writes nothing, starts no wave
    assert len(seen) == count and p.locks.cache() == ["l2"]
    p.locks.set(["l2", "restored"])  # a lock no handle took, as a restore brings back
    p.resume("l2")
    p.resume("restored")
    assert seen[-1] == ((PENDING,), (DATA, 4))


def test_c30_an_invalidate_passes_at_once_and_discards_what_was_held() -> None:
    g = Graph()
    a = g.state(1, name="a")
    seen_by_x: list[bool] = []

    def x_run(ctx: Ctx) -> None:
        seen_by_x.append(ctx.deps[0].invalidated)
        if ctx.deps[0].invalidated:
            ctx.down([(INVALIDATE,)])
        elif ctx.deps[0].has:
            ctx.emit(ctx.deps[0].value)

    x = g.node([a], x_run, name="x", invalidate="manual")
    p = pausable(g, x, name="p")
    seen = sink(p.node)
    lock = p.pause()
    a.set(2)
    assert after(seen, a.invalidate) == [((PENDING,), (INVALIDATE,))]
    a.set(3)
    seen_by_x.clear()
    assert after(seen, lambda: p.resume(lock)) == [((PENDING,), (DATA, 3))]
    assert seen_by_x == []


def test_c30_a_self_stopping_source_reads_its_lock_state() -> None:
    g = Graph()
    control = graphrefly.pause_control(g, "src")
    work: list[str] = []

    def src_run(ctx: Ctx) -> None:
        locks = ctx.deps[0]
        if locks.has and locks.value:
            return
        work.append("started")
        ctx.emit("work")

    src = g.node([control.locks], src_run, name="srcNode")
    lock = control.pause()
    seen = sink(src)
    assert seen == [((START,),)] and work == []
    control.resume(lock)
    assert work == ["started"] and seen[-1] == ((PENDING,), (DATA, "work"))


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("end", ["complete", "error"])
def test_c30_a_terminal_written_with_a_value_in_one_batch(paused: bool, end: str) -> None:
    g = Graph()
    a = g.state(1, name="a")
    p = pausable(g, a, name="p")
    seen = sink(p.node)
    if paused:
        p.pause()

    def body() -> None:
        a.set(2)
        a.complete() if end == "complete" else a.error("e")

    terminal = (COMPLETE,) if end == "complete" else (ERROR, "e")
    expected = [((PENDING,), terminal)] if paused else [((PENDING,), (DATA, 2), terminal)]
    assert after(seen, lambda: g.batch(body)) == expected


# ---- C-31: pause locks outlive the pausable ---------------------------------------------------


def test_c31_locks_outlive_the_pausables_subscribers() -> None:
    g = Graph()
    s = g.state(1, name="s")
    p = pausable(g, s, name="p")
    o: Arrays = []
    stop = p.node.subscribe(o.append)
    lock = p.pause()
    s.set(30)
    stop()
    again = sink(p.node)
    assert again == [((START,),)]
    assert after(again, lambda: p.resume(lock)) == [((PENDING,), (DATA, 30))]


def test_c31_a_terminal_discards_what_was_held() -> None:
    g = Graph()
    s = g.state(1, name="s")
    q = pausable(g, s, name="q")
    seen = sink(q.node)
    lock = q.pause()

    def both() -> None:
        s.set(30)
        s.complete()

    assert after(seen, lambda: g.batch(both)) == [((PENDING,), (COMPLETE,))]
    assert after(seen, lambda: q.resume(lock)) == []
    assert q.node.cache() == 1


# ---- C-60 (4): a pausable's locks after the wave decide for a terminal ------------------------


@pytest.mark.parametrize("release_first", [True, False])
@pytest.mark.parametrize("end", ["complete", "error"])
def test_c60_4_released_in_the_terminals_wave(release_first: bool, end: str) -> None:
    g = Graph()
    a = g.state(0, name="a")
    p = pausable(g, a, name="p")
    seen = sink(p.node)
    lock = p.pause()
    a.set(1)
    a.set(2)
    terminal = (COMPLETE,) if end == "complete" else (ERROR, "e")

    def body() -> None:
        steps = [
            lambda: p.resume(lock),
            lambda: a.complete() if end == "complete" else a.error("e"),
        ]
        for step in steps if release_first else reversed(steps):
            step()

    assert after(seen, lambda: g.batch(body)) == [
        ((PENDING,), (DATA, 1)),
        ((PENDING,), (DATA, 2), terminal),
    ]


def test_c60_4_a_lock_taken_in_the_terminals_wave_sends_the_terminal_alone() -> None:
    g = Graph()
    a = g.state(0, name="a")
    p = pausable(g, a, name="p")
    seen = sink(p.node)

    def body() -> None:
        a.set(5)
        a.complete()
        p.pause()

    assert after(seen, lambda: g.batch(body)) == [((PENDING,), (COMPLETE,))]


# ---- C-32: a holder serves each pull once with the latest params ------------------------------


def _serving(log: list[Any]) -> Any:
    def serve(ctx: Ctx, params: object) -> None:
        values = [v for wave in ctx.deps[0].waves for v in wave]
        log.append((params, values))
        if values:
            ctx.emit(values)

    return serve


def test_c32_a_holder_is_quiet_between_pulls_and_serves_once() -> None:
    g = Graph()
    a = g.state(0, name="a")
    log: list[Any] = []
    h = pullable(g, a, _serving(log), name="h")
    seen = sink(h.node)
    log.clear()
    assert after(seen, lambda: (a.set(1), a.set(2))) == []
    # Every array held since activation, the input's snapshot included.
    assert after(seen, lambda: h.pull("p1")) == [((PENDING,), (DATA, [0, 1, 2]))]
    assert log == [("p1", [0, 1, 2])]
    assert after(seen, lambda: h.pull()) == [] and log[-1] == (None, [])

    def twice() -> None:
        h.pull("p2")
        h.pull("p3")

    a.set(3)
    g.batch(twice)
    assert log[-1] == ("p3", [3]) and len(log) == 3

    def throws() -> None:
        h.pull("lost")
        raise RuntimeError("body")

    with pytest.raises(RuntimeError):
        g.batch(throws)
    assert len(log) == 3
    a.set(4)
    assert after(seen, a.invalidate) == [((PENDING,), (INVALIDATE,))]
    late = sink(h.node)
    assert late == [((START,),)]  # the INVALIDATE removed the served value


def test_c32_a_pull_at_an_inactive_holder_is_not_kept() -> None:
    g = Graph()
    a = g.state(1, name="a")
    log: list[Any] = []
    h = pullable(g, a, _serving(log), name="h")
    h.pull("early")
    seen = sink(h.node)
    assert log == [] and seen == [((START,),)]
    h.demand.set({"seq": 5, "params": None})  # as a restore brings it back, while active
    stop_and_restart: list[Any] = []
    g2 = Graph()
    b = g2.state(1, name="b")
    h2 = pullable(g2, b, _serving(stop_and_restart), name="h")
    h2.demand.set({"seq": 5, "params": "old"})
    sink(h2.node)
    assert stop_and_restart == []
    h2.pull("new")
    assert h2.demand.cache() == {"seq": 6, "params": "new"}
    assert stop_and_restart == [("new", [1])]


def test_c32_an_invalidate_of_the_demand_state_is_no_pull() -> None:
    g = Graph()
    a = g.state(0, name="a")
    log: list[Any] = []
    h = pullable(g, a, _serving(log), name="h")
    sink(h.node)
    h.pull("first")
    a.set(1)
    h.demand.invalidate()
    assert log == [("first", [0])]
    h.pull("after")
    assert log[-1] == ("after", [1])
    h.pull("next")
    assert log[-1] == ("next", [])
    a.set(2)

    def both() -> None:
        h.demand.invalidate()
        h.pull("batched")

    g.batch(both)
    assert log[-1] == ("batched", [2])


def test_c32_a_resume_without_a_pull_does_not_flush_a_holder() -> None:
    g = Graph()
    a = g.state(0, name="a")
    p = pausable(g, a, name="p")
    log: list[Any] = []
    h = pullable(g, p.node, _serving(log), name="h")
    seen = sink(h.node)
    lock = p.pause()
    a.set(1)
    log.clear()
    assert after(seen, lambda: p.resume(lock)) == [] and log == []


# ---- C-43: a restart owner --------------------------------------------------------------------


class Inner:
    """An inner that forwards u and keeps its ctx, so a test can end it."""

    def __init__(self) -> None:
        self.ctxs: list[Ctx] = []

    def __call__(self, ctx: Ctx) -> None:
        self.ctxs.append(ctx)
        forward(ctx)

    def end(self, message: tuple[Any, ...]) -> None:
        self.ctxs[-1].down([message])


def _restart_graph(
    clock: ManualClock | None = None, rounds: int = 2, attempts: int = 2
) -> tuple[Graph, Any, Any, Inner, dict[str, int]]:
    g = Graph(clock=clock or ManualClock())
    a = g.state(1, name="a")
    opened = {"open": 0, "close": 0}

    def u_setup(ctx: Ctx) -> Any:
        opened["open"] += 1
        return lambda: opened.__setitem__("close", opened["close"] + 1)

    u = g.node([a], forward_or_value, name="u", setup=u_setup)
    inner = Inner()
    r = restartable(
        g,
        [u],
        inner,
        name="r",
        rounds=rounds,
        retry=RetryPolicy(max_attempts=attempts, initial_ms=10),
    )
    return g, a, r, inner, opened


def forward_or_value(ctx: Ctx) -> None:
    if ctx.deps[0].has:
        ctx.emit(ctx.deps[0].value)


def test_c43_rounds_end_once_and_upstream_stays_open() -> None:
    g, a, r, inner, opened = _restart_graph()
    s = sink(r.node)
    inner.end((COMPLETE,))
    assert (COMPLETE,) not in [m for array in s for m in array]
    inner.end((COMPLETE,))
    assert s[-1][-1] == (COMPLETE,)
    assert opened == {"open": 1, "close": 1}


def test_c43_an_error_is_retried_after_the_delay_and_counted_per_round() -> None:
    clock = ManualClock()
    g, a, r, inner, _ = _restart_graph(clock)
    s = sink(r.node)
    t = sink(r.inner)
    before = [d["id"] for d in g.describe()]
    inner.end((ERROR, "e1"))
    assert len(inner.ctxs) == 1
    clock.advance(10)
    assert len(inner.ctxs) == 2 and [d["id"] for d in g.describe()] == before
    assert t[-1][0] == (START,)
    inner.end((COMPLETE,))  # the second round starts; the count starts again
    inner.end((ERROR, "e2"))
    clock.advance(10)
    inner.end((ERROR, "e3"))
    assert s[-1][-1] == (ERROR, "e3")


def test_c43_requests_are_served_once() -> None:
    g, a, r, inner, _ = _restart_graph()
    assert not r.restart_state.has_value
    stop = r.node.subscribe(lambda array: None)
    r.restart()
    assert r.restart_state.cache() == 1 and len(inner.ctxs) == 2
    stop()
    r.restart()  # while inactive
    runs = len(inner.ctxs)
    r.node.subscribe(lambda array: None)
    assert len(inner.ctxs) == runs + 1  # the fresh inner of the activation only
    r.restart()
    assert len(inner.ctxs) == runs + 2


def test_c43_a_waiting_retry_is_dropped_by_a_request_and_by_a_close() -> None:
    clock = ManualClock()
    # Three attempts: a request counts toward neither rounds nor failures (R-restart@3).
    g, a, r, inner, _ = _restart_graph(clock, attempts=3)
    stop = r.node.subscribe(lambda array: None)
    inner.end((ERROR, "e"))
    r.restart()
    runs = len(inner.ctxs)
    clock.advance(10)
    assert len(inner.ctxs) == runs  # the retry was dropped
    inner.end((ERROR, "e"))
    stop()
    assert clock.pending == 0  # its timer was cleared
    runs = len(inner.ctxs)
    r.node.subscribe(lambda array: None)
    assert len(inner.ctxs) == runs + 1  # the new activation starts a fresh inner


def test_c43_no_attempt_on_an_input_that_ended() -> None:
    clock = ManualClock()
    g, a, r, inner, _ = _restart_graph(clock)
    s = sink(r.node)
    inner.end((ERROR, "e"))
    a.complete()
    runs = len(inner.ctxs)
    clock.advance(10)
    assert len(inner.ctxs) == runs and s[-1][-1] == (ERROR, "e")

    g2, a2, r2, inner2, _ = _restart_graph()
    s2 = sink(r2.node)
    a2.complete()
    assert s2[-1][-1] == (COMPLETE,)


def test_c43_a_restored_request_counts_as_served() -> None:
    g, a, r, inner, _ = _restart_graph()
    r.restart_state.set(1)
    r.node.subscribe(lambda array: None)
    runs = len(inner.ctxs)
    assert runs == 1
    r.restart()
    assert r.restart_state.cache() == 2 and len(inner.ctxs) == 2


def test_a_retry_that_waits_needs_a_clock() -> None:
    g = Graph()
    a = g.state(1, name="a")
    with pytest.raises(graphrefly.GraphReflyValueError, match="clock"):
        restartable(g, [a], forward, retry=RetryPolicy(max_attempts=2, initial_ms=5))
    restartable(g, [a], forward)  # the default policy waits for nothing


def test_a_retry_another_attempt_replaced_leaves_no_timer_on_the_clock() -> None:
    """A delayed retry that another attempt replaced can no longer start (R-restart@3), so
    its timer is cancelled then, not kept until the lifetime closes."""

    clock = ManualClock()
    g = Graph(clock=clock)
    u = g.state(1, name="u")
    attempts: list[int] = []

    def failing(ctx: Ctx) -> None:
        attempts.append(len(attempts) + 1)
        ctx.down([(ERROR, f"e{len(attempts)}")])

    r = restartable(g, [u], failing, name="r", retry=RetryPolicy(max_attempts=1000, initial_ms=10))
    s = sink(r.node)
    assert attempts == [1] and clock.pending == 1  # the first failure's retry waits
    pending = []
    for _ in range(14):
        r.restart()  # a new attempt at once; it fails, and its own retry waits
        pending.append(clock.pending)
    assert pending == [1] * 14
    assert len(attempts) == 15

    def abort_listeners() -> int:  # of the owner's lifetime, read from the kernel
        signal = g._kernel._nodes["r"].lifetime.signal  # type: ignore[union-attr]
        return len(signal._listeners or [])  # type: ignore[union-attr]

    assert abort_listeners() == 1  # the waiting retry's, not one per timer
    clock.advance(10)
    assert len(attempts) == 16  # exactly one attempt starts: the last retry's
    assert clock.pending == 1  # and its failure's retry is the one that waits
    assert abort_listeners() == 1  # the timer that fired left none
    # The owner's output is what it was with the timers kept: nothing but its settling,
    # twice per request (the request, then the attempt's failure) and once for the retry.
    assert s == [((START,),)] + [((PENDING,), (RESOLVED,))] * 29


class RecordingClock:
    """A manual clock that records which timers fired and which were cancelled."""

    def __init__(self) -> None:
        self.clock = ManualClock()
        self.fired: list[int] = []
        self.cancelled: list[int] = []
        self._timers = 0

    def schedule(self, delay_ms: float, callback: Any) -> Any:
        timer = self._timers
        self._timers += 1

        def fire() -> None:
            self.fired.append(timer)
            callback()

        cancel = self.clock.schedule(delay_ms, fire)

        def counted() -> None:
            self.cancelled.append(timer)
            cancel()

        return counted


def test_a_retry_timer_is_let_go_when_it_fires_and_cancelled_once_when_replaced() -> None:
    recording = RecordingClock()
    g = Graph(clock=recording)
    a = g.state(1, name="a")
    inner = Inner()
    r = restartable(g, [a], inner, name="r", retry=RetryPolicy(max_attempts=9, initial_ms=10))
    stop = r.node.subscribe(lambda array: None)
    inner.end((ERROR, "e1"))  # timer 0 waits
    recording.clock.advance(10)
    assert recording.fired == [0] and len(inner.ctxs) == 2
    inner.end((ERROR, "e2"))  # timer 1 waits
    r.restart()  # a new attempt at once: timer 1 can no longer start one
    assert recording.cancelled == [1] and len(inner.ctxs) == 3
    inner.end((ERROR, "e3"))  # timer 2 waits
    stop()  # the lifetime closes on the one retry that waits
    assert recording.cancelled == [1, 2]  # not the timer that fired, and none twice
    assert recording.fired == [0] and recording.clock.pending == 0


# ---- C-60 (2) and (3): no attempt possible; an INVALIDATE of the restart state ---


def test_c60_2_ended_in_the_wave_of_the_failure_it_ends_at_once() -> None:
    clock = ManualClock()
    g = Graph(clock=clock)
    u = g.state(1, name="u")

    def inner(ctx: Ctx) -> None:
        if ctx.deps[0].terminal is not None:
            ctx.down([(ERROR, "inner")])

    r = restartable(g, [u], inner, name="r", retry=RetryPolicy(max_attempts=3, initial_ms=10))
    s = sink(r.node)
    u.complete()  # the inner fails in the wave in which u ends
    assert s[-1][-1] == (ERROR, "inner") and clock.pending == 0


@pytest.mark.parametrize("ending", ["complete", "error"])
def test_c60_2_ended_while_the_retry_waits_it_ends_when_the_delay_passes(ending: str) -> None:
    clock = ManualClock()
    g = Graph(clock=clock)
    u = g.state(1, name="u")
    inner = Inner()
    r = restartable(g, [u], inner, name="r", retry=RetryPolicy(max_attempts=3, initial_ms=10))
    s = sink(r.node)
    inner.end((ERROR, "inner"))
    u.complete() if ending == "complete" else u.error("u")
    assert s[-1][-1] not in ((ERROR, "inner"), (ERROR, "u"))
    runs = len(inner.ctxs)
    clock.advance(10)
    assert s[-1][-1] == (ERROR, "inner") and len(inner.ctxs) == runs


def _unless_bad(ctx: Ctx) -> None:
    """Sends on its first dependency's values, fails on "bad" and leaves a terminal alone."""

    for wave in ctx.deps[0].waves:
        for value in wave:
            ctx.down([(ERROR, "bad") if value == "bad" else (DATA, value)])


def _sent(arrays: Arrays) -> list[Any]:
    return [m for array in arrays for m in array if m[0] in (DATA, ERROR, COMPLETE)]


def _starts(arrays: Arrays) -> int:
    return sum(1 for array in arrays if (START,) in array)


def test_c60_2_no_attempt_under_a_manual_error_policy_once_a_dependency_ended_with_error() -> None:
    """The fifth graph (R-restart@3): the inner's manual ERROR policy changes nothing. A
    fresh inner would have run on u's ERROR as input, and the owner makes no attempt."""

    clock = ManualClock()
    g = Graph(clock=clock)
    v: Any = g.state(1, name="v")
    u = g.state(0, name="u")
    owner = op.retry(
        g,
        [v, u],
        lambda g_, deps, name: g_.node(deps, _unless_bad, name, error="manual"),
        max_attempts=3,
        initial_ms=100,
        name="t",
    )
    handle = restartable_of(g, "t")
    s, inner = sink(owner), sink(handle.inner)
    u.error("gone")
    assert handle.inner.status.output == "open"  # given u's ERROR as input, it goes on
    handle.restart()  # the inner is open: the request is served without an attempt
    v.set(2)
    assert _sent(s) == [(DATA, 1), (DATA, 2)] and owner.status.output == "open"
    assert _starts(inner) == 1
    v.set("bad")
    assert _sent(s)[2:] == [(ERROR, "bad")]  # at once: no timer and no new inner
    assert clock.pending == 0 and _starts(inner) == 1
    v.set("good")  # what an attempt would have given: a fresh inner goes on
    fresh = g.node([v, u], _unless_bad, name="fresh", error="manual")
    assert _sent(sink(fresh)) == [(DATA, "good")] and fresh.status.output == "open"


def test_c60_2_no_attempt_under_a_manual_complete_policy_once_every_dependency_ended() -> None:
    """The sixth graph (R-restart@3): the inner fails, u is written and completes while the
    retry waits, and the owner ends with the inner's ERROR when the delay has passed,
    though a fresh inner would have sent u's value and stayed open."""

    clock = ManualClock()
    g = Graph(clock=clock)
    u: Any = g.state(1, name="u")
    owner = op.retry(
        g,
        [u],
        lambda g_, deps, name: g_.node(deps, _unless_bad, name, complete="manual"),
        max_attempts=3,
        initial_ms=100,
        name="t",
    )
    s, inner = sink(owner), sink(restartable_of(g, "t").inner)
    u.set("bad")
    u.set("good")
    u.complete()
    assert _sent(s) == [(DATA, 1)] and owner.status.output == "open"  # nothing is decided
    assert clock.pending == 1
    clock.advance(100)
    assert _sent(s)[1:] == [(ERROR, "bad")] and _starts(inner) == 1  # and no new inner
    fresh = g.node([u], _unless_bad, name="fresh", complete="manual")
    assert _sent(sink(fresh)) == [(DATA, "good")] and fresh.status.output == "open"


def test_c60_3_an_invalidate_of_the_restart_state_is_no_request() -> None:
    g, a, r, inner, _ = _restart_graph()
    s = sink(r.node)
    r.restart()
    runs = len(inner.ctxs)
    assert after(s, r.restart_state.invalidate) == [((PENDING,), (RESOLVED,))]
    assert len(inner.ctxs) == runs
    r.restart()
    r.restart()
    assert len(inner.ctxs) == runs + 2

    def both() -> None:
        r.restart_state.invalidate()
        r.restart()

    runs = len(inner.ctxs)
    g.batch(both)
    assert len(inner.ctxs) == runs + 1


# ---- C-45 and C-46: the modules survive a checkpoint round trip -------------------------------


def _identity_registry() -> dict[str, Any]:
    def serve_values(config: object, at: Any) -> Any:
        def serve(ctx: Ctx, params: object) -> None:
            values = [v for wave in ctx.deps[0].waves for v in wave]
            ctx.emit([params, values])

        return serve

    return {**MODULE_RECIPES, "forward": lambda config, at: forward, "serve": serve_values}


def test_c45_history_survives_a_round_trip() -> None:
    g = Graph()
    a = g.state(1, name="a")
    h = history(g, a, 3, name="h")
    seen = sink(h)
    a.set(2)
    a.set(3)
    cp = round_trip(g)
    r = restore_graph(cp, registry=_identity_registry())
    rh = r.find("h")
    assert rh is not None
    rseen = sink(rh)
    assert rseen == [((START,), (DATA, [[[1]], [[2]], [[3]]]))]
    r.find("a").set(4)  # type: ignore[union-attr]
    a.set(4)
    assert rseen[-1] == seen[-1] == ((PENDING,), (DATA, [[[2]], [[3]], [[4]]]))

    def value_then_invalidate() -> None:
        a.set(5)
        a.invalidate()

    assert after(seen, lambda: g.batch(value_then_invalidate)) == [((PENDING,), (INVALIDATE,))]
    a.set(6)
    assert seen[-1] == ((PENDING,), (DATA, [[[3]], [[4]], [[6]]]))

    def value_then_error() -> None:
        a.set(7)
        a.error("e")

    assert after(seen, lambda: g.batch(value_then_error)) == [((PENDING,), (ERROR, "e"))]


def test_c45_a_restored_history_sees_only_what_its_input_holds() -> None:
    g = Graph()
    a = g.state(1, name="a")
    h = history(g, a, 3, name="h")
    sink(h)
    a.set(2)
    cp = round_trip(g)

    same = restore_graph(cp, registry=_identity_registry())
    same.find("a").invalidate()  # type: ignore[union-attr]
    same.find("a").set(2)  # type: ignore[union-attr]
    assert sink(same.find("h"))[0] == ((START,), (DATA, [[[1]], [[2]]]))  # type: ignore[arg-type]

    alone = restore_graph(cp, registry=_identity_registry())
    alone.find("a").invalidate()  # type: ignore[union-attr]
    assert sink(alone.find("h"))[0] == ((START,), (DATA, [[[1]], [[2]]]))  # type: ignore[arg-type]

    ended = restore_graph(cp, registry=_identity_registry())
    ended.find("a").complete()  # type: ignore[union-attr]
    assert sink(ended.find("h"))[0] == (  # type: ignore[arg-type]
        (START,),
        (DATA, [[[1]], [[2]]]),
        (COMPLETE,),
    )


def test_c46_pause_demand_and_restart_survive_a_round_trip() -> None:
    clock = ManualClock()
    g = Graph(clock=clock)
    a = g.state(0, name="a")
    p = pausable(g, a, name="p")
    ps = sink(p.node)
    lock = p.pause()
    a.set(1)
    a.set(2)
    h = pullable(g, a, lambda ctx, params: None, name="h", recipe=Recipe("serve"))
    hs = sink(h.node)
    h.pull("first")
    a.set(3)
    r = restartable(g, [a], Inner(), name="r", recipe=Recipe("forward"))
    rs = sink(r.node)
    r.restart()
    w_inner = Inner()
    w = restartable(
        g,
        [a],
        w_inner,
        name="w",
        recipe=Recipe("forward"),
        retry=RetryPolicy(max_attempts=3, initial_ms=10),
    )
    ws = sink(w.node)
    w_inner.end((ERROR, "e"))
    cp = round_trip(g)
    assert not any(node.get("local") for node in cp["nodes"])

    restored_clock = ManualClock()
    rg = restore_graph(cp, registry=_identity_registry(), clock=restored_clock)
    rp = pausable_of(rg, "p")
    rh = pullable_of(rg, "h")
    rr = restartable_of(rg, "r")
    rw = restartable_of(rg, "w")
    rh.pull("inactive")
    rr.restart()
    rps, rhs, rrs, rws = sink(rp.node), sink(rh.node), sink(rr.node), sink(rw.node)
    assert rp.locks.cache() == p.locks.cache()
    assert rhs == [((START,),)] and rrs[0][0] == (START,)

    assert after(rps, lambda: rp.resume(lock)) == after(ps, lambda: p.resume(lock))
    assert after(rhs, lambda: rh.pull("next")) == [((PENDING,), (DATA, ["next", [3]]))]
    h.pull("next")
    assert rh.demand.cache()["seq"] == h.demand.cache()["seq"] + 1
    clock.advance(10)
    assert after(rws, lambda: restored_clock.advance(9)) == []
    restored_clock.advance(1)
    assert rws[-1] == ws[-1]
    assert rr.restart_state.cache() == r.restart_state.cache() + 1
    del hs, rs


# ---- the clocks (graphrefly-py:D26) -----------------------------------------------------------


def test_the_manual_clock_fires_each_timer_as_it_is_reached() -> None:
    clock = ManualClock()
    fired: list[float] = []

    def tick() -> None:
        fired.append(clock.now)
        if clock.now < 30:
            clock.schedule(10, tick)

    clock.schedule(10, tick)
    cancel = clock.schedule(15, lambda: fired.append(-1))
    cancel()
    clock.advance(25)
    assert fired == [10, 20] and clock.now == 25
    clock.advance(100)
    assert fired == [10, 20, 30]


def test_the_asyncio_clock_runs_its_callbacks_on_the_graphs_thread() -> None:
    threads: list[int] = []

    async def main() -> None:
        clock = graphrefly.asyncio_clock()
        g = Graph(clock=clock)
        a = g.state(1, name="a")
        inner = Inner()
        r = restartable(g, [a], inner, retry=RetryPolicy(max_attempts=2, initial_ms=1))
        r.node.subscribe(lambda array: threads.append(threading.get_ident()))
        inner.end((ERROR, "e"))
        await asyncio.sleep(0.05)
        assert len(inner.ctxs) == 2

    asyncio.run(main())
    assert set(threads) == {threading.get_ident()}

    with pytest.raises(graphrefly.GraphReflyRuntimeError):
        graphrefly.asyncio_clock()


# ---- C-43's restored owners and C-32's later subscriber (graphrefly-py:D29 condition 5) ------


def _restored_owner(
    fail_on: object = None,
) -> tuple[dict[str, Any], list[int], Any]:
    """A restart owner over a, retry of three attempts after 10 ms, built with recipes; its
    inner forwards a and throws on ``fail_on``. Returns a registry factory counter."""

    runs: list[int] = []

    def inner_factory(config: object, at: Any) -> Any:
        def inner(ctx: Ctx) -> None:
            runs.append(1)
            for wave in ctx.deps[0].waves:
                for value in wave:
                    if value == fail_on:
                        raise ValueError("bad input")
                    ctx.emit(value)

        return inner

    registry = {**MODULE_RECIPES, "inner": inner_factory}
    return registry, runs, inner_factory


def test_c43_an_owner_restored_while_a_retry_waited_waits_its_delay_in_full() -> None:
    registry, runs, inner_factory = _restored_owner()
    clock = ManualClock()
    g = Graph(clock=clock)
    a = g.state(1, name="a")
    inner_ctxs: list[Ctx] = []

    def inner(ctx: Ctx) -> None:
        inner_ctxs.append(ctx)
        forward(ctx)

    r = restartable(
        g,
        [a],
        inner,
        name="r",
        recipe=Recipe("inner"),
        retry=RetryPolicy(max_attempts=3, initial_ms=10),
    )
    sink(r.node)
    inner_ctxs[-1].down([(ERROR, "e")])  # one failure; the retry waits
    cp = round_trip(g)
    saved = next(n for n in cp["nodes"] if n["id"] == "r")["saved"]["state"]
    assert saved["waiting"] is True and saved["failures"] == 1

    for complete_first in (False, True):
        restored_clock = ManualClock()
        rg = restore_graph(cp, registry=registry, clock=restored_clock)
        if complete_first:
            rg.find("a").complete()  # type: ignore[union-attr]
        runs.clear()
        rs = sink(rg.find("r"))
        assert runs == []  # no inner started at activation
        restored_clock.advance(9)
        assert runs == []
        restored_clock.advance(1)
        if complete_first:
            assert runs == [] and rs[-1][-1] == (ERROR, "e")
        else:
            assert runs == [1]  # one fresh inner, no further failure counted
            assert restartable_of(rg, "r").node.status.output == "open"


def test_c43_an_owner_restored_with_a_live_inner_counts_a_failure_at_activation_once() -> None:
    registry, runs, inner_factory = _restored_owner(fail_on="bad")
    clock = ManualClock()
    g = Graph(clock=clock)
    a = g.state(1, name="a")
    r = restartable(
        g,
        [a],
        inner_factory(None, None),
        name="r",
        recipe=Recipe("inner"),
        retry=RetryPolicy(max_attempts=3, initial_ms=10),
    )
    sink(r.node)
    cp = round_trip(g)
    assert next(n for n in cp["nodes"] if n["id"] == "r")["saved"]["state"]["waiting"] is False
    restored_clock = ManualClock()
    rg = restore_graph(cp, registry=registry, clock=restored_clock)
    rg.find("a").set("bad")  # type: ignore[union-attr]
    runs.clear()
    rs = sink(rg.find("r"))
    assert runs == [1]  # the inner ran once on the changed input and failed
    assert rs[-1][-1] != (ERROR, "bad input") and restored_clock.pending == 1
    state = rg._kernel.private_state("r")
    assert state["failures"] == 1 and state["waiting"] is True
    restored_clock.advance(10)
    assert runs == [1, 1]  # one fresh inner after the full delay


def test_c32_a_later_subscriber_receives_the_last_served_value() -> None:
    g = Graph()
    a = g.state(0, name="a")
    log: list[Any] = []
    h = pullable(g, a, _serving(log), name="h")
    sink(h.node)
    a.set(1)
    h.pull("p")
    assert sink(h.node) == [((START,), (DATA, [0, 1]))]


# ---- the module review's findings ------------------------------------------------------------


def test_a_retry_delay_that_would_overflow_is_capped_by_max_ms() -> None:
    policy = RetryPolicy(max_attempts=5000, initial_ms=10, factor=2.0, max_ms=30000)
    assert policy.delay_after(1025) == 30000
    assert RetryPolicy(max_attempts=5000, initial_ms=10, factor=2.0).delay_after(1500) == float(
        "inf"
    )


def test_pausable_of_finds_the_lock_state_it_depends_on() -> None:
    g = Graph()
    a = g.state(1, name="a")
    shared = graphrefly.pause_control(g, "shared")
    p = pausable(g, a, name="pa", control=shared)
    sink(p.node)
    rg = restore_graph(round_trip(g), registry=MODULE_RECIPES)
    before = {row["id"] for row in rg.describe()}
    handle = pausable_of(rg, "pa")
    assert {row["id"] for row in rg.describe()} == before  # no new lock state
    seen = sink(handle.node)
    handle.pause("l")
    rg.find("a").set(9)  # type: ignore[union-attr]
    assert seen[-1] != ((PENDING,), (DATA, 9))  # held
    handle.resume("l")
    assert seen[-1] == ((PENDING,), (DATA, 9))


def test_an_asyncio_clock_of_another_thread_is_refused_when_the_graph_is_built() -> None:
    made: list[Any] = []

    def in_loop() -> None:
        async def main() -> None:
            made.append(graphrefly.asyncio_clock())

        asyncio.run(main())

    worker = threading.Thread(target=in_loop)
    worker.start()
    worker.join()
    with pytest.raises(graphrefly.GraphReflyValueError, match="another thread"):
        Graph(clock=made[0])


# ---- the re-review's findings on the modules ---------------------------------------------------


def test_a_zero_initial_delay_never_overflows() -> None:
    assert RetryPolicy(max_attempts=5000, initial_ms=0, factor=2.0).delay_after(1026) == 0.0


def test_pausable_of_refuses_a_node_that_is_no_pausable() -> None:
    g = Graph()
    a = g.state(1, name="a")
    g.derived([a], lambda v: v, "one")
    with pytest.raises(graphrefly.GraphReflyValueError, match="not a pausable"):
        pausable_of(g, "one")
