"""The pause, history, demand and restart modules (R-pause@2, R-history@1, R-demand@1,
R-restart@3), over the facade's ordinary nodes; their public shape is graphrefly-py:D28.

Each module places ordinary nodes, with their recipes, so a graph built with them can be
captured and restored: put :data:`MODULE_RECIPES` in ``restore_graph``'s registry and
rebuild a handle with the module's ``*_of`` function.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from graphrefly import _kernel as _k
from graphrefly._facade import (
    Ctx,
    Graph,
    Node,
    Recipe,
    RecipeContext,
    SetupCallback,
    State,
    _over,
    _refuse_unbuilt,
)
from graphrefly.exceptions import GraphReflyValueError

type NodeCallback = Callable[[Ctx], object]


def _node(graph: Graph, name: str) -> Node[Any]:
    found = graph.find(name)
    if found is None:
        msg = f"no node {name}"
        raise GraphReflyValueError(msg)
    return found


def _state(graph: Graph, name: str) -> State[Any]:
    found = _node(graph, name)
    if not isinstance(found, State):
        msg = f"{name} is not a state"
        raise GraphReflyValueError(msg)
    return found


def _ended(dep: Any, kind: str) -> bool:
    terminal = dep.terminal
    return terminal is not None and terminal[0] == kind


# ---- pause (R-pause@2) ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PauseControl:
    """A lock state and the handle that changes it: each pause or resume is a set with a
    function, so the lock state is the only copy of the locks."""

    locks: State[Any]

    def pause(self, lock: str | None = None) -> str:
        """Take ``lock`` (a fresh one if none is given) and return it."""

        taken = lock if lock is not None else f"{self.locks.name}#{uuid4()}"

        def add(held: object) -> object:
            current = held if isinstance(held, list) else []
            return held if taken in current else [*current, taken]

        self.locks.set(add)
        return taken

    def resume(self, lock: str) -> None:
        """Release ``lock``; releasing one not held writes nothing."""

        def remove(held: object) -> object:
            current = held if isinstance(held, list) else []
            return [item for item in current if item != lock] if lock in current else held

        self.locks.set(remove)


@dataclass(frozen=True, slots=True)
class Pausable:
    """A pausable node and the control of its lock state."""

    node: Node[Any]
    control: PauseControl

    @property
    def locks(self) -> State[Any]:
        """The lock state: a list of the locks held."""

        return self.control.locks

    def pause(self, lock: str | None = None) -> str:
        """Take a lock; see :meth:`PauseControl.pause`."""

        return self.control.pause(lock)

    def resume(self, lock: str) -> None:
        """Release a lock; see :meth:`PauseControl.resume`."""

        self.control.resume(lock)


def _paused(control: Any) -> bool:
    # Only a list holds locks (O-pause, R-pause; the user's word on graphrefly:B147).
    return bool(control.has and isinstance(control.value, list) and control.value)


def _pausable_run(ctx: Ctx) -> None:
    source, control = ctx.deps
    held: list[list[object]] = list(ctx.state) if isinstance(ctx.state, list) else []
    if source.invalidated:
        held = []
        ctx.down([(_k.INVALIDATE,)])
    if ctx._ctx.seed is not None and not source.has:
        held = []  # restored onto an input that holds nothing: nothing held is current
    if _ended(control, _k.ERROR) and not _ended(source, _k.ERROR):
        ctx.state = []
        ctx.down([control.terminal])  # type: ignore[list-item]
        return
    held = [*held, *(wave for wave in source.waves if wave)]
    end = source.terminal
    if _paused(control):
        ctx.state = [] if end else held
        if end:
            ctx.down([end])
        return
    ctx.state = []
    for index, wave in enumerate(held):
        array: list[Any] = [(_k.DATA, value) for value in wave]
        if end and index == len(held) - 1:
            array.append(end)
        ctx.down(array)
    if end and not held:
        ctx.down([end])


_PAUSE_POLICIES: Mapping[str, Any] = {
    "complete": "manual",
    "error": "manual",
    "invalidate": "manual",
}


def pause_control(graph: Graph, name: str) -> PauseControl:
    """The lock state ``<name>/locks`` and its handle: made if absent, found after a
    restore. Several pausables given one control are released by one resume, in one wave."""

    locks_name = f"{name}/locks"
    found = graph.find(locks_name)
    if found is None:
        found = graph.state([], name=locks_name)
    if not isinstance(found, State):
        msg = f"{locks_name} is not a state"
        raise GraphReflyValueError(msg)
    return PauseControl(found)


def pausable(
    graph: Graph,
    source: Node[Any],
    name: str | None = None,
    control: PauseControl | None = None,
) -> Pausable:
    """A node after ``source`` that holds what arrives while any lock is held and sends it,
    each array as it arrived, when the last lock is released (R-pause@2)."""

    prefix = graph._module_name(name, "pausable")
    control = control if control is not None else pause_control(graph, prefix)
    if source is control.locks:
        msg = f"pausable {prefix}: its input and its lock state are distinct nodes"
        raise GraphReflyValueError(msg)
    node = graph.node(
        [source, control.locks],
        _pausable_run,
        prefix,
        recipe=Recipe("pause.pausable"),
        **_PAUSE_POLICIES,
    )
    return Pausable(node, control)


def pausable_of(graph: Graph, name: str, control: PauseControl | None = None) -> Pausable:
    """The handle of the pausable ``name``, after a restore: its control is the lock state
    the pausable depends on, so the handle changes the locks that pause it."""

    node = _node(graph, name)
    if control is None:
        definition = graph.definition(node)
        deps = definition.deps
        locks = deps[1] if len(deps) == 2 else None
        if (
            definition.callback is not _pausable_run
            or not isinstance(locks, State)
            or deps[0] is locks
        ):
            msg = f"{name} is not a pausable: its second input is not a lock state"
            raise GraphReflyValueError(msg)
        control = PauseControl(locks)
    return Pausable(node, control)


# ---- history (R-history@1) ------------------------------------------------------------------


def _history_run(n: int) -> NodeCallback:
    def run(ctx: Ctx) -> None:
        wave = [values for values in ctx.deps[0].waves if values]
        if not wave:
            return
        earlier = ctx.state if isinstance(ctx.state, list) else []
        kept = [*earlier, wave][-n:]
        ctx.state = kept
        ctx.down([(_k.DATA, kept)])

    return run


def history(graph: Graph, source: Node[Any], n: int, name: str | None = None) -> Node[Any]:
    """A node whose value is the list of the last ``n`` waves in which ``source`` sent DATA
    since it was activated, oldest first, each as its arrays of DATA payloads."""

    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        msg = "history: n must be a positive integer"
        raise GraphReflyValueError(msg)
    prefix = graph._module_name(name, "history")
    return graph.node([source], _history_run(n), prefix, recipe=Recipe("history", {"n": n}))


# ---- demand (R-demand@1) ---------------------------------------------------------------------


type Serve = Callable[[Ctx, object], object]


class _HeldInput:
    """The input as a service sees it: the arrays held since the last service."""

    __slots__ = ("_dep", "_waves")

    def __init__(self, dep: Any, waves: list[list[object]]) -> None:
        self._dep = dep
        self._waves = waves

    @property
    def id(self) -> str:
        return str(self._dep.id)

    @property
    def waves(self) -> list[list[object]]:
        return self._waves

    @property
    def terminal(self) -> None:
        return None

    @property
    def has(self) -> bool:
        return bool(self._dep.has)

    @property
    def value(self) -> object:
        return self._dep.value

    @property
    def invalidated(self) -> bool:
        return False

    @property
    def replaced(self) -> bool:
        return False


class _ServiceCtx:
    """The holder's ctx as its service sees it: deps hold only the input, as held."""

    __slots__ = ("_ctx", "_deps")

    def __init__(self, ctx: Ctx, held: _HeldInput) -> None:
        self._ctx = ctx
        self._deps = (held,)

    @property
    def deps(self) -> tuple[_HeldInput, ...]:
        self._ctx.deps  # noqa: B018 - only during the holder's run
        return self._deps

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ctx, name)


def _holder_run(serve: Serve) -> NodeCallback:
    def run(ctx: Ctx) -> None:
        source, demand = ctx.deps
        state: dict[str, Any] = (
            ctx.state if isinstance(ctx.state, dict) else {"queue": [], "seen": 0}
        )
        queue: list[list[object]] = list(state["queue"])
        if source.invalidated:
            queue = []
            ctx.down([(_k.INVALIDATE,)])
        if _ended(source, _k.COMPLETE):
            ctx.state = {"queue": [], "seen": state["seen"]}
            ctx.down([(_k.COMPLETE,)])
            return
        queue = [*queue, *(wave for wave in source.waves if wave)]
        # An INVALIDATE of the demand state is no pull, and request numbers start again.
        seen = 0 if demand.invalidated else state["seen"]
        requests = [
            request
            for wave in demand.waves
            for request in wave
            if isinstance(request, dict) and request.get("seq", 0) > seen
        ]
        if not requests:
            ctx.state = {"queue": queue, "seen": seen}
            return
        request = requests[-1]
        ctx.state = {"queue": [], "seen": request["seq"]}
        serve(_ServiceCtx(ctx, _HeldInput(source, queue)), request.get("params"))  # type: ignore[arg-type]

    return run


def _holder_setup(ctx: Ctx) -> None:
    # At each activation a request already in the demand state is old (R-demand@1).
    demand = ctx.deps[1]
    state = ctx.state if isinstance(ctx.state, dict) else {"queue": [], "seen": 0}
    value = demand.value if demand.has else None
    ctx.state = {**state, "seen": value["seq"] if isinstance(value, dict) else 0}


@dataclass(frozen=True, slots=True)
class Pullable:
    """A demand holder, its demand state and its pull."""

    node: Node[Any]
    demand: State[Any]

    def pull(self, params: object = None) -> None:
        """Ask for one service with ``params``: a set of the demand state with a function."""

        def next_request(previous: object) -> object:
            seq = previous.get("seq", 0) if isinstance(previous, dict) else 0
            return {"seq": seq + 1, "params": params}

        self.demand.set(next_request)


def pullable(
    graph: Graph,
    source: Node[Any],
    serve: Serve,
    name: str | None = None,
    recipe: Recipe | None = None,
) -> Pullable:
    """A quiet holder after ``source``: it holds what arrives and, at each pull, runs
    ``serve(ctx, params)`` once on what it held (R-demand@1). Given a ``recipe`` that builds
    ``serve``, the holder can be restored."""

    prefix = graph._module_name(name, "pullable")
    demand = graph.state(name=f"{prefix}/demand")
    node = graph.node(
        [source, demand],
        _holder_run(serve),
        prefix,
        quiet=True,
        complete="manual",
        invalidate="manual",
        setup=_holder_setup,
        recipe=None
        if recipe is None
        else Recipe("demand.holder", {"serve": {"ref": recipe.ref, "config": recipe.config}}),
    )
    return Pullable(node, demand)


def pullable_of(graph: Graph, name: str) -> Pullable:
    """The handle of the holder ``name``, after a restore."""

    return Pullable(_node(graph, name), _state(graph, f"{name}/demand"))


# ---- restart (R-restart@3) --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Whether and after what delay an ERROR is retried, within one round: attempt n's
    failure is retried after ``initial_ms * factor ** (n - 1)`` ms, at most ``max_ms``, while
    fewer than ``max_attempts`` attempts were made."""

    max_attempts: int = 1
    initial_ms: float = 0
    factor: float = 1
    max_ms: float | None = None

    def __post_init__(self) -> None:
        if isinstance(self.max_attempts, bool) or not isinstance(self.max_attempts, int):
            msg = "RetryPolicy: max_attempts must be a positive integer"
            raise GraphReflyValueError(msg)
        if self.max_attempts < 1:
            msg = "RetryPolicy: max_attempts must be a positive integer"
            raise GraphReflyValueError(msg)
        if not _finite(self.initial_ms) or self.initial_ms < 0:
            msg = "RetryPolicy: initial_ms must be a finite number >= 0"
            raise GraphReflyValueError(msg)
        if not _finite(self.factor) or self.factor < 1:
            msg = "RetryPolicy: factor must be a finite number >= 1"
            raise GraphReflyValueError(msg)
        if self.max_ms is not None and (not _finite(self.max_ms) or self.max_ms < 0):
            msg = "RetryPolicy: max_ms must be a finite number >= 0"
            raise GraphReflyValueError(msg)

    def delay_after(self, failed_attempt: int) -> float | None:
        """The delay before the next attempt after attempt ``failed_attempt`` failed, or
        ``None`` when no attempt is left."""

        if failed_attempt < 1 or failed_attempt >= self.max_attempts:
            return None
        if self.initial_ms == 0:
            return 0.0
        try:
            delay = float(self.initial_ms * self.factor ** (failed_attempt - 1))
        except OverflowError:
            delay = float("inf")  # capped below where a maximum is given
        return delay if self.max_ms is None else min(delay, self.max_ms)

    @property
    def waits(self) -> bool:
        """Whether a retry can wait, so that the graph needs a clock."""

        return self.max_attempts > 1 and self.initial_ms > 0

    def to_json(self) -> dict[str, object]:
        """The policy as a recipe configuration."""

        out: dict[str, object] = {
            "max_attempts": self.max_attempts,
            "initial_ms": self.initial_ms,
            "factor": self.factor,
        }
        if self.max_ms is not None:
            out["max_ms"] = self.max_ms
        return out


def _finite(value: object) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and value == value
        and abs(value) != float("inf")
    )


def _nothing() -> None:
    return None


@dataclass(slots=True)
class _Wait:
    """A retry's delay under way: its timer's cancel, and the removal of the abort listener
    that cancels it."""

    cancel: Callable[[], object]
    forget: Callable[[], object] = _nothing


def _owner(
    graph: Graph, name: str, deps: Sequence[str], rounds: int, retry: RetryPolicy
) -> tuple[NodeCallback, SetupCallback]:
    """The restart owner's function and setup."""

    kernel = graph._kernel
    inner_id = f"{name}/inner"
    restart_id = f"{name}/restart"
    clock = graph._clock
    if retry.waits and clock is None:
        msg = f"restartable {name}: a retry that waits needs a graph with a clock"
        raise GraphReflyValueError(msg)

    def no_attempt_left() -> bool:
        # Every dependency held for the inner has ended, or one has ended with ERROR: no
        # attempt is made, whatever the inner's terminal policies (R-restart@3).
        ends = [kernel.get(dep).ended for dep in deps]
        return (bool(ends) and all(e is not None for e in ends)) or any(
            e is not None and e[0] == _k.ERROR for e in ends
        )

    def renew() -> None:
        definition = kernel.definition(inner_id)
        kernel.replace(
            inner_id,
            list(definition.deps),
            definition.fn,  # type: ignore[arg-type]
            setup=definition.setup,
            recipe=definition.recipe,
            refusal=definition.refusal,  # the new instance is built as the one before it
        )

    # The delay that waits in each lifetime. A lifetime has at most one: it is dropped when
    # another attempt replaces it, when its timer fires and when the lifetime closes.
    waits: dict[_k.Signal, _Wait] = {}

    def drop_wait(signal: _k.Signal) -> None:
        wait = waits.pop(signal, None)
        if wait is not None:
            wait.cancel()
            wait.forget()

    def schedule(ctx: Ctx, st: dict[str, Any], delay: float, end: object) -> None:
        signal = ctx.signal
        attempt = st["attempt"]
        # Another attempt drops the delay of the one before it, which could not start any more.
        drop_wait(signal)

        def replace() -> None:
            if signal.aborted or st["attempt"] != attempt:
                return
            st["waiting"] = False
            if no_attempt_left():
                if end is not None:
                    ctx.down([end])  # type: ignore[list-item]
                return
            renew()

        if delay > 0:
            assert clock is not None
            st["waiting"] = True

            def fired() -> None:
                if waits.get(signal) is wait:  # the timer is spent: only its listener is left
                    del waits[signal]
                    wait.forget()
                replace()

            wait = _Wait(clock.schedule(delay, fired))
            waits[signal] = wait
            wait.forget = signal.on_abort(lambda: drop_wait(signal))
        else:
            replace()

    def run(ctx: Ctx) -> None:
        by_id = {dep.id: dep for dep in ctx.deps}
        inner, request = by_id[inner_id], by_id[restart_id]
        requested = request.value if request.has else 0
        st: dict[str, Any] = ctx.state  # type: ignore[assignment]
        if request.invalidated:
            st["seen"] = 0  # an INVALIDATE of the restart state is no request
        ended = inner.terminal is not None or kernel.get(inner_id).ended is not None
        if inner.invalidated or (
            ended and any(dep.invalidated for dep in ctx.deps if dep.id in deps)
        ):
            ctx.down([(_k.INVALIDATE,)])
        for wave in inner.waves:
            if wave:
                ctx.down([(_k.DATA, value) for value in wave])
        end = inner.terminal
        delay: float = 0
        restartable = not no_attempt_left()
        again = restartable and requested != st["seen"]
        st["seen"] = requested
        if (
            restartable
            and not again
            and end is not None
            and end[0] == _k.COMPLETE
            and st["round"] < rounds
        ):
            st["round"] += 1
            st["failures"] = 0
            again = True
        if restartable and not again and end is not None and end[0] == _k.ERROR:
            wait = retry.delay_after(st["failures"] + 1)
            if wait is not None:
                st["failures"] += 1
                delay = wait
                again = True
        if not again:
            if end is not None:
                ctx.down([end])
            return
        st["attempt"] += 1
        schedule(ctx, st, delay, end)

    def setup(ctx: Ctx) -> Callable[[], None]:
        request = next(dep for dep in ctx.deps if dep.id == restart_id)
        earlier = ctx.state if isinstance(ctx.state, dict) else {}
        st = {"round": 1, "failures": 0, "attempt": 0, "waiting": False, **earlier}
        st["seen"] = request.value if request.has else 0
        ctx.state = st
        if st["waiting"]:
            # Restored while a retry waited: its delay starts again in full (R-restart@3).
            delay = retry.delay_after(st["failures"]) or 0
            schedule(ctx, st, delay, kernel.get(inner_id).ended)

        def cleanup() -> None:
            if kernel.get(name).ended is None and kernel.get(inner_id).ended is not None:
                renew()

        return cleanup

    return run, setup


@dataclass(frozen=True, slots=True)
class Restartable:
    """A restart owner, its inner node and its restart state."""

    node: Node[Any]
    inner: Node[Any]
    restart_state: State[Any]

    def restart(self) -> None:
        """Ask for a new attempt: a set of the restart state with a function."""

        self.restart_state.set(lambda n: (n if isinstance(n, int) else 0) + 1)


def restartable(
    graph: Graph,
    deps: Iterable[Node[Any]],
    fn: NodeCallback,
    name: str | None = None,
    setup: SetupCallback | None = None,
    recipe: Recipe | None = None,
    rounds: int = 1,
    retry: RetryPolicy | None = None,
) -> Restartable:
    """An owner that faces downstream for good, with ``fn`` as an inner at ``<name>/inner``
    that may end and start again (R-restart@3). Given a ``recipe`` that builds the inner,
    owner and inner can be restored."""

    policy = retry if retry is not None else RetryPolicy()
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        msg = "restartable: rounds must be a positive integer"
        raise GraphReflyValueError(msg)
    dep_list = list(deps)
    prefix = graph._module_name(name, "restartable")
    dep_ids = [graph._node_id(dep) for dep in dep_list]
    run, owner_setup = _owner(graph, prefix, dep_ids, rounds, policy)
    restart_state = graph.state(name=f"{prefix}/restart")
    inner = graph.node(dep_list, fn, f"{prefix}/inner", setup=setup, recipe=recipe)
    node = graph.node(
        [*dep_list, inner, restart_state],
        run,
        prefix,
        setup=owner_setup,
        recipe=None
        if recipe is None
        else Recipe(
            "restart.owner",
            {"deps": dep_ids, "rounds": rounds, "retry": policy.to_json()},
        ),
        **_PAUSE_POLICIES,
    )
    return Restartable(node, inner, restart_state)


def restartable_of(graph: Graph, name: str) -> Restartable:
    """The handle of the restart owner ``name``, after a restore."""

    return Restartable(
        _node(graph, name), _node(graph, f"{name}/inner"), _state(graph, f"{name}/restart")
    )


# ---- restore -----------------------------------------------------------------------------------


def _is_state(at: RecipeContext, name: str) -> bool:
    # A dependency is built before the node over it, so a plain state is already there.
    return any(node.id == name and node.kind == "state" for node in at.graph._kernel.describe())


def _restore_pausable(_config: Any, at: RecipeContext) -> NodeCallback:
    # Its second dependency is a plain state (R-pause@2).
    if not _is_state(at, at.deps[1]):
        _refuse_unbuilt()
    return _pausable_run


def _restore_owner(config: Any, at: RecipeContext) -> tuple[NodeCallback, SetupCallback]:
    # Built over its own dependencies, then its inner, a computed node each restart replaces,
    # and its restart state, a plain state (R-checkpoint@4, R-restart@3).
    inner, restart = f"{at.name}/inner", f"{at.name}/restart"
    built_over = (*config["deps"], inner, restart)
    if at.deps != built_over or _is_state(at, inner) or not _is_state(at, restart):
        _refuse_unbuilt()
    retry = RetryPolicy(**config["retry"])
    return _owner(at.graph, at.name, list(config["deps"]), config["rounds"], retry)


def _restore_holder(config: Any, at: RecipeContext) -> tuple[NodeCallback, SetupCallback]:
    # Built over its input and its own demand state, a plain state (R-checkpoint@4).
    if (
        len(at.deps) != 2
        or at.deps[1] != f"{at.name}/demand"
        or at.deps[0] == at.deps[1]
        or not _is_state(at, at.deps[1])
    ):
        _refuse_unbuilt()
    serve, _setup = at.make(config["serve"]["ref"], config["serve"]["config"], at.name)
    return _holder_run(serve), _holder_setup  # type: ignore[arg-type]


#: Every module recipe reference with its factory, for ``restore_graph``'s registry.
MODULE_RECIPES: Mapping[str, Any] = {
    "pause.pausable": _over(2, _restore_pausable),
    "history": _over(1, lambda config, _at: _history_run(config["n"])),
    "demand.holder": _restore_holder,
    "restart.owner": _restore_owner,
}


__all__ = [
    "MODULE_RECIPES",
    "PauseControl",
    "Pausable",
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
]
