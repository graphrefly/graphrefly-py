"""The kernel rule revisions since graphrefly e0b4383, qualified against graphrefly._kernel.

C-35, C-42 and C-44 as their texts now stand, the kernel clauses of C-51, C-53 and C-55, and
C-56, C-58, C-59 and C-60 (1) of graphrefly spec/conformance.jsonl (R-wave@4,
R-request-order@7, R-invocation@4, R-node@4, R-failure@5, R-terminals@2, R-invalidation@2,
R-subscription@5; graphrefly:D814, D818 to D827, D830). The restore clauses of C-51, C-53 and
C-55 belong to the checkpoint phase.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import Harness, Producer, Recorder, during

from graphrefly._kernel import (
    COMPLETE,
    DATA,
    ERROR,
    INVALIDATE,
    START,
    Ctx,
    Graph,
    KernelError,
    Seed,
)
from graphrefly._sentinel import SENTINEL


def echo(ctx: Ctx) -> None:
    for wave in ctx.deps[0].waves:
        for value in wave:
            ctx.down([(DATA, value)])


def deps_of(g: Graph, node_id: str) -> tuple[str, ...]:
    return next(d for d in g.describe() if d.id == node_id).deps


def node_ids(g: Graph) -> list[str]:
    return [d.id for d in g.describe()]


# ---- C-60 (1): an empty array is no output (R-wave@4) -------------------------------


def test_c60_an_empty_array_is_no_output(harness: Harness) -> None:
    g = harness.graph
    g.state("a", 1)
    kept: list[Ctx] = []

    def n(ctx: Ctx) -> None:
        kept.append(ctx)
        value = ctx.deps[0].value
        if value == 1:
            ctx.down([(DATA, 1)])
        elif value == 2:
            ctx.down([])
        elif value == 3:
            ctx.down([(DATA, "x")])
            ctx.down([])
            ctx.down([(DATA, "y")])

    g.node("N", ["a"], n)
    g.subscribe("s", "N")
    assert during(g, lambda: g.set("a", 2)) == ["s <- N: [PENDING, RESOLVED]"]
    assert g.get("N").value == 1
    assert during(g, lambda: g.set("a", 3)) == [
        's <- N: [PENDING, DATA("x")]',
        's <- N: [PENDING, DATA("y")]',
    ]
    assert during(g, lambda: kept[-1].down([])) == []
    assert during(g, lambda: kept[-1].down([(DATA, "z")])) == ['s <- N: [PENDING, DATA("z")]']


# ---- C-56: a throw drops its run's output; the kernel's COMPLETE is its own array --


@pytest.mark.parametrize("invalidate", ["auto", "manual"])
def test_c56_1_a_throw_drops_what_the_run_sent(harness: Harness, invalidate: str) -> None:
    g = harness.graph
    g.state("a", 1)

    def n(ctx: Ctx) -> None:
        value = ctx.deps[0].value
        ctx.down([(DATA, value)])
        if value == 2:
            ctx.down([(DATA, "second")])
            raise ValueError("boom")

    g.node("N", ["a"], n, invalidate=invalidate)  # type: ignore[arg-type]
    g.subscribe("s", "N")
    assert during(g, lambda: g.set("a", 2)) == ['s <- N: [PENDING, ERROR("boom")]']
    late = Recorder()
    g.subscribe("late", "N", late)
    assert late.arrays == [(("START",), (DATA, 1), (ERROR, "boom"))]


def test_c56_1_under_manual_invalidate_a_throw_drops_its_invalidate(harness: Harness) -> None:
    g = harness.graph
    g.state("a", 1)

    def n(ctx: Ctx) -> None:
        if ctx.deps[0].invalidated:
            ctx.down([(INVALIDATE,)])
            raise ValueError("boom")
        ctx.down([(DATA, ctx.deps[0].value)])

    g.node("N", ["a"], n, invalidate="manual")
    g.subscribe("s", "N")
    assert during(g, lambda: g.invalidate("a")) == ['s <- N: [PENDING, ERROR("boom")]']
    assert g.get("N").has and g.get("N").value == 1


def test_c56_2_the_kernels_complete_is_an_array_of_its_own(harness: Harness) -> None:
    g = harness.graph
    g.state("a", 1)
    g.node("N", ["a"], echo)
    g.subscribe("s", "N")

    def both() -> None:
        g.set("a", 5)
        g.complete("a")

    assert during(g, lambda: g.batch(both)) == [
        "s <- N: [PENDING, DATA(5)]",
        "s <- N: [PENDING, COMPLETE]",
    ]

    g2 = Graph(trace=True)
    g2.state("a", 1)
    g2.node("N", ["a"], echo)
    g2.subscribe("s", "N")
    assert during(g2, lambda: g2.complete("a")) == ["s <- N: [PENDING, COMPLETE]"]

    g3 = Graph(trace=True)
    g3.state("a", 1)

    def ends_itself(ctx: Ctx) -> None:
        if ctx.deps[0].terminal is not None:
            ctx.down([(DATA, "last"), (COMPLETE,)])

    g3.node("N", ["a"], ends_itself, complete="manual")
    g3.subscribe("s", "N")
    assert during(g3, lambda: g3.complete("a")) == ['s <- N: [PENDING, DATA("last"), COMPLETE]']


@pytest.mark.parametrize(
    ("raised", "payload"),
    [(ValueError("a message"), "a message"), (Exception(), ""), (KeyError("k"), "'k'")],
)
def test_c56_3_the_payload_of_a_throw_is_its_message(
    harness: Harness, raised: Exception, payload: str
) -> None:
    g = harness.graph
    g.state("a", 1)

    def n(ctx: Ctx) -> None:
        raise raised

    g.node("N", ["a"], n)
    sink = harness.sink("N")
    assert sink.arrays == [((START,), (ERROR, payload))]


@pytest.mark.parametrize("invalidate", ["auto", "manual"])
@pytest.mark.parametrize("error_first", [True, False])
@pytest.mark.parametrize("holding", [True, False])
def test_c56_4_an_invalidate_goes_first_beside_an_error(
    harness: Harness, invalidate: str, error_first: bool, holding: bool
) -> None:
    g = harness.graph
    g.state("a", 1)
    g.state("b", 2)

    def n(ctx: Ctx) -> None:
        if holding and not ctx.state:
            ctx.state = True
            ctx.down([(DATA, "held")])

    g.node("N", ["a", "b"], n, invalidate=invalidate)  # type: ignore[arg-type]
    g.subscribe("s", "N")

    def body() -> None:
        if error_first:
            g.error("a", "e")
            g.invalidate("b")
        else:
            g.invalidate("b")
            g.error("a", "e")

    expected = ['s <- N: [PENDING, ERROR("e")]']
    if holding:
        expected = ["s <- N: [PENDING, INVALIDATE]", *expected]
    assert during(g, lambda: g.batch(body)) == expected


@pytest.mark.parametrize("write_first", [True, False])
def test_c56_5_an_invalidate_goes_out_before_another_inputs_data(
    harness: Harness, write_first: bool
) -> None:
    g = harness.graph
    g.state("a", 1)
    g.state("b", 2)
    g.node("N", ["a", "b"], lambda ctx: ctx.down([(DATA, [ctx.deps[0].value, ctx.deps[1].has])]))
    g.subscribe("s", "N")

    def body() -> None:
        if write_first:
            g.set("a", 5)
            g.invalidate("b")
        else:
            g.invalidate("b")
            g.set("a", 5)

    assert during(g, lambda: g.batch(body)) == [
        "s <- N: [PENDING, INVALIDATE]",
        "s <- N: [PENDING, DATA([5,false])]",
    ]


@pytest.mark.parametrize("write_first", [True, False])
def test_c56_5_under_manual_the_function_is_given_the_invalidate(
    harness: Harness, write_first: bool
) -> None:
    g = harness.graph
    g.state("a", 1)
    g.state("b", 2)
    runs: list[tuple[object, bool]] = []

    def n(ctx: Ctx) -> None:
        runs.append((ctx.deps[0].value, ctx.deps[1].invalidated))

    g.node("N", ["a", "b"], n, invalidate="manual")
    g.subscribe("s", "N")
    runs.clear()

    def body() -> None:
        if write_first:
            g.set("a", 5)
            g.invalidate("b")
        else:
            g.invalidate("b")
            g.set("a", 5)

    assert during(g, lambda: g.batch(body)) == ["s <- N: [PENDING, RESOLVED]"]
    assert runs == [(5, True)]


# ---- C-42: payloads the rules require, refused where they are given (D814) ----------


@pytest.mark.parametrize(
    "array",
    [
        [(ERROR, True)],
        [(ERROR, False)],
        [(ERROR,)],
        [(DATA,)],
        [(DATA, SENTINEL)],
        [(COMPLETE, "x")],
        [(INVALIDATE, "x")],
        [(DATA, 1, 2)],
        [(ERROR, "e", "f")],
    ],
)
def test_c42_a_message_without_its_payload_or_with_more_is_rejected(
    harness: Harness, array: list[Any]
) -> None:
    g = harness.graph
    g.state("a", 1)
    caught: list[str] = []

    def caught_each(ctx: Ctx) -> None:
        try:
            ctx.down(array)
        except KernelError as error:
            caught.append(str(error))
        ctx.down([(DATA, "kept")])

    g.node("N", ["a"], caught_each)
    assert harness.sink("N").arrays == [((START,), (DATA, "kept"))]
    assert len(caught) == 1

    g.node("U", ["a"], lambda ctx: ctx.down(array))
    ((start, error),) = harness.sink("U").arrays
    assert start == (START,) and error[0] == ERROR and isinstance(error[1], str) and error[1]


def test_c42_host_writes_without_a_payload_are_refused(harness: Harness) -> None:
    g = harness.graph
    g.state("a", 1)
    g.state("b", 2)
    sink = harness.sink("a")
    for write in (
        lambda: g.error("a", True),
        lambda: g.error("a", SENTINEL),
        lambda: g.set("a", SENTINEL),
        lambda: g.set("a", lambda _value: SENTINEL),
    ):
        with pytest.raises(KernelError):
            write()
    assert g.get("a").value == 1 and g.get("a").ended is None

    def body() -> None:
        g.set("b", 3)
        g.set("a", lambda _value: SENTINEL)

    with pytest.raises(KernelError):
        g.batch(body)
    assert g.get("b").value == 2
    assert sink.arrays == [((START,), (DATA, 1))]


@pytest.mark.parametrize("payload", [None, 0, ""])
def test_c42_an_error_with_null_zero_or_empty_ends_its_node_with_it(
    harness: Harness, payload: object
) -> None:
    g = harness.graph
    g.state("a", 1)
    g.node("N", ["a"], lambda ctx: ctx.down([(ERROR, payload)]))
    assert harness.sink("N").arrays == [((START,), (ERROR, payload))]
    assert g.get("N").ended == (ERROR, payload)


# ---- C-44: a quiet node's activation run is no wave -----------------------------------


def test_c44_a_quiet_nodes_activation_run_is_in_the_first_array(harness: Harness) -> None:
    g = harness.graph
    g.state("a", 1)
    g.node("Q", ["a"], lambda ctx: ctx.down([(DATA, ctx.deps[0].value)]), quiet=True)
    assert during(g, lambda: g.subscribe("s", "Q")) == ["s <- Q: [START, DATA(1)]"]
    assert during(g, lambda: g.set("a", 2)) == ["s <- Q: [PENDING, DATA(2)]"]

    g2 = Graph(trace=True)
    g2.state("a", 1)

    def fails(ctx: Ctx) -> None:
        raise ValueError("e")

    g2.node("Q", ["a"], fails, quiet=True)
    assert during(g2, lambda: g2.subscribe("s", "Q")) == ['s <- Q: [START, ERROR("e")]']


# ---- C-35: a rewire to itself or to a node that depends on it is refused ------------


def test_c35_a_rewire_onto_itself_or_a_dependent_is_refused_and_a_duplicate_is_taken(
    harness: Harness,
) -> None:
    g = harness.graph
    g.state("a", 1)
    kept: list[Ctx] = []

    def d(ctx: Ctx) -> None:
        kept.append(ctx)

    g.node("D", ["a"], d)
    g.node("E", ["D"], lambda ctx: None)
    g.subscribe("s", "D")
    for deps in (["a", "D"], ["a", "E"]):
        with pytest.raises(KernelError):
            kept[-1].rewire(deps)
    assert deps_of(g, "D") == ("a",)
    kept[-1].rewire(["a", "a"])
    assert deps_of(g, "D") == ("a", "a")


# ---- C-51: requests functions make run in their nodes' creation order (D818) ------


def _request_graph(*, batch_writes: bool = False) -> tuple[Graph, list[str], dict[str, Ctx]]:
    """t and u without values, a log, ex and ey; X over [t] made before Y over [u]. At its
    dependency's first value each writes twice to the log (or in a batch of two) and then
    rewires itself to add ex or ey."""

    g = Graph()
    events: list[str] = []
    ctxs: dict[str, Ctx] = {}
    for state in ("t", "u"):
        g.state(state)
    g.state("log", "")
    g.state("ex", "ex")
    g.state("ey", "ey")

    def make(name: str, source: str, extra: str) -> Any:
        def fn(ctx: Ctx) -> None:
            ctxs[name] = ctx
            if len(ctx.deps) > 1:
                events.append(f"{name} rewired")
                return
            if not ctx.deps[0].has or ctx.state:
                return
            ctx.state = True
            ctx.down([(DATA, ctx.deps[0].value)])

            def writes() -> None:
                g.set("log", f"{name}1")
                g.set("log", f"{name}2")

            if batch_writes:
                g.batch(writes)
            else:
                writes()
            ctx.rewire([source, extra])

        return fn

    g.node("X", ["t"], make("X", "t", "ex"))
    g.node("Y", ["u"], make("Y", "u", "ey"))
    g.subscribe(
        "log-sink",
        "log",
        lambda array: events.extend(f"log {m[1]}" for m in array if m[0] == DATA and m[1]),
    )
    return g, events, ctxs


X_THEN_Y = ["log X1", "log X2", "X rewired", "log Y1", "log Y2", "Y rewired"]


@pytest.mark.parametrize("y_first", [False, True])
@pytest.mark.parametrize("batch_writes", [False, True])
def test_c51_requests_run_in_their_nodes_creation_order(y_first: bool, batch_writes: bool) -> None:
    for write_u_first in (True, False):
        g, events, _ = _request_graph(batch_writes=batch_writes)
        for node in ("Y", "X") if y_first else ("X", "Y"):
            g.subscribe(f"sink {node}", node)

        def body(g: Graph = g, u_first: bool = write_u_first) -> None:
            for state in ("u", "t") if u_first else ("t", "u"):
                g.set(state, 1)

        g.batch(body)
        assert events == X_THEN_Y, (write_u_first, events)

    g, events, _ = _request_graph(batch_writes=batch_writes)
    for node in ("Y", "X") if y_first else ("X", "Y"):
        g.subscribe(f"sink {node}", node)
    g.set("t", 1)
    g.set("u", 1)
    assert events == X_THEN_Y


def test_c51_a_sinks_write_keeps_its_place_between_the_functions_requests() -> None:
    g, events, _ = _request_graph()
    g.state("w", 0)
    g.subscribe(
        "w-sink",
        "w",
        lambda array: events.extend(f"w {m[1]}" for m in array if m[0] == DATA and m[1]),
    )
    g.subscribe("sink X", "X")
    written: list[bool] = []

    def y_sink(array: tuple[Any, ...]) -> None:
        if any(m[0] == DATA for m in array) and not written:
            written.append(True)
            g.set("w", 1)

    g.subscribe("sink Y", "Y", y_sink)

    def body() -> None:
        g.set("u", 1)
        g.set("t", 1)

    g.batch(body)
    assert events == ["log X1", "log X2", "X rewired", "w 1", "log Y1", "log Y2", "Y rewired"]


def test_c51_a_request_of_an_earlier_wave_runs_first() -> None:
    g, events, _ = _request_graph()
    g.subscribe("sink X", "X")
    g.subscribe("sink Y", "Y")
    g.subscribe("u-sink", "u", lambda array: g.set("t", 1) if array[-1][0] == DATA else None)
    g.set("u", 1)
    assert events == ["log Y1", "log Y2", "Y rewired", "log X1", "log X2", "X rewired"]


def test_c51_rewires_asked_in_a_batch_body_keep_the_bodys_order() -> None:
    g, events, ctxs = _request_graph()
    g.subscribe("sink X", "X")
    g.subscribe("sink Y", "Y")
    events.clear()

    def body() -> None:
        ctxs["Y"].rewire(["u", "ey"])
        ctxs["X"].rewire(["t", "ex"])

    g.batch(body)
    assert events == ["Y rewired", "X rewired"]


def test_c51_each_operators_replace_runs_before_its_own_rewire() -> None:
    """The second graph: A, made first, and B over one source each project a value into an
    inner of their own, replacing it and then rewiring onto it in one run; an inner that ends
    is dropped."""

    g = Graph(trace=True)
    g.state("s")
    inners: dict[str, Producer] = {}
    sent: dict[str, list[object]] = {"A": [], "B": []}

    def make(name: str) -> Any:
        inner = f"i{name}"

        def fn(ctx: Ctx) -> None:
            if len(ctx.deps) > 1:
                record = ctx.deps[1]
                for wave in record.waves:
                    for value in wave:
                        sent[name].append(value)
                        ctx.down([(DATA, value)])
                if record.terminal is not None:
                    ctx.rewire(["s"])  # the inner ended: drop it
            for wave in ctx.deps[0].waves:
                for value in wave:
                    producer = Producer()

                    def run(inner_ctx: Ctx, p: Producer = producer, v: object = value) -> None:
                        if p.ctx is None:
                            p(inner_ctx)
                            inner_ctx.down([(DATA, f"{name}:{v}")])

                    inners[name] = producer
                    g.replace(inner, [], run)
                    ctx.rewire(["s", inner])

        return fn

    g.node("iA", [], lambda ctx: None)
    g.node("iB", [], lambda ctx: None)
    g.node("A", ["s"], make("A"), complete="manual")
    g.node("B", ["s"], make("B"), complete="manual")
    g.subscribe("sink B", "B")
    g.subscribe("sink A", "A")
    g.set("s", 1)
    assert sent == {"A": ["A:1"], "B": ["B:1"]}
    inners["A"].down([(COMPLETE,)])
    inners["B"].down([(COMPLETE,)])
    assert deps_of(g, "A") == ("s",) and deps_of(g, "B") == ("s",)
    g.set("s", 2)
    assert sent == {"A": ["A:1", "A:2"], "B": ["B:1", "B:2"]}
    inners["A"].down([(DATA, "later")])
    assert sent["A"] == ["A:1", "A:2", "later"]


# ---- C-53: a dependency given more than once (D821) ---------------------------------


def places(runs: list[list[tuple[str, list[list[object]], object, object]]]) -> Any:
    return runs


def recording(runs: list[list[tuple[str, list[list[object]], object, object]]]) -> Any:
    kept: list[Ctx] = []

    def x(ctx: Ctx) -> None:
        kept.append(ctx)
        runs.append(
            [
                (
                    d.id,
                    d.waves,
                    d.value,
                    None if d.terminal is None else d.terminal[0],
                )
                for d in ctx.deps
            ]
        )

    return x, kept


def test_c53_a_rewire_to_a_dependency_twice_keeps_the_connection_and_adds_one() -> None:
    g = Graph()
    g.state("a", 1)
    runs: list[Any] = []
    x, kept = recording(runs)
    g.node("X", ["a"], x)
    g.subscribe("s", "X")
    runs.clear()
    kept[-1].rewire(["a", "a"])
    assert runs == [[("a", [], 1, None), ("a", [[1]], 1, None)]]
    assert deps_of(g, "X") == ("a", "a")
    runs.clear()
    g.set("a", 2)
    assert runs == [[("a", [[2]], 2, None), ("a", [[2]], 2, None)]]
    runs.clear()
    kept[-1].rewire(["a"])
    assert runs == [] and deps_of(g, "X") == ("a",) and g.get("a").active
    g.set("a", 3)
    assert runs == [[("a", [[3]], 3, None)]]


def test_c53_a_rewire_matches_each_place_in_order() -> None:
    g = Graph()
    g.state("a", 1)
    g.state("b", 10)
    runs: list[Any] = []
    x, kept = recording(runs)
    g.node("X", ["a", "a"], x)
    g.subscribe("s", "X")
    runs.clear()
    kept[-1].rewire(["a", "b", "a"])
    assert runs == [[("a", [], 1, None), ("b", [[10]], 10, None), ("a", [], 1, None)]]
    runs.clear()
    g.set("a", 2)
    g.set("b", 20)
    assert runs == [
        [("a", [[2]], 2, None), ("b", [], 10, None), ("a", [[2]], 2, None)],
        [("a", [], 2, None), ("b", [[20]], 20, None), ("a", [], 2, None)],
    ]


def test_c53_a_rewire_from_one_place_to_two_and_then_to_none_releases_every_connection() -> None:
    g = Graph()
    g.state("a", 1)
    g.state("b", 10)
    g.node("I", ["a"], echo)  # a computed dependency, so that its deactivation shows
    runs: list[Any] = []
    x, kept = recording(runs)
    g.node("X", ["I", "b"], x)
    g.subscribe("s", "X")
    runs.clear()
    kept[-1].rewire(["b", "I", "I"])
    assert runs == [[("b", [], 10, None), ("I", [], 1, None), ("I", [[1]], 1, None)]]
    kept[-1].rewire(["b"])
    assert not g.get("I").active
    runs.clear()
    g.set("a", 2)
    assert runs == []


def test_c53_a_replace_gives_every_place_a_snapshot() -> None:
    g = Graph(trace=True)
    g.state("a", 1)
    g.state("b", 10)
    runs: list[Any] = []
    x, _ = recording(runs)
    g.node("X", ["a", "b"], x)
    g.subscribe("s", "X")
    runs.clear()
    g.replace("X", ["a", "a"], x)
    assert runs == [[("a", [[1]], 1, None), ("a", [[1]], 1, None)]]
    assert not g.get("b").active
    runs.clear()
    g.set("a", 2)
    assert runs == [[("a", [[2]], 2, None), ("a", [[2]], 2, None)]]
    g.replace("X", ["a", "b"], x)
    assert g.get("b").active

    # An inactive node only changes its definition; an ended one gets a new instance.
    g.node("P", ["b"], x)
    g.replace("P", ["a", "a"], x)
    assert deps_of(g, "P") == ("a", "a")
    runs.clear()
    g.subscribe("sp", "P")
    assert runs == [[("a", [[2]], 2, None), ("a", [[2]], 2, None)]]
    g.node("E", ["b"], lambda ctx: ctx.down([(COMPLETE,)]))
    g.subscribe("se", "E")
    assert g.get("E").ended is not None
    runs.clear()
    g.replace("E", ["a", "a"], x)
    assert g.get("E").ended is None and runs == [[("a", [[2]], 2, None), ("a", [[2]], 2, None)]]


def test_c53_one_array_reaches_every_place_and_each_node_runs_once() -> None:
    g = Graph()
    g.state("a", 1)
    runs: list[str] = []

    def counting(name: str) -> Any:
        def fn(ctx: Ctx) -> None:
            runs.append(name)
            ctx.down([(DATA, [d.value for d in ctx.deps])])

        return fn

    g.node("X", ["a", "a"], counting("X"))
    g.node("Z", ["X", "a", "X"], counting("Z"))
    g.subscribe("s", "Z")
    runs.clear()
    g.set("a", 2)
    assert runs == ["X", "Z"]
    runs.clear()

    def twice() -> None:
        g.set("a", 3)
        g.set("a", 4)

    g.batch(twice)
    assert runs == ["X", "Z"] and g.get("Z").value == [[4, 4], 4, [4, 4]]
    runs.clear()
    g.invalidate("a")
    assert runs == [] and not g.get("Z").has


def test_c53_a_terminal_counts_at_each_place() -> None:
    g = Graph()
    g.state("a", 1)
    g.state("b", 10)
    g.node("X", ["a", "b", "a"], lambda ctx: None)
    g.subscribe("s", "X")
    g.complete("a")
    assert g.get("X").ended is None
    g.complete("b")
    assert g.get("X").ended == (COMPLETE,)

    g2 = Graph(trace=True)
    g2.state("a", 1)
    g2.node("X", ["a", "a"], lambda ctx: None)
    g2.subscribe("s", "X")
    assert during(g2, lambda: g2.error("a", "e")) == ['s <- X: [PENDING, ERROR("e")]']


def test_c53_a_replaced_dependency_is_told_at_each_of_its_places() -> None:
    g = Graph()
    g.state("a", 1)
    g.state("b", 10)
    g.node("n", ["a"], echo)
    told: list[list[bool]] = []

    def x(ctx: Ctx) -> None:
        told.append([d.replaced for d in ctx.deps])

    g.node("X", ["n", "b", "n"], x)
    g.subscribe("s", "X")
    told.clear()
    g.replace("n", ["a"], lambda ctx: ctx.down([(DATA, ctx.deps[0].value)]))
    assert told == [[True, False, True]]
    told.clear()
    g.set("a", 2)
    assert told == [[False, False, False]]


# ---- R-subscription@5: a replaced dependency leaves nothing of the old instance -----


def test_a_replaced_dependency_leaves_nothing_of_its_old_instance(harness: Harness) -> None:
    g = harness.graph
    g.state("a", 1)
    g.node("n", ["a"], lambda ctx: ctx.down([(COMPLETE,)]))
    seen: list[tuple[bool, object, bool]] = []

    def x(ctx: Ctx) -> None:
        ctx.state = (ctx.state or 0) + 1
        record = ctx.deps[0]
        seen.append((record.replaced, record.terminal, record.has))

    g.node("X", ["n"], x, complete="manual")
    g.subscribe("s", "X")
    assert seen == [(False, (COMPLETE,), False)]
    g.replace("n", ["a"], echo)
    assert seen[-1] == (True, None, True)
    assert g.private_state("X") == 2


# ---- C-55: the list and the recipe stay as they were given (D823) ----------------------


def test_c55_the_kernel_keeps_its_own_list_and_recipe() -> None:
    g = Graph()
    for name in ("a", "b", "c"):
        g.state(name, 1)
    deps = ["a"]
    recipe: dict[str, Any] = {"ref": "plusK", "config": {"k": 5, "nested": [1, [2]]}}
    g.node("P", deps, echo, recipe=recipe)
    deps.append("b")
    recipe["config"]["k"] = 6
    recipe["config"]["nested"][1].append(3)
    definition = g.definition("P")
    assert definition.deps == ("a",)
    assert definition.recipe == {"ref": "plusK", "config": {"k": 5, "nested": [1, [2]]}}
    assert isinstance(definition.recipe, dict)
    definition.recipe["config"]["k"] = 7
    assert g.definition("P").recipe["config"]["k"] == 5
    assert deps_of(g, "P") == ("a",)

    later_deps = ["a", "c"]
    later_recipe: dict[str, Any] = {"ref": "plusK", "config": {"k": 8}}

    def body() -> None:
        g.replace("P", later_deps, echo, recipe=later_recipe)
        later_deps.append("b")
        later_recipe["config"]["k"] = 9

    g.batch(body)
    assert g.definition("P").deps == ("a", "c")
    assert g.definition("P").recipe == {"ref": "plusK", "config": {"k": 8}}


def test_c55_a_rewire_takes_the_list_as_it_was_asked_for() -> None:
    g = Graph()
    for name in ("a", "b", "c"):
        g.state(name, 1)
    kept: list[Ctx] = []
    g.node("P", ["a"], lambda ctx: kept.append(ctx))
    g.subscribe("s", "P")
    asked = ["a", "c"]

    def body() -> None:
        kept[-1].rewire(asked)
        asked.append("b")

    g.batch(body)
    assert deps_of(g, "P") == ("a", "c")


# ---- R-node@4: a graph may require a recipe on every computed instance ------------------


def test_a_graph_may_require_a_recipe(harness: Harness) -> None:
    g = Graph(require_recipe=True, trace=True)
    g.state("a", 1)
    with pytest.raises(KernelError):
        g.node("N", ["a"], echo)
    assert node_ids(g) == ["a"]
    g.node("N", ["a"], echo, recipe={"ref": "echo"})
    g.subscribe("s", "N")
    with pytest.raises(KernelError):
        g.replace("N", ["a"], echo)
    assert g.definition("N").recipe == {"ref": "echo"}

    def replaces_without(ctx: Ctx) -> None:
        g.replace("N", ["a"], echo)

    g.node("M", ["a"], replaces_without, recipe={"ref": "m"})
    assert during(g, lambda: g.subscribe("sm", "M"))[0].startswith("sm <- M: [START, ERROR(")


# ---- C-58: a node is refused when a seed already makes it depend on itself (D826) --------


def _seeded_x(g: Graph, name: str = "L") -> None:
    g.state("a", 1)
    g.node("X", ["a"], echo, seed=Seed(deps=[name]))


def test_c58_creation_is_refused_through_a_seed_that_named_the_node() -> None:
    g = Graph()
    _seeded_x(g)
    with pytest.raises(KernelError):
        g.node("L", ["X"], echo)
    assert node_ids(g) == ["a", "X"]

    g = Graph()
    _seeded_x(g)
    g.node("M", ["X"], echo)
    with pytest.raises(KernelError):
        g.node("L", ["M"], echo)
    assert node_ids(g) == ["a", "X", "M"]

    g = Graph()
    _seeded_x(g)
    with pytest.raises(KernelError):
        g.node("L", ["a"], echo, seed=Seed(deps=["X"]))
    assert node_ids(g) == ["a", "X"]

    g = Graph()
    g.state("a", 1)
    with pytest.raises(KernelError):
        g.node("S", ["a"], echo, seed=Seed(deps=["S"]))
    assert node_ids(g) == ["a"]


def test_c58_a_node_its_seed_names_starts_on_it() -> None:
    g = Graph()
    _seeded_x(g)
    g.node("L", ["a"], echo)
    sink = Recorder()
    g.subscribe("s", "X", sink)
    assert deps_of(g, "X") == ("L",)
    g.set("a", 2)
    assert sink.arrays[-1] == (("PENDING",), (DATA, 2))


# ---- C-59: activation is refused while a seed names a node that does not exist (D827) -----


def test_c59_a_subscription_is_refused_while_the_seed_names_a_missing_node() -> None:
    g = Graph()
    g.state("a", 1)
    g.state("b", 2)
    g.node("X", ["a"], echo, seed=Seed(values=[0], deps=["G"]))
    for _ in range(2):
        with pytest.raises(KernelError):
            g.subscribe("s", "X")
        assert not g.get("X").active and not g.get("a").active
        assert deps_of(g, "X") == ("a",)
    g.node("G", ["a"], echo)
    sink = Recorder()
    g.subscribe("s", "X", sink)
    assert deps_of(g, "X") == ("G",)
    g.set("a", 3)
    assert sink.arrays[-1] == (("PENDING",), (DATA, 3))


def test_c59_a_dependent_cannot_start_either() -> None:
    g = Graph()
    g.state("a", 1)
    g.state("b", 2)
    g.node("X", ["a"], echo, seed=Seed(values=[0], deps=["G"]))
    g.node("Y", ["b", "X"], echo)
    with pytest.raises(KernelError):
        g.subscribe("s", "Y")
    assert not any(g.get(n).active for n in ("Y", "X", "a", "b"))
    assert deps_of(g, "Y") == ("b", "X") and deps_of(g, "X") == ("a",)


def test_c59_a_rewire_or_replace_onto_it_is_refused() -> None:
    reports: list[object] = []
    g = Graph(report=reports.append)
    g.state("a", 1)
    g.node("X", ["a"], echo, seed=Seed(values=[0], deps=["G"]))
    kept: list[Ctx] = []

    def z(ctx: Ctx) -> None:
        kept.append(ctx)
        echo(ctx)

    g.node("Z", ["a"], z)
    sink = Recorder()
    g.subscribe("s", "Z", sink)
    with pytest.raises(KernelError):
        kept[-1].rewire(["a", "X"])
    with pytest.raises(KernelError):
        g.replace("Z", ["a", "X"], z)
    assert deps_of(g, "Z") == ("a",) and g.get("Z").active and not g.get("X").active
    g.set("a", 4)
    assert sink.arrays[-1] == (("PENDING",), (DATA, 4))


# ---- the kernel review's findings ------------------------------------------------------------


def test_creating_a_chain_walks_no_upstream_unless_a_seed_named_the_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    walks: list[str] = []
    real = Graph._depends_on

    def counted(self: Graph, start: Any, target: str) -> bool:
        walks.append(target)
        return real(self, start, target)

    monkeypatch.setattr(Graph, "_depends_on", counted)
    g = Graph()
    g.state("n0", 0)
    for i in range(1, 200):
        g.node(f"n{i}", [f"n{i - 1}"], echo)
    assert walks == []
    g.node("X", ["n0"], echo, seed=Seed(deps=["L"]))
    with pytest.raises(KernelError):
        g.node("L", ["X"], echo)  # named by X's seed: walked, and refused
    assert walks


def test_only_the_tail_the_last_request_queued_is_reordered() -> None:
    g = Graph()
    g.state("s", 0)
    order: list[int] = []
    for i in range(3):
        g.state(f"t{i}", 0)
    seen_by: dict[str, int] = {}

    def make(i: int) -> Any:
        def fn(ctx: Ctx) -> None:
            if ctx.deps[0].value == 1 and not seen_by.get(f"f{i}"):
                seen_by[f"f{i}"] = 1
                g.set(f"t{i}", 1)

        return fn

    for i in (2, 1, 0):  # created in reverse, so creation order differs from run order
        g.node(f"f{i}", ["s"], make(i))
    for i in range(3):
        g.subscribe(
            f"k{i}", f"t{i}", lambda a, i=i: order.append(i) if a[-1] == (DATA, 1) else None
        )
    for i in range(3):
        g.subscribe(f"q{i}", f"f{i}")
    g.set("s", 1)
    assert order == [2, 1, 0]  # the creation order of the nodes that asked


def test_a_cyclic_or_tuple_recipe_is_kept_and_copied_safely() -> None:
    g = Graph()
    g.state("a", 1)
    cyclic: dict[str, Any] = {}
    cyclic["self"] = cyclic
    g.node("p", ["a"], echo, recipe={"ref": "r", "config": cyclic})
    copied = g.definition("p").recipe
    assert copied["config"]["self"] is copied["config"]
    inner = [1]
    g.node("q", ["a"], echo, recipe={"ref": "r", "config": (inner,)})
    inner.append(2)
    assert g.definition("q").recipe == {"ref": "r", "config": ([1],)}
