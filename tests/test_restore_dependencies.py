"""A restore refuses a node over dependencies building it would not give it (R-checkpoint@4,
graphrefly:D836, C-61).

Every built-in recipe of the package is built once; each node's saved dependencies are then
edited, one edit per restore, as a checkpoint edited by hand would have them.
"""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

import graphrefly as api
from graphrefly import Graph, ManualClock, Node, Recipe, restore_graph
from graphrefly import operators as op
from graphrefly._modules import (
    MODULE_RECIPES,
    history,
    pausable,
    pausable_of,
    pullable,
    pullable_of,
    restartable_of,
)
from graphrefly.exceptions import GraphReflyRestoreError, GraphReflyValueError


class _Runner:
    """A runner that keeps the jobs it is given and runs none."""

    def spawn(self, job: Callable[[], Awaitable[None]]) -> object:
        return None


def _forward(ctx: Any) -> None:
    for values in ctx.deps[0].waves:
        if values:
            ctx.down([("DATA", value) for value in values])


def _collect(node: Node[Any]) -> list[Any]:
    values: list[Any] = []
    node.subscribe(lambda wave: values.extend(m[1] for m in wave if m[0] == "DATA"))
    return values


_HOST_RECIPES: dict[str, Any] = {
    "id": lambda _config, _at: lambda value: value,
    "yes": lambda _config, _at: lambda _value: True,
    "add": lambda _config, _at: lambda acc, value: acc + value,
    "sum": lambda _config, _at: lambda p, q: p + q,
    "job": lambda _config, _at: lambda value, _signal: value,
    "follow": lambda _config, at: lambda _value: at.graph.find("b"),
    "page": lambda _config, _at: lambda ctx, _params: None,
    "fwd": lambda _config, _at: _forward,
}
_REGISTRY: dict[str, Any] = {**op.OPERATOR_RECIPES, **MODULE_RECIPES, **_HOST_RECIPES}


def _every_recipe() -> dict[str, Any]:
    g = Graph(runner=_Runner(), clock=ManualClock())
    a = g.state(1, name="a")
    b = g.state(2, name="b")
    g.state(9, name="x")
    op.merge(g, [a, b], name="merge")
    op.with_latest_from(g, a, [b], name="withLatestFrom")
    op.zip(g, [a, b], name="zip")
    op.concat(g, [a, b], name="concat")
    op.race(g, [a, b], name="race")
    op.map(g, a, lambda v: v, name="map", recipe=Recipe("id"))
    op.filter(g, a, lambda _v: True, name="filter", recipe=Recipe("yes"))
    op.tap(g, a, lambda v: v, name="tap", recipe=Recipe("id"))
    op.scan(g, a, lambda acc, v: acc + v, 0, name="scan", recipe=Recipe("add"))
    op.reduce(g, a, lambda acc, v: acc + v, 0, name="reduce", recipe=Recipe("add"))
    op.distinct_until_changed(g, a, name="distinctUntilChanged")
    op.pairwise(g, a, name="pairwise")
    op.take(g, a, 2, name="take")
    op.skip(g, a, 1, name="skip")
    op.take_while(g, a, lambda _v: True, name="takeWhile", recipe=Recipe("yes"))
    op.first(g, a, name="first")
    op.last(g, a, name="last")
    g.derived([a, b], lambda p, q: p + q, "derived", recipe=Recipe("sum"))
    op.valve(g, a, b, name="valve")
    op.pause(g, a, g.state([], name="locks"), name="pause")
    op.sample(g, a, b, name="sample")
    op.take_until(g, a, b, name="takeUntil")
    op.buffer(g, a, b, name="buffer")
    op.buffer_count(g, a, 2, name="bufferCount")
    op.debounce(g, a, 5, name="debounce")
    op.throttle(g, a, 5, name="throttle")
    op.audit_time(g, a, 5, name="auditTime")
    op.delay(g, a, 5, name="delay")
    op.buffer_time(g, a, 5, name="bufferTime")
    op.timeout(g, a, 5, name="timeout")
    e = g.state(0, name="e")  # catchError's own source, which ends with ERROR
    op.catch_error(g, e, lambda _e: b, name="catchError", recipe=Recipe("follow"))
    op.latest_async(g, a, lambda v, _s: v, name="latestAsync", recipe=Recipe("job"))
    op.concat_map(g, a, lambda _v: b, name="concatMap", recipe=Recipe("follow"))
    op.switch_map(g, a, lambda _v: b, name="switchMap", recipe=Recipe("follow"))
    op.merge_map(g, a, lambda _v: b, name="mergeMap", recipe=Recipe("follow"))
    op.exhaust_map(g, a, lambda _v: b, name="exhaustMap", recipe=Recipe("follow"))

    def inner(graph: Graph, deps: list[Node[Any]], name: str) -> Node[Any]:
        return graph.node(deps, _forward, name, recipe=Recipe("fwd"))

    op.retry(g, [a], inner, max_attempts=2, name="retry")
    pausable(g, a, "pausable")
    history(g, a, 3, "history")
    pullable(g, a, lambda _ctx, _params: None, "holder", recipe=Recipe("page"))
    # Active once, so each places its inner, a relay; released, so the graph is cold (C-61).
    held = [g.retain(g.find(name)) for name in ("catchError", *_HIGHER_ORDER)]  # type: ignore[arg-type]
    e.error("boom")
    for release in held:
        release()
    return g.checkpoint()


_HIGHER_ORDER = ("concatMap", "switchMap", "mergeMap", "exhaustMap")


def _restore(checkpoint: dict[str, Any]) -> Graph:
    return restore_graph(checkpoint, registry=_REGISTRY, runner=_Runner(), clock=ManualClock())


def _edited(checkpoint: dict[str, Any], name: str, deps: list[str]) -> dict[str, Any]:
    edited = copy.deepcopy(checkpoint)
    next(n for n in edited["nodes"] if n["id"] == name)["deps"] = deps
    return edited


def _built_in(node: dict[str, Any]) -> bool:
    """A node a built-in recipe builds; an inner of the host's own recipe is the host's to check."""

    recipe = node.get("recipe")
    return recipe is not None and ("." in recipe["ref"] or recipe["ref"] == "history")


# Every such refusal gives one reason, the same in every package (graphrefly:D836; the root's
# spec/fixtures/d797-rereview.v1.json, checkpointReasons.unbuiltDependencies).
UNBUILT_DEPENDENCIES = "its dependencies are not those building it would give"


def _refused(checkpoint: dict[str, Any], name: str, deps: list[str]) -> None:
    with pytest.raises(
        GraphReflyRestoreError, match=rf"^not restorable: {name}: {UNBUILT_DEPENDENCIES}$"
    ):
        _restore(_edited(checkpoint, name, deps))


def test_c61_every_built_in_recipe_restores_from_an_unedited_checkpoint() -> None:
    checkpoint = _every_recipe()
    built = {n["recipe"]["ref"] for n in checkpoint["nodes"] if n.get("recipe")}
    for ref in _REGISTRY:
        if "." in ref or ref == "history":
            assert ref in built, f"{ref} is built in the graph"
    relays = [
        n for n in checkpoint["nodes"] if n["id"].endswith("/inner") and n["id"] != "retry/inner"
    ]
    assert {n["id"]: n["deps"] for n in relays} == {
        f"{name}/inner": ["b"] for name in ("catchError", *_HIGHER_ORDER)
    }
    _restore(checkpoint)


def test_c61_a_restore_refuses_a_node_given_none_of_its_dependencies_or_one_of_them_twice() -> None:
    checkpoint = _every_recipe()
    for node in filter(_built_in, checkpoint["nodes"]):
        _refused(checkpoint, node["id"], [])
        _refused(checkpoint, node["id"], [*node["deps"], node["deps"][0]])


@pytest.mark.parametrize(
    "name",
    ["withLatestFrom", "valve", "pause", "sample", "takeUntil", "buffer", "pausable", "holder"],
)
def test_c61_a_restore_refuses_a_node_of_two_inputs_given_its_first_alone(name: str) -> None:
    _refused(_every_recipe(), name, ["a"])


def test_c61_a_restore_refuses_dependencies_a_builder_never_gives() -> None:
    checkpoint = _every_recipe()
    for node in checkpoint["nodes"]:
        if _built_in(node) and len(node["deps"]) == 1:
            _refused(checkpoint, node["id"], ["a", "x"])
    _refused(checkpoint, "concat", ["b"])
    _refused(checkpoint, "concat", ["x"])
    _refused(checkpoint, "holder", ["a", "b"])
    _refused(checkpoint, "retry", ["x", "retry/inner", "retry/restart"])
    _restore(_edited(checkpoint, "merge", ["b", "x", "a"]))  # building can give it
    _restore(_edited(checkpoint, "map", ["x"]))  # building can give it


def test_c61_a_derived_is_refused_over_no_dependency_and_over_one_twice() -> None:
    checkpoint = _every_recipe()
    _refused(checkpoint, "derived", [])
    _refused(checkpoint, "derived", ["a", "a"])


def test_c61_a_producer_is_refused_over_a_dependency_before_its_factory_runs() -> None:
    """A producer has no dependency; given one by an edited checkpoint it restored and sent
    its value again on each of that input's waves (Codex's third re-review of 2026-12-09,
    item F)."""

    made: list[str] = []

    def seven(_config: object, at: api.RecipeContext) -> Any:
        made.append(at.name)
        return lambda: 7

    g = Graph()
    g.state(1, name="a")
    g.producer(lambda: 7, "p", recipe=Recipe("seven"))
    checkpoint = g.checkpoint()
    restore_graph(checkpoint, registry={"seven": seven})
    assert made == ["p"]
    with pytest.raises(
        GraphReflyRestoreError, match=rf"^not restorable: p: {UNBUILT_DEPENDENCIES}$"
    ):
        restore_graph(_edited(checkpoint, "p", ["a"]), registry={"seven": seven})
    assert made == ["p"]


@pytest.mark.parametrize("saved_deps", [["a"], ["a", "b"]], ids=["one", "two"])
def test_c61_a_producer_is_refused_over_lifetime_dependencies_before_its_factory_runs(
    saved_deps: list[str],
) -> None:
    """A producer's callback has no ctx, so nothing rewires it; a checkpoint of an active one
    edited to hold lifetime dependencies restored, and sent the value again on each of their
    waves (Codex's fourth re-review of 2026-12-11, finding 4; graphrefly-py:D47)."""

    made: list[str] = []

    def seven(_config: object, at: api.RecipeContext) -> Any:
        made.append(at.name)
        return lambda: 7

    g = Graph()
    g.state(1, name="a")
    g.state(2, name="b")
    g.retain(g.producer(lambda: 7, "p", recipe=Recipe("seven")))
    checkpoint = g.checkpoint()
    edited = copy.deepcopy(checkpoint)
    saved = next(n for n in edited["nodes"] if n["id"] == "p")["saved"]
    saved["deps"] = saved_deps
    saved["inputs"] = [{"has": True, "values": [1], "ended": None} for _ in saved_deps]
    with pytest.raises(
        GraphReflyRestoreError, match=rf"^not restorable: p: {UNBUILT_DEPENDENCIES}$"
    ):
        restore_graph(edited, registry={"seven": seven})
    assert made == []


def test_c61_an_active_producer_restores_over_no_lifetime_dependency() -> None:
    """As captured, and with an empty list named."""

    g = Graph()
    g.state(1, name="a")
    g.retain(g.producer(lambda: 7, "p", recipe=Recipe("seven")))
    checkpoint = g.checkpoint()
    named = copy.deepcopy(checkpoint)
    next(n for n in named["nodes"] if n["id"] == "p")["saved"]["deps"] = []
    for cp in (checkpoint, named):
        restored = restore_graph(cp, registry={"seven": lambda _config, _at: lambda: 7})
        node, source = restored.find("p"), restored.find("a")
        assert node is not None
        values = _collect(node)
        assert isinstance(source, api.State)
        source.set(2)
        assert values == [7]


def test_c61_a_rewired_dynamic_node_restores_over_its_lifetime_dependencies() -> None:
    """The producer's check is its own: an operator that rewires keeps the lifetime
    dependencies it was captured with."""

    checkpoint = _switch(cold=False)
    assert any((n["saved"] or {}).get("deps") for n in checkpoint["nodes"])
    _restore(checkpoint)


def test_c61_the_api_names_the_dependencies_a_factory_is_given() -> None:
    seen: list[tuple[str, ...]] = []

    def factory(_config: object, at: api.RecipeContext) -> Any:
        seen.append(at.deps)
        return lambda _value: 0

    g = Graph()
    a = g.state(1, name="a")
    b = g.state(2, name="b")
    g.derived([a, b], lambda p, q: p + q, "d", recipe=Recipe("f"))
    restore_graph(g.checkpoint(), registry={"f": factory})
    assert seen == [("a", "b")]


# The re-review of 2026-12-09 (its findings F1 to F3): what the edits above did not reach.


def test_c61_a_restore_refuses_a_pausable_whose_second_dependency_is_not_a_plain_state() -> None:
    checkpoint = _every_recipe()
    _refused(checkpoint, "pausable", ["a", "concat"])  # the right count, the wrong role
    _restore(_edited(checkpoint, "pausable", ["x", "pausable/locks"]))  # another input


@pytest.mark.parametrize(
    ("owner", "control", "handle"),
    [("holder", "holder/demand", pullable_of), ("retry", "retry/restart", restartable_of)],
    ids=["demand", "restart"],
)
def test_c61_a_restore_refuses_a_holder_or_an_owner_whose_control_is_not_a_plain_state(
    owner: str, control: str, handle: Callable[[Graph, str], object]
) -> None:
    """Its control record replaced by a computed node's under the same id, the restore gave
    a graph whose handle then raised "is not a state" (Codex's third re-review of
    2026-12-09, item E)."""

    checkpoint = _every_recipe()
    handle(_restore(checkpoint), owner)
    edited = copy.deepcopy(checkpoint)
    computed = {**next(n for n in edited["nodes"] if n["id"] == "history"), "id": control}
    edited["nodes"] = [computed if n["id"] == control else n for n in edited["nodes"]]
    with pytest.raises(
        GraphReflyRestoreError, match=rf"^not restorable: {owner}: {UNBUILT_DEPENDENCIES}$"
    ):
        _restore(edited)


def _inner_as(checkpoint: dict[str, Any], source: str) -> dict[str, Any]:
    """``checkpoint`` with retry's inner replaced by the record of ``source``."""

    edited = copy.deepcopy(checkpoint)
    record = {**next(n for n in edited["nodes"] if n["id"] == source), "id": "retry/inner"}
    edited["nodes"] = [record if n["id"] == "retry/inner" else n for n in edited["nodes"]]
    return edited


def test_c61_a_restore_refuses_an_owner_whose_inner_is_a_plain_state() -> None:
    """Each restart replaces the inner (R-restart@3) and a state is never replaced
    (R-node@4): restored, the owner ended at its first restart (Codex's fourth re-review of
    2026-12-11, finding 1)."""

    with pytest.raises(
        GraphReflyRestoreError, match=rf"^not restorable: retry: {UNBUILT_DEPENDENCIES}$"
    ):
        _restore(_inner_as(_every_recipe(), "b"))


@pytest.mark.parametrize("source", ["retry/inner", "map", "zip"])
def test_c61_an_owner_restores_and_restarts_over_its_inner_or_another_computed_node(
    source: str,
) -> None:
    restored = _restore(_inner_as(_every_recipe(), source))
    owner = restartable_of(restored, "retry")
    values = _collect(owner.node)
    assert len(values) == 1
    owner.restart()
    assert values == [values[0]] * 2
    assert owner.node.status.output == "open"


def test_c61_two_pausables_over_one_lock_state_restore() -> None:
    g = Graph()
    p = pausable(g, g.state(1, name="a"), "p")
    pausable(g, g.state(2, name="b"), "q", control=p.control)
    restored = restore_graph(g.checkpoint(), registry=MODULE_RECIPES)
    assert pausable_of(restored, "q").control.locks is restored.find("p/locks")


def test_c61_a_restore_refuses_a_state_given_a_dependency_and_keeps_a_damaged_formats_reason() -> (
    None
):
    checkpoint = _every_recipe()
    _refused(checkpoint, "b", ["a"])
    with pytest.raises(GraphReflyRestoreError, match=r"^not restorable: b: invalid dependencies$"):
        _restore(_edited(checkpoint, "b", [1]))  # type: ignore[list-item]


def _switch(*, cold: bool) -> dict[str, Any]:
    g = Graph()
    a = g.state(1, name="a")
    b = g.state(2, name="b")
    g.state(3, name="c")
    release = g.retain(op.switch_map(g, a, lambda _v: b, name="s", recipe=Recipe("follow")))
    if cold:
        release()
    return g.checkpoint()


def test_c61_a_relay_is_refused_over_any_number_but_one_and_a_rewire_restores() -> None:
    """A relay is built over the one node a callback returned (place_relay), so a restore
    refuses it over none or over two before the graph is returned; activating one over none
    ended with ERROR "tuple index out of range"."""

    cold = _switch(cold=True)
    assert next(n for n in cold["nodes"] if n["id"] == "s/inner")["deps"] == ["b"]
    _refused(cold, "s/inner", [])
    _refused(cold, "s/inner", ["b", "c"])
    _restore(_edited(cold, "s/inner", ["c"]))  # another node, as a callback can give it
    hot = _switch(cold=False)
    saved = next(n for n in hot["nodes"] if n["id"] == "s")["saved"]
    assert saved["deps"] == ["a", "s/inner"]  # the operator's lifetime dependencies
    _restore(hot)


# The follow-up to Codex's fourth re-review, 2026-12-12: an operator that places its inner in a
# node of its own rewires to it, and that node is always computed. A live operator saves it as a
# dependency of its lifetime, so one whose record is a state's is refused, naming the operator.


def _with_inner(operator: str, *, live: bool) -> dict[str, Any]:
    """``s`` over a, its inner over b: active at the capture, or released before it."""

    g = Graph(clock=ManualClock())
    a, b, c = g.state(1, name="a"), g.state(2, name="b"), g.state(3, name="c")
    g.node([c], _twice, "twice", recipe=Recipe("twice"))
    build = getattr(op, operator)
    release = g.retain(build(g, a, lambda _value: b, name="s", recipe=Recipe("follow")))
    if operator == "catch_error":
        a.error("boom")
    if not live:
        release()
    return g.checkpoint()


def _twice(ctx: Any) -> None:
    for values in ctx.deps[0].waves:
        if values:
            ctx.down([("DATA", value * 2) for value in values])


def _slot_as(checkpoint: dict[str, Any], name: str, slot: str = "s/inner") -> dict[str, Any]:
    edited = copy.deepcopy(checkpoint)
    record = next(n for n in edited["nodes"] if n["id"] == name)
    edited["nodes"] = [
        {**copy.deepcopy(record), "id": slot} if n["id"] == slot else n for n in edited["nodes"]
    ]
    return edited


def _restore_inner(checkpoint: dict[str, Any], **more: Any) -> Graph:
    registry = {**_REGISTRY, "twice": lambda _config, _at: _twice, **more}
    return restore_graph(checkpoint, registry=registry, clock=ManualClock())


_PLACES_INNER = ("switch_map", "merge_map", "concat_map", "exhaust_map", "catch_error")
_UNBUILT_S = rf"^not restorable: s: {UNBUILT_DEPENDENCIES}$"


@pytest.mark.parametrize("operator", _PLACES_INNER)
def test_c61_a_live_operator_is_refused_over_a_state_in_its_inners_place(operator: str) -> None:
    checkpoint = _with_inner(operator, live=True)
    for cp in (checkpoint, _restore_inner(checkpoint).checkpoint()):
        with pytest.raises(GraphReflyRestoreError, match=_UNBUILT_S):
            _restore_inner(_slot_as(cp, "b"))


@pytest.mark.parametrize("operator", _PLACES_INNER)
def test_c61_an_operator_restores_over_its_own_inner_and_over_another_computed_one(
    operator: str,
) -> None:
    """A guard: live and cold, and live over another computed node; restored twice."""

    live = _with_inner(operator, live=True)
    for checkpoint, over, factor in (
        (live, "b", 1),
        (_with_inner(operator, live=False), "b", 1),
        (_slot_as(live, "twice"), "c", 2),
    ):
        g = _restore_inner(_restore_inner(checkpoint).checkpoint())
        node, source = g.find("s"), g.find(over)
        assert node is not None and isinstance(source, api.State)
        values = _collect(node)
        source.set(5)
        assert values[-1] == 5 * factor
        assert node.status.output == "open"


def test_c61_a_live_merge_map_is_refused_over_a_state_in_either_inners_place() -> None:
    g = Graph()
    a, _b, _c = g.state("b", name="a"), g.state(2, name="b"), g.state(3, name="c")
    g.retain(op.merge_map(g, a, lambda name: g.find(name), name="s", recipe=Recipe("named")))
    a.set("c")
    checkpoint = g.checkpoint()
    saved = next(n for n in checkpoint["nodes"] if n["id"] == "s")["saved"]
    assert saved["deps"] == ["a", "s/inner", "s/inner1"]
    named = {"named": lambda _config, at: lambda name: at.graph.find(name)}
    _restore_inner(checkpoint, **named)
    for slot in ("s/inner", "s/inner1"):
        with pytest.raises(GraphReflyRestoreError, match=_UNBUILT_S):
            _restore_inner(_slot_as(checkpoint, "b", slot), **named)


@pytest.mark.parametrize("ref", ["mine", "operators.switchMap", "operators.catchError"])
def test_c61_a_hosts_own_node_that_rewired_to_a_state_restores(ref: str) -> None:
    """A guard: under an operator's recipe name too, and from a factory that has no hash."""

    def mine(ctx: Any) -> None:
        if len(ctx.deps) == 1:
            ctx.rewire([a, b])
        else:
            ctx.down([("DATA", ctx.deps[1].value)])

    class Factory:
        __hash__ = None  # type: ignore[assignment]

        def __call__(self, _config: object, _at: api.RecipeContext) -> Any:
            return mine

    g = Graph()
    a, b = g.state(1, name="a"), g.state(2, name="b")
    g.retain(g.node([a], mine, "n", recipe=Recipe(ref)))
    restored = _restore_inner(g.checkpoint(), **{ref: Factory()})
    node, source = restored.find("n"), restored.find("b")
    assert node is not None and isinstance(source, api.State)
    values = _collect(node)
    source.set(5)
    assert values[-1] == 5


def test_c61_a_switch_map_never_run_restores_beside_a_hosts_state_at_its_inners_name() -> None:
    g = Graph()
    a, b = g.state(1, name="a"), g.state(2, name="b")
    op.switch_map(g, a, lambda _value: b, name="s", recipe=Recipe("follow"))
    g.state(2, name="s/inner")
    _restore_inner(g.checkpoint())


# Codex's fifth re-review, 2026-12-12, F5: what a live operator depends on is checked by what its
# own function admits, not by which registry entry built it nor by its declared dependencies.


def _forwarding(ref: str) -> Any:
    return lambda config, at: _REGISTRY[ref](config, at)


_REFS = {
    "switch_map": "operators.switchMap",
    "merge_map": "operators.mergeMap",
    "concat_map": "operators.concatMap",
    "exhaust_map": "operators.exhaustMap",
    "catch_error": "operators.catchError",
}


def _record(checkpoint: dict[str, Any], name: str = "s") -> Any:
    return next(n for n in checkpoint["nodes"] if n["id"] == name)


def test_c61_a_switched_catch_error_over_a_state_is_refused_with_its_source_edited_too() -> None:
    checkpoint = _slot_as(_with_inner("catch_error", live=True), "b")
    _record(checkpoint)["deps"] = ["s/inner"]
    with pytest.raises(GraphReflyRestoreError, match=_UNBUILT_S):
        _restore_inner(checkpoint)


@pytest.mark.parametrize("operator", _PLACES_INNER)
def test_c61_a_live_operator_is_refused_under_an_entry_that_calls_the_built_in_one(
    operator: str,
) -> None:
    checkpoint = _with_inner(operator, live=True)
    forwarding = {_REFS[operator]: _forwarding(_REFS[operator])}
    with pytest.raises(GraphReflyRestoreError, match=_UNBUILT_S):
        _restore_inner(_slot_as(checkpoint, "b"), **forwarding)
    for live in (True, False):
        g = _restore_inner(_with_inner(operator, live=live), **forwarding)
        s, b = g.find("s"), g.find("b")
        assert s is not None and isinstance(b, api.State)
        values = _collect(s)
        b.set(5)
        assert values[-1] == 5


@pytest.mark.parametrize("operator", _PLACES_INNER)
def test_c61_a_live_operator_is_refused_over_lifetime_dependencies_no_run_of_it_requests(
    operator: str,
) -> None:
    """Another node in the inner's place, the inner twice, and the inner ahead of the source."""

    checkpoint = _with_inner(operator, live=True)
    inner = _record(checkpoint)["saved"]["deps"][-1]
    for deps in (["a", "twice"], ["a", inner, inner], [inner, "a"], ["twice"]):
        edited = copy.deepcopy(checkpoint)
        saved = _record(edited)["saved"]
        saved.update(deps=deps, inputs=[saved["inputs"][0] for _ in deps])
        with pytest.raises(GraphReflyRestoreError, match=_UNBUILT_S):
            _restore_inner(edited)


def test_c61_a_live_merge_map_is_refused_over_a_position_beyond_its_capacity() -> None:
    g = Graph()
    a, b = g.state(1, name="a"), g.state(2, name="b")
    g.retain(op.merge_map(g, a, lambda _value: b, 1, name="s", recipe=Recipe("follow")))
    checkpoint = g.checkpoint()
    checkpoint["nodes"].append({**copy.deepcopy(_record(checkpoint, "s/inner")), "id": "s/inner1"})
    _restore_inner(checkpoint)
    _record(checkpoint)["saved"]["deps"] = ["a", "s/inner1"]
    with pytest.raises(GraphReflyRestoreError, match=_UNBUILT_S):
        _restore_inner(checkpoint)


@pytest.mark.parametrize("operator", _PLACES_INNER)
def test_an_ended_operator_restores_whatever_else_its_record_holds(operator: str) -> None:
    """A guard: of an ended node only the values and the terminal are read."""

    checkpoint = _slot_as(_with_inner(operator, live=True), "b")
    _record(checkpoint)["saved"]["ended"] = ["COMPLETE"]
    restored = _restore_inner(checkpoint)
    assert _record(restored.checkpoint())["saved"] == {"values": [2], "ended": ["COMPLETE"]}


@pytest.mark.parametrize("operator", _PLACES_INNER)
def test_an_operator_whose_rewire_was_refused_is_captured_and_restores(operator: str) -> None:
    """A guard: the inner's node is there already and is replaced after the wave, and then the
    rewire to one that depends on the operator is refused. Its private state is then ahead of its
    dependencies, and nothing was edited."""

    g = Graph(report=lambda _problem: None)
    a, b = g.state(1, name="a"), g.state(2, name="b")
    follows = [b]
    s = getattr(op, operator)(g, a, lambda _value: follows[0], name="s", recipe=Recipe("follow"))
    release = g.retain(s)
    if operator == "catch_error":
        a.error("boom")
    release()
    follows[0] = s
    g.retain(s)
    checkpoint = g.checkpoint()
    saved = _record(checkpoint)["saved"]
    assert saved["ended"] is None
    assert "deps" not in saved
    assert saved["state"].get("switched") or len(saved["state"]["inners"]) == 1
    again = _restore_inner(checkpoint).checkpoint()
    assert _record(again)["saved"] == saved


def test_pausable_of_is_refused_over_one_state_twice_and_over_a_computed_lock() -> None:
    """As the root's ``pausableOf``; over one state twice it was given until 2026-12-12."""

    g = Graph()
    b = g.state(["user"], name="b")
    callback = g.definition(pausable(g, g.state(1, name="a"), "p").node).callback
    assert callback is not None
    computed = g.derived([b], lambda value: value, "computed")
    g.node([b, b], callback, "twice")
    g.node([b, computed], callback, "over")
    for name in ("twice", "over"):
        with pytest.raises(GraphReflyValueError):
            pausable_of(g, name)
    pausable_of(g, "p").pause("one")
