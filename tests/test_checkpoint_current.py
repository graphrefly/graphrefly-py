"""Checkpoint under R-checkpoint@3 and the recipe requirement (graphrefly-py:D27), through the
public API: the clauses of C-38 that changed since graphrefly e0b4383, C-50, C-52, C-54, C-57
and the restore clauses of C-51, C-53 and C-55."""

from __future__ import annotations

import json
from typing import Any

import pytest

from graphrefly import (
    COMPLETE,
    DATA,
    START,
    Ctx,
    Graph,
    GraphReflyCheckpointError,
    GraphReflyRestoreError,
    GraphReflyValueError,
    ManualClock,
    Node,
    Recipe,
    State,
    restore_graph,
)

Arrays = list[tuple[Any, ...]]


def sink(node: Node[Any] | None) -> Arrays:
    assert node is not None
    seen: Arrays = []
    node.subscribe(seen.append)
    return seen


def forward(ctx: Ctx) -> None:
    for wave in ctx.deps[0].waves:
        if wave:
            ctx.down([(DATA, value) for value in wave])


def echo(ctx: Ctx) -> None:
    if ctx.deps[0].has:
        ctx.emit(ctx.deps[0].value)


REGISTRY: dict[str, Any] = {"echo": lambda config, at: echo, "forward": lambda config, at: forward}


def capture(graph: Graph) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(json.dumps(graph.checkpoint()))
    return loaded


def ids(graph: Graph) -> list[str]:
    return [row["id"] for row in graph.describe()]


def state(graph: Graph, name: str) -> State[Any]:
    found = graph.find(name)
    assert isinstance(found, State)
    return found


def refused_capture(graph: Graph) -> str:
    with pytest.raises(GraphReflyCheckpointError) as caught:
        graph.checkpoint()
    return str(caught.value)


# ---- C-38: capture names the first node that cannot be saved ----------------------------------


def test_c38_capture_names_the_first_node_in_creation_order() -> None:
    g = Graph()
    a = g.state(1, name="a")
    g.retain(g.node([a], echo, name="local"))
    g.retain(g.node([], lambda ctx: ctx.emit(object()), name="bad", recipe=Recipe("echo")))
    assert (
        refused_capture(g)
        == "not restorable: local: local-only, built or replaced without a recipe"
    )

    g = Graph()
    a = g.state(1, name="a")
    g.retain(g.node([], lambda ctx: ctx.emit(object()), name="bad", recipe=Recipe("echo")))
    g.retain(g.node([a], echo, name="local"))
    assert refused_capture(g) == "not restorable: bad: its retained values are not JSON"


def test_c38_a_recipe_without_a_reference_is_refused_at_capture() -> None:
    for ref in ("",):
        g = Graph()
        a = g.state(1, name="a")
        g.node([a], echo, name="noref", recipe=Recipe(ref))
        g.node([a], echo, name="local")
        assert refused_capture(g) == "not restorable: noref: missing recipe"

    g = Graph()
    a = g.state(1, name="a")
    g.node([a], echo, name="local")
    g.node([a], echo, name="noref", recipe=Recipe(""))
    assert refused_capture(g).startswith("not restorable: local: local-only")

    g = Graph()
    a = g.state(1, name="a")
    g.node([a], echo, name="noref", recipe=Recipe("", object()))
    assert refused_capture(g) == "not restorable: noref: its recipe config is not JSON"

    g = Graph()
    a = g.state(1, name="a")
    g.node([a], echo, name="n", recipe=Recipe("echo"))
    cp = capture(g)
    del cp["nodes"][1]["recipe"]["ref"]
    with pytest.raises(GraphReflyRestoreError, match="^not restorable: n: missing recipe$"):
        restore_graph(cp, registry=REGISTRY)


def _replaced_onto_late(late_over_x: bool) -> Graph:
    g = Graph()
    a = g.state(1, name="a")
    n = g.node([a], echo, name="n", recipe=Recipe("echo"))
    x = g.state(2, name="x")
    late = g.node([x], echo, name="late", recipe=Recipe("echo")) if late_over_x else None
    if late is None:
        late = g.state(3, name="late")
    g.state(4, name="y")
    g.replace(n, [late], echo, recipe=Recipe("echo"))
    return g


def test_c38_a_dependency_made_later_is_restored_before_its_node() -> None:
    g = _replaced_onto_late(late_over_x=False)
    assert ids(g) == ["a", "n", "x", "late", "y"]
    assert ids(restore_graph(capture(g), registry=REGISTRY)) == ["a", "late", "n", "x", "y"]
    g = _replaced_onto_late(late_over_x=True)
    assert ids(restore_graph(capture(g), registry=REGISTRY)) == ["a", "x", "late", "n", "y"]


def test_c38_each_capture_names_the_first_node_of_its_own_graph() -> None:
    g = _replaced_onto_late(late_over_x=False)
    n = g.find("n")
    assert n is not None
    # n only receives late's value; it sends nothing of it.
    g.replace(n, [g.find("late")], lambda ctx: None, recipe=Recipe("echo"))  # type: ignore[list-item]
    g.retain(n)
    restored = restore_graph(capture(g), registry=REGISTRY)
    restored.retain(restored.find("n"))  # type: ignore[arg-type]
    state(g, "late").set(object())
    state(restored, "late").set(object())
    assert refused_capture(g) == "not restorable: n: its received values are not JSON"
    assert refused_capture(restored) == "not restorable: late: its retained values are not JSON"


def test_c38_an_ended_node_is_saved_with_its_values_and_terminal_only() -> None:
    g = Graph()
    a = g.state(1, name="a")

    def ends(ctx: Ctx) -> None:
        ctx.down([(DATA, ctx.deps[0].value), (COMPLETE,)])

    e = g.node([a], ends, name="e", recipe=Recipe("ends"))
    g.retain(e)
    a.set(2)
    cp = capture(g)
    record = next(node for node in cp["nodes"] if node["id"] == "e")
    assert record["saved"] == {"values": [1], "ended": ["COMPLETE"]}
    a.set(object())
    assert refused_capture(g) == "not restorable: a: its retained values are not JSON"

    a.set(5)
    cp = capture(g)
    record = next(node for node in cp["nodes"] if node["id"] == "e")
    record["saved"]["inputs"] = "anything"  # not read
    record["saved"]["state"] = {"not": "read"}
    next(node for node in cp["nodes"] if node["id"] == "a")["saved"]["deps"] = 7  # not read
    r = restore_graph(cp, registry={"ends": lambda config, at: ends})
    assert sink(r.find("e")) == [((START,), (DATA, 1), (COMPLETE,))]


def test_c38_pending_work_in_private_state_is_opened_again_by_its_setup() -> None:
    clock = ManualClock()
    done: list[str] = []

    def build(at_graph: Graph) -> tuple[Any, Any]:
        def run(ctx: Ctx) -> None:
            if ctx.deps[0].has:
                ctx.state = {"pending": ctx.deps[0].value}
                start(ctx)

        def start(ctx: Ctx) -> None:
            pending = ctx.state["pending"]  # type: ignore[index]

            def finish() -> None:
                done.append(pending)
                ctx.state = None
                ctx.emit(f"done {pending}")

            at_graph._clock.schedule(10, finish)  # type: ignore[union-attr]

        def setup(ctx: Ctx) -> None:
            if isinstance(ctx.state, dict):
                start(ctx)  # what the saved state says was in flight

        return run, setup

    g = Graph(clock=clock)
    a = g.state("job", name="a")
    run, setup = build(g)
    w = g.node([a], run, name="w", setup=setup, recipe=Recipe("work"))
    g.retain(w)
    cp = capture(g)
    assert next(n for n in cp["nodes"] if n["id"] == "w")["saved"]["state"] == {"pending": "job"}

    restored_clock = ManualClock()
    holder: dict[str, Any] = {}

    def work(config: object, at: Any) -> Any:
        holder["pair"] = build(at.graph)
        return holder["pair"]

    r = restore_graph(cp, registry={"work": work}, clock=restored_clock)
    seen = sink(r.find("w"))
    assert seen == [((START,),)]
    restored_clock.advance(9)
    assert done == []
    restored_clock.advance(1)
    assert done == ["job"] and seen[-1][-1] == (DATA, "done job")


def test_c38_what_a_restored_node_sees_of_an_invalidate_before_it_activates() -> None:
    runs: list[Any] = []

    def recorded(ctx: Ctx) -> None:
        runs.append((ctx.deps[0].has, ctx.deps[0].invalidated))
        if ctx.deps[0].has:
            ctx.emit(ctx.deps[0].value)

    g = Graph()
    a = g.state(1, name="a")
    g.retain(g.node([a], recorded, name="p", recipe=Recipe("p")))
    cp = capture(g)
    registry = {"p": lambda config, at: recorded}

    r = restore_graph(cp, registry=registry)
    state(r, "a").invalidate()
    state(r, "a").set(1)  # the value it had received: not seen
    runs.clear()
    assert sink(r.find("p")) == [((START,), (DATA, 1))] and runs == []

    r = restore_graph(cp, registry=registry)
    state(r, "a").invalidate()  # alone: seen as a dependency that holds no value
    runs.clear()
    assert sink(r.find("p")) == [((START,), (DATA, 1))] and runs == [(False, False)]


# ---- C-50: a graph that requires recipes ------------------------------------------------------


def test_c50_a_requiring_graph_refuses_an_instance_without_a_recipe() -> None:
    g = Graph(require_recipe=True)
    a = g.state(1, name="a")
    with pytest.raises(GraphReflyValueError):
        g.node([a], echo, name="raw")
    assert ids(g) == ["a"]
    p = g.node([a], echo, name="p", recipe=Recipe("echo"))
    seen = sink(p)
    with pytest.raises(GraphReflyValueError):
        g.replace(p, [a], echo)
    assert len(seen) == 1 and p.cache() == 1
    g.replace(p, [a], forward, recipe=Recipe("forward"))
    assert seen[-1][0] == (START,)

    def replaces_inner(ctx: Ctx) -> None:
        if ctx.deps[0].has:
            g.replace(inner, [a], echo)

    inner = g.node([a], echo, name="o/inner", recipe=Recipe("echo"))
    o = g.node([a], replaces_inner, name="o", recipe=Recipe("o"))
    assert sink(o)[0][1][0] == "ERROR"

    def handles(ctx: Ctx) -> None:
        try:
            g.replace(inner, [a], echo)
        except GraphReflyValueError:
            ctx.emit("refused")

    handled = g.node([a], handles, name="h", recipe=Recipe("h"))
    assert sink(handled) == [((START,), (DATA, "refused"))]
    capture(g)  # a requiring graph holds no node without a recipe

    for require in (True, False):
        r = restore_graph(
            capture(g),
            registry={**REGISTRY, "o": lambda c, at: replaces_inner, "h": lambda c, at: handles},
            require_recipe=require,
        )
        ra = r.find("a")
        assert ra is not None
        if require:
            with pytest.raises(GraphReflyValueError):
                r.node([ra], echo, name="raw")
        else:
            r.node([ra], echo, name="raw")


def test_c50_an_unknown_reference_fails_only_at_restore() -> None:
    g = Graph(require_recipe=True)
    a = g.state(1, name="a")
    g.node([a], echo, name="n", recipe=Recipe("nobody"))
    with pytest.raises(GraphReflyRestoreError, match="^not restorable: n: missing recipe nobody$"):
        restore_graph(capture(g), registry=REGISTRY)
    g2 = Graph(require_recipe=True)
    b = g2.state(1, name="b")
    g2.node([b], echo, name="n", recipe=Recipe(""))
    assert refused_capture(g2) == "not restorable: n: missing recipe"


# ---- C-52: told once of a replacement, also across a capture ----------------------------------


def _counting(ctx: Ctx) -> None:
    counted = set(ctx.state or [])  # type: ignore[call-overload]
    told = [dep.id for dep in ctx.deps if dep.replaced]
    for dep in ctx.deps:
        if dep.replaced:
            counted.discard(dep.id)
        if dep.terminal is not None:
            counted.add(dep.id)
    ctx.state = sorted(counted)
    ctx.emit([sorted(counted), told])
    if len(counted) == 2:
        ctx.down([(COMPLETE,)])


def _replace_graph() -> tuple[Graph, Any]:
    g = Graph()
    sa = g.state(1, name="sa")
    g.state(1, name="full")
    g.state(name="empty")
    b = g.state(1, name="b")
    a = g.node([sa], forward, name="a", recipe=Recipe("forward"))
    z = g.node([a, b], _counting, name="Z", complete="manual", recipe=Recipe("count"))
    return g, z


def test_c52_a_replacement_is_told_once() -> None:
    g, z = _replace_graph()
    seen = sink(z)
    state(g, "sa").complete()
    assert seen[-1][-1] == (DATA, [["a"], []])
    g.replace(g.find("a"), [g.find("empty")], forward, recipe=Recipe("forward"))  # type: ignore[arg-type,list-item]
    state(g, "b").set(2)
    assert seen[-1][-1] == (DATA, [[], ["a"]])
    state(g, "b").set(3)
    assert seen[-1][-1] == (DATA, [[], []])
    state(g, "b").complete()
    assert seen[-1][-1] == (DATA, [["b"], []])


def test_c52_a_replacement_not_told_before_a_capture_is_told_after_it() -> None:
    g, z = _replace_graph()
    sink(z)
    state(g, "sa").complete()
    g.replace(g.find("a"), [g.find("empty")], forward, recipe=Recipe("forward"))  # type: ignore[arg-type,list-item]
    cp = capture(g)
    registry = {**REGISTRY, "count": lambda config, at: _counting}
    for checkpoint in (cp, capture(restore_graph(cp, registry=registry))):
        r = restore_graph(checkpoint, registry=registry)
        seen = sink(r.find("Z"))
        assert seen[-1][-1] == (DATA, [[], ["a"]])
        state(r, "b").set(5)
        assert seen[-1][-1] == (DATA, [[], []])

    state(g, "b").set(2)  # told now
    r = restore_graph(capture(g), registry=registry)
    seen = sink(r.find("Z"))
    assert seen == [((START,), (DATA, [[], ["a"]]))]  # the saved value, not told again


# ---- C-54: the cycle check covers a restored node's seed --------------------------------------


def test_c54_a_restored_node_counts_its_seeds_dependencies_in_the_cycle_check() -> None:
    g = Graph()
    a = g.state(1, name="a")
    kept: list[Ctx] = []

    def x_run(ctx: Ctx) -> None:
        kept.append(ctx)
        echo(ctx)

    x = g.node([a], x_run, name="X", recipe=Recipe("x"))
    y = g.node([a], echo, name="Y", recipe=Recipe("echo"))
    sink(x)
    sink(y)
    kept[-1].rewire([y])
    with pytest.raises(Exception, match="depend on itself"):
        g.replace(y, [x], echo, recipe=Recipe("echo"))
    r = restore_graph(capture(g), registry={**REGISTRY, "x": lambda config, at: x_run})
    rx, ry = r.find("X"), r.find("Y")
    assert rx is not None and ry is not None
    assert next(row for row in r.describe() if row["id"] == "X")["deps"] == ["a"]
    with pytest.raises(Exception, match="depend on itself"):
        r.replace(ry, [rx], echo, recipe=Recipe("echo"))
    seen = sink(rx)
    state(r, "a").set(2)
    assert seen[-1][-1] == (DATA, 2)
    r.replace(rx, [r.find("a")], echo, recipe=Recipe("echo"))  # type: ignore[list-item]
    r.replace(ry, [rx], echo, recipe=Recipe("echo"))


# ---- C-57: an equal value sent again before the first activation ------------------------------


def _total(ctx: Ctx) -> None:
    total = ctx.state if isinstance(ctx.state, int) else 0
    for wave in ctx.deps[0].waves:
        for value in wave:
            total += value  # type: ignore[operator]
    ctx.state = total
    ctx.emit(total)


def test_c57_a_restored_node_does_not_see_an_equal_value_sent_again() -> None:
    g = Graph()
    a = g.state(1, name="a")
    u = g.node([a], _total, name="U", recipe=Recipe("total"))
    t = g.node([u], _total, name="T", recipe=Recipe("total"))
    seen = sink(t)
    cp = capture(g)
    a.set(0)
    a.set(5)
    assert [array[-1] for array in seen[1:]] == [(DATA, 2), (DATA, 8)]

    registry = {"total": lambda config, at: _total}
    r = restore_graph(cp, registry=registry)
    state(r, "a").set(0)
    rseen = sink(r.find("T"))
    assert rseen == [((START,), (DATA, 1))]
    state(r, "a").set(5)
    assert rseen[-1][-1] == (DATA, 7)

    r = restore_graph(cp, registry=registry)
    rseen = sink(r.find("T"))
    state(r, "a").set(0)
    state(r, "a").set(5)
    assert [array[-1] for array in rseen[1:]] == [(DATA, 2), (DATA, 8)]


# ---- the restore clauses of C-51, C-53 and C-55 -----------------------------------------------


def test_c51_a_restored_graph_runs_requests_in_creation_order_whichever_sink_comes_first() -> None:
    g = Graph()
    t, u = g.state(name="t"), g.state(name="u")
    g.state("", name="log")
    g.state("ex", name="ex")
    g.state("ey", name="ey")
    g.node([t], lambda ctx: None, name="X", recipe=Recipe("X"))
    g.node([u], lambda ctx: None, name="Y", recipe=Recipe("Y"))
    cp = capture(g)
    for order in (("X", "Y"), ("Y", "X")):
        events: list[str] = []
        holder: list[Graph] = []

        def maker(name: str) -> Any:
            def factory(config: object, at: Any) -> Any:
                def fn(ctx: Ctx) -> None:
                    if len(ctx.deps) > 1:
                        events.append(f"{name} rewired")  # noqa: B023 - used within its iteration
                        return
                    if not ctx.deps[0].has or ctx.state:
                        return
                    ctx.state = True
                    graph = holder[0]  # noqa: B023 - used within its iteration
                    state(graph, "log").set(f"{name}1")
                    state(graph, "log").set(f"{name}2")
                    ctx.rewire(
                        [
                            graph.find("t" if name == "X" else "u"),
                            graph.find("ex" if name == "X" else "ey"),
                        ]
                    )  # type: ignore[list-item]

                return fn

            return factory

        r = restore_graph(cp, registry={"X": maker("X"), "Y": maker("Y")})
        holder.append(r)
        r.find("log").subscribe(
            lambda array: events.extend(  # type: ignore[union-attr]  # noqa: B023 - used within its iteration
                f"log {m[1]}" for m in array if m[0] == DATA and m[1]
            )
        )
        for node in order:
            r.find(node).subscribe(lambda array: None)  # type: ignore[union-attr]

        def body(r: Graph = r) -> None:
            state(r, "u").set(1)
            state(r, "t").set(1)

        r.batch(body)
        assert events == ["log X1", "log X2", "X rewired", "log Y1", "log Y2", "Y rewired"]


def test_c53_a_dependency_given_twice_survives_a_round_trip() -> None:
    g = Graph()
    a = g.state(1, name="a")
    b = g.state(10, name="b")
    kept: list[Ctx] = []
    runs: list[list[Any]] = []

    def x_run(ctx: Ctx) -> None:
        kept.append(ctx)
        runs.append([(d.id, d.waves) for d in ctx.deps])
        ctx.emit(sum(d.value for d in ctx.deps if d.has))  # type: ignore[misc]

    x = g.node([a, b], x_run, name="X", recipe=Recipe("x"))
    sink(x)
    kept[-1].rewire([a, a])
    r = restore_graph(capture(g), registry={"x": lambda config, at: x_run})
    assert next(row for row in r.describe() if row["id"] == "X")["deps"] == ["a", "b"]
    runs.clear()
    seen = sink(r.find("X"))
    assert runs == [] and seen == [((START,), (DATA, 2))]
    assert next(row for row in r.describe() if row["id"] == "X")["deps"] == ["a", "a"]
    state(r, "a").set(3)
    assert runs == [[("a", [[3]]), ("a", [[3]])]]

    cp = capture(g)
    record = next(n for n in cp["nodes"] if n["id"] == "X")
    record["deps"] = ["a", "a"]
    record["saved"] = None
    for activate_first in (False, True):
        r = restore_graph(cp, registry={"x": lambda config, at: x_run})
        if activate_first:
            sink(r.find("X"))
        r.replace(r.find("X"), [r.find("a"), r.find("b")], x_run, recipe=Recipe("x"))  # type: ignore[list-item]
        assert next(n for n in r.checkpoint()["nodes"] if n["id"] == "X")["deps"] == ["a", "b"]


def test_c55_a_restored_node_sends_what_the_live_one_sends() -> None:
    def plus_k(config: Any, at: Any) -> Any:
        k = config["k"]
        return lambda ctx: ctx.emit(ctx.deps[0].value + k) if ctx.deps[0].has else None  # type: ignore[operator]

    g = Graph()
    a = g.state(1, name="a")
    config: dict[str, Any] = {"k": 5, "nested": [1, [2]]}
    p = g.node([a], plus_k(config, None), name="P", recipe=Recipe("plusK", config))
    seen = sink(p)
    config["k"] = 6
    config["nested"][1].append(3)
    read = g.definition(p)
    assert read.recipe is not None and read.recipe.config == {"k": 5, "nested": [1, [2]]}
    read.recipe.config["k"] = 7  # type: ignore[index]
    a.set(2)
    cp = capture(g)
    assert next(n for n in cp["nodes"] if n["id"] == "P")["recipe"]["config"]["k"] == 5
    r = restore_graph(cp, registry={"plusK": plus_k})
    rseen = sink(r.find("P"))
    state(r, "a").set(3)
    a.set(3)
    assert rseen[-1] == seen[-1] == (("PENDING",), (DATA, 8))


def test_c55_a_configuration_with_an_own_key_named_proto_is_kept_and_restored() -> None:
    """C-55's Q: a configuration read from JSON text with a key named ``__proto__`` keeps
    both keys in the definition and in the checkpoint, and the restore's factory is given
    both (R-node@4, R-checkpoint@3)."""

    text = '{"__proto__":{"x":1},"k":2}'
    given: list[str] = []

    def plus_k(config: Any, at: Any) -> Any:
        given.append(json.dumps(config, separators=(",", ":")))
        k = config["k"]
        return lambda ctx: ctx.emit(ctx.deps[0].value + k) if ctx.deps[0].has else None  # type: ignore[operator]

    g = Graph()
    a = g.state(1, name="a")
    config = json.loads(text)
    q = g.node([a], plus_k(config, None), name="Q", recipe=Recipe("plusK", config))
    read = g.definition(q)
    assert read.recipe is not None
    assert json.dumps(read.recipe.config, separators=(",", ":")) == text
    cp = capture(g)
    saved = next(n for n in cp["nodes"] if n["id"] == "Q")["recipe"]["config"]
    assert json.dumps(saved, separators=(",", ":")) == text
    given.clear()
    r = restore_graph(cp, registry={"plusK": plus_k})
    assert given == [text]  # the factory is given the configuration with the key
    restored = r.definition(r.find("Q"))  # type: ignore[arg-type]
    assert restored.recipe is not None
    assert json.dumps(restored.recipe.config, separators=(",", ":")) == text
    rseen = sink(r.find("Q"))
    state(r, "a").set(4)
    assert rseen[-1] == (("PENDING",), (DATA, 6))
