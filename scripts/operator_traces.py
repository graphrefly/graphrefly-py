"""Run the root's canonical operator traces against this package and write its report.

Written from graphrefly operators/README.md, "Running the traces in a package" (graphrefly:B150),
and nothing else of the root's runner. Run with

    PYTHONPATH=src uv run python scripts/operator_traces.py ../graphrefly

which reads ../graphrefly/operators/traces.jsonl and writes
qualification/operator-traces/report.json. The report has one result for each trace that was not
succeeded: pass, fail, or not run with one of the README's three reasons.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from graphrefly import SENTINEL, Graph, Node, Recipe, RecipeContext, State, restore_graph

# ---- what each node takes (the README's table) ----------------------------------------------

PLAIN_CALLBACKS = {
    "double",
    "even",
    "small",
    "sum",
    "append",
    "atMost",
    "always",
    "tuple",
    "record",
}
# The options a node takes beside each kind of callback.
PLAIN_OPTIONS = {"into", "invalidates", "returns", "throwsOn", "nothingOn"}
FOLLOW_PROJECT_OPTIONS = {"throwsOn", "into", "returnsOn"}
FOLLOW_HANDLER_OPTIONS = {"into", "throwsOn", "returnsOn"}
JOB_OPTIONS = {"into", "aborts", "throwsOn"}


@dataclass(frozen=True)
class OpSpec:
    """One row of the README's table: how many dependencies and which args."""

    min_deps: int
    max_deps: int | None
    required: frozenset[str] = frozenset()
    optional: frozenset[str] = frozenset()
    # The callback arg, its allowed names, and the options it brings.
    callback: tuple[str, frozenset[str], frozenset[str]] | None = None


def _spec(
    deps: tuple[int, int | None],
    required: set[str] | None = None,
    optional: set[str] | None = None,
    callback: tuple[str, set[str], set[str]] | None = None,
) -> OpSpec:
    cb = None if callback is None else (callback[0], frozenset(callback[1]), frozenset(callback[2]))
    return OpSpec(deps[0], deps[1], frozenset(required or ()), frozenset(optional or ()), cb)


ONE = (1, 1)
TWO = (2, 2)
SOME = (1, None)
PLAIN_F = ("f", PLAIN_CALLBACKS, PLAIN_OPTIONS)
PLAIN_P = ("p", PLAIN_CALLBACKS, PLAIN_OPTIONS)
PLAIN_EQUAL = ("equal", PLAIN_CALLBACKS, PLAIN_OPTIONS)
PROJECT = ("project", {"follow"}, FOLLOW_PROJECT_OPTIONS)

OPERATORS: dict[str, OpSpec] = {
    "map": _spec(ONE, {"f"}, callback=PLAIN_F),
    "tap": _spec(ONE, {"f"}, callback=PLAIN_F),
    "filter": _spec(ONE, {"p"}, callback=PLAIN_P),
    "takeWhile": _spec(ONE, {"p"}, callback=PLAIN_P),
    "first": _spec(ONE, optional={"p"}, callback=PLAIN_P),
    "last": _spec(ONE, optional={"p"}, callback=PLAIN_P),
    "distinctUntilChanged": _spec(ONE, optional={"equal"}, callback=PLAIN_EQUAL),
    "scan": _spec(ONE, {"f", "seed"}, callback=PLAIN_F),
    "reduce": _spec(ONE, {"f", "seed"}, callback=PLAIN_F),
    "pairwise": _spec(ONE),
    "take": _spec(ONE, {"n"}),
    "skip": _spec(ONE, {"n"}),
    "bufferCount": _spec(ONE, {"n"}),
    "sample": _spec(TWO),
    "takeUntil": _spec(TWO),
    "buffer": _spec(TWO),
    "valve": _spec(TWO),
    "pause": _spec(TWO),
    "withLatestFrom": _spec((2, None)),
    "merge": _spec(SOME),
    "zip": _spec(SOME),
    "concat": _spec(SOME),
    "race": _spec(SOME),
    "derived": _spec(SOME, {"f"}, callback=PLAIN_F),
    "switchMap": _spec(ONE, {"project"}, callback=PROJECT),
    "concatMap": _spec(ONE, {"project"}, callback=PROJECT),
    "exhaustMap": _spec(ONE, {"project"}, callback=PROJECT),
    "mergeMap": _spec(ONE, {"project"}, {"capacity"}, callback=PROJECT),
    "debounce": _spec(ONE, {"ms"}),
    "throttle": _spec(ONE, {"ms"}),
    "auditTime": _spec(ONE, {"ms"}),
    "delay": _spec(ONE, {"ms"}),
    "bufferTime": _spec(ONE, {"ms"}),
    "timeout": _spec(ONE, {"ms"}),
    "latestAsync": _spec(ONE, {"f"}, callback=("f", {"job"}, JOB_OPTIONS)),
    "catchError": _spec(
        ONE, {"handler", "to"}, callback=("handler", {"follow"}, FOLLOW_HANDLER_OPTIONS)
    ),
    "retry": _spec(SOME, {"of"}, {"maxAttempts", "initialMs", "factor", "maxMs"}),
    "repeat": _spec(SOME, {"of"}, {"rounds", "retry"}),
}
HELPERS: dict[str, OpSpec] = {
    "arrays": _spec(ONE),
    "empty": _spec((0, 0)),
    "once": _spec((0, 0), {"value"}),
}
# Operators of the set that build one node, and so may be the inner of a retry or a repeat.
SINGLE_NODE = set(OPERATORS) - {"retry", "repeat"}
NODE_KEYS = {"id", "state", "op", "deps", "args"}
NOT_IN_BATCH = {"advance", "restore", "resolve", "reject"}
STEP_ARITY = {
    "subscribe": 3,
    "unsubscribe": 3,
    "set": 3,
    "invalidate": 2,
    "complete": 2,
    "error": 3,
    "batch": 2,
    "restore": 1,
    "replace": 3,
    "advance": 2,
    "resolve": 4,
    "reject": 4,
}

# What this package ships, under the contracts' names. derived is Graph.derived.
SHIPPED = {"derived"}
# Operators of this package that have a contract's name and are not the contract's.
NOT_THE_CONTRACTS: list[str] = []


class Refused(Exception):
    """The runner cannot take the trace as written; a refused trace is no pass."""


class NotRun(Exception):
    """The trace is not run, for one of the README's three reasons."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


class TraceError(Exception):
    """The error a callback made to throw throws: the runner's own."""


# ---- checking a trace as written --------------------------------------------------------------


def check_trace(trace: dict[str, Any]) -> None:
    """Refuse what the README says a runner refuses, before anything is built."""

    nodes: dict[str, dict[str, Any]] = {}
    for node in trace["nodes"]:
        extra = set(node) - NODE_KEYS
        if extra:
            raise Refused(f"node {node.get('id')} has keys {sorted(extra)}")
        if "state" in node:
            if not isinstance(node["state"], list) or len(node["state"]) > 1:
                raise Refused(f"state {node['id']} must be [] or [value]")
        else:
            _check_operator_node(node["id"], node["op"], node.get("deps", []), node.get("args", {}))
        nodes[node["id"]] = node
    subscribed: set[tuple[str, str]] = set()
    # Whether a resolve or reject names a started, unsettled job is checked when it runs.
    for step in trace["steps"]:
        _check_step(step, nodes, subscribed, in_batch=False)


def _check_operator_node(node_id: str, op: str, deps: list[str], args: dict[str, Any]) -> None:
    spec = OPERATORS.get(op) or HELPERS.get(op)
    if spec is None:
        raise Refused(f"node {node_id}: unknown op {op}")
    if len(deps) < spec.min_deps or (spec.max_deps is not None and len(deps) > spec.max_deps):
        raise Refused(f"node {node_id}: {op} does not take {len(deps)} dependencies")
    allowed = set(spec.required | spec.optional)
    callback_options: frozenset[str] = frozenset()
    if spec.callback is not None:
        name_key, names, callback_options = spec.callback
        if name_key in args and args[name_key] not in names:
            raise Refused(f"node {node_id}: unknown callback {args[name_key]} for {name_key}")
        if name_key in args:
            allowed |= callback_options
    missing = spec.required - set(args)
    if missing:
        raise Refused(f"node {node_id}: {op} lacks {sorted(missing)}")
    extra = set(args) - allowed
    if extra:
        raise Refused(f"node {node_id}: {op} does not take {sorted(extra)}")
    if op in ("retry", "repeat"):
        inner = args["of"]
        if not isinstance(inner, dict) or set(inner) - {"op", "args"}:
            raise Refused(f"node {node_id}: of holds keys other than op and args")
        if inner.get("op") not in SINGLE_NODE:
            raise Refused(f"node {node_id}: inner {inner.get('op')} is not one node of the set")
        _check_operator_node(f"{node_id}/inner", inner["op"], deps, inner.get("args", {}))
        if op == "repeat" and "retry" in args and not isinstance(args["retry"], dict):
            raise Refused(f"node {node_id}: retry is not a policy")


def _check_step(
    step: list[Any],
    nodes: dict[str, dict[str, Any]],
    subscribed: set[tuple[str, str]],
    *,
    in_batch: bool,
) -> None:
    kind = step[0]
    if kind not in STEP_ARITY:
        raise Refused(f"unknown step {kind}")
    if len(step) != STEP_ARITY[kind]:
        raise Refused(f"step {kind} has {len(step) - 1} arguments")
    if in_batch and kind in NOT_IN_BATCH:
        raise Refused(f"a batch holds {kind}")
    if kind in ("subscribe", "unsubscribe"):
        _, sink, node = step
        if node not in nodes and not _is_inner(node, nodes):
            raise Refused(f"{kind} of unknown node {node}")
        if kind == "subscribe":
            subscribed.add((sink, node))
        elif (sink, node) not in subscribed:
            raise Refused(f"unsubscribe of {sink} from {node}, which the trace did not subscribe")
    elif kind in ("set", "invalidate", "complete", "error"):
        target = nodes.get(step[1])
        if target is None or "state" not in target:
            raise Refused(f"{kind} of {step[1]}, which is not a state")
    elif kind == "batch":
        for inner in step[1]:
            _check_step(inner, nodes, subscribed, in_batch=True)
    elif kind == "replace":
        target = nodes.get(step[1])
        if target is None or target.get("op") not in OPERATORS:
            raise Refused(f"replace of {step[1]}, which is not an operator node of the trace")
        for dep in step[2]:
            if dep not in nodes:
                raise Refused(f"replace of {step[1]} over unknown node {dep}")
    elif kind == "advance":
        if not isinstance(step[1], int) or isinstance(step[1], bool) or step[1] <= 0:
            raise Refused(f"advance by {step[1]}, which is not a positive integer")
    elif kind in ("resolve", "reject"):
        target = nodes.get(step[1])
        is_inner = _is_inner(step[1], nodes)
        if (target is None or target.get("op") != "latestAsync") and not is_inner:
            raise Refused(f"{kind} for {step[1]}, which is not a latestAsync")


def _is_inner(node_id: str, nodes: dict[str, dict[str, Any]]) -> bool:
    owner, _, rest = node_id.rpartition("/")
    return rest == "inner" and nodes.get(owner, {}).get("op") in ("retry", "repeat")


def operators_of(trace: dict[str, Any]) -> set[str]:
    ops: set[str] = set()
    for node in trace["nodes"]:
        op = node.get("op")
        if op in OPERATORS:
            ops.add(op)
            inner = node.get("args", {}).get("of")
            if isinstance(inner, dict) and inner.get("op") in OPERATORS:
                ops.add(inner["op"])
    return ops


# ---- the named callbacks -----------------------------------------------------------------------


class _Record:
    """The value `record` returns: one the operator must not read."""

    def __repr__(self) -> str:
        return "record"


def _plain(name: str) -> Callable[..., Any]:
    if name == "double":
        return lambda v: v * 2
    if name == "even":
        return lambda v: v % 2 == 0
    if name == "small":
        return lambda v: v < 3
    if name == "sum":
        return lambda acc, v: acc + v
    if name == "append":
        return lambda acc, v: [*acc, v]
    if name == "atMost":
        return lambda previous, current: current <= previous
    if name == "always":
        return lambda _a, _b: True
    if name == "tuple":
        return lambda *values: list(values)
    if name == "record":
        return lambda *_values: _Record()
    raise Refused(f"unknown callback {name}")


def _given(op: str, values: tuple[Any, ...]) -> Any:
    """The value a call is 'given': the incoming one, or for derived its last dependency's."""

    return values[-1]


def plain_callback(
    op: str, args: dict[str, Any], graph_of: Callable[[], Graph]
) -> Callable[..., Any]:
    """A plain callback with the options the trace gives it beside its name."""

    fn = _plain(next(args[key] for key in ("f", "p", "equal") if key in args))
    if "nothingOn" in args and op == "derived":
        # The trace gives the operator what Python's derived does not take: a fail.
        raise AssertionError("Python's derived cannot return no value (nothingOn)")

    def call(*values: Any) -> Any:
        given = _given(op, values)
        if "throwsOn" in args and json_equal(given, args["throwsOn"]):
            raise TraceError(f"throwsOn {args['throwsOn']}")
        graph = graph_of()
        if "into" in args:
            target = graph.find(args["into"])
            assert isinstance(target, State)
            target.set(given)
        if "invalidates" in args:
            target = graph.find(args["invalidates"])
            assert isinstance(target, State)
            target.invalidate()
        result = fn(*values)
        if "returns" in args:
            result = args["returns"]
        return result

    return call


# ---- building a trace's graph ------------------------------------------------------------------


RECIPE_REF = "trace"


def build_node(graph: Graph, node: dict[str, Any], graph_of: Callable[[], Graph]) -> None:
    """Build one node of the trace on ``graph`` under its id, with a recipe for restore."""

    node_id = node["id"]
    if "state" in node:
        if node["state"]:
            graph.state(node["state"][0], name=node_id)
        else:
            graph.state(name=node_id)
        return
    op, args = node["op"], node.get("args", {})
    deps = [_find(graph, dep) for dep in node.get("deps", [])]
    recipe = Recipe(RECIPE_REF, {"op": op, "args": args})
    if op == "derived":
        graph.derived(deps, plain_callback(op, args, graph_of), node_id, recipe=recipe)
    elif op in HELPERS:
        graph.node(deps, helper(op, args), node_id, recipe=recipe)
    else:  # pragma: no cover - only shipped operators are built
        raise NotRun("not shipped", op)


def helper(op: str, args: dict[str, Any]) -> Callable[[Any], None]:
    """The three node kinds that only shape a trace's input."""

    if op == "empty":
        return lambda ctx: ctx.down([("COMPLETE",)])
    if op == "once":
        return lambda ctx: ctx.down([("DATA", args["value"])])

    def arrays(ctx: Any) -> None:
        dep = ctx.deps[0]
        sent = [value for wave in dep.waves for value in wave]
        if not sent and not ctx.has_state and dep.has:
            sent = [dep.value]
        ctx.state = True
        for value in sent:
            for element in value:
                ctx.down(_array_of(element))

    return arrays


def _array_of(element: Any) -> list[tuple[Any, ...]]:
    if isinstance(element, list):
        return [("DATA", value) for value in element]
    if element == "INVALIDATE":
        return [("INVALIDATE",)]
    if element == "COMPLETE":
        return [("COMPLETE",)]
    if isinstance(element, dict) and set(element) == {"error"}:
        return [("ERROR", element["error"])]
    raise Refused(f"arrays element {element!r}")


def _find(graph: Graph, node_id: str) -> Node[Any]:
    found = graph.find(node_id)
    if found is None:
        raise Refused(f"no node {node_id}")
    return found


def registry(graph_of: Callable[[], Graph]) -> dict[str, Any]:
    """The restore registry: every callback and helper built again from its name and options."""

    def factory(config: dict[str, Any], _ctx: RecipeContext) -> Any:
        op, args = config["op"], config["args"]
        if op == "derived":
            return plain_callback(op, args, graph_of)
        if op in HELPERS:
            return helper(op, args)
        raise NotRun("not shipped", op)

    return {RECIPE_REF: factory}


# ---- running a trace -----------------------------------------------------------------------------


@dataclass
class Clock:
    """The runner's clock: no time passes but by an advance step."""

    now: int = 0
    timers: list[tuple[int, int, Callable[[], None]]] = field(default_factory=list)
    _seq: int = 0

    def call_at(self, due: int, fn: Callable[[], None]) -> None:
        self._seq += 1
        self.timers.append((due, self._seq, fn))

    def advance(self, ms: int) -> None:
        end = self.now + ms
        while True:
            due = [t for t in self.timers if t[0] <= end]
            if not due:
                break
            timer = min(due)
            self.timers.remove(timer)
            self.now = timer[0]
            timer[2]()
        self.now = end


@dataclass
class Run:
    trace: dict[str, Any]
    graph: Graph
    epoch: int = 0
    log: list[tuple[str, str, list[Any]]] = field(default_factory=list)
    subscriptions: dict[tuple[str, str], Any] = field(default_factory=dict)
    clock: Clock = field(default_factory=Clock)

    def sink(self, sink: str, node: str) -> Callable[[tuple[Any, ...]], None]:
        epoch = self.epoch

        def receive(array: tuple[Any, ...]) -> None:
            if epoch == self.epoch:  # nothing a left-behind graph sends is compared
                self.log.append((sink, node, [_message(m) for m in array]))

        return receive


def _message(message: tuple[Any, ...]) -> list[Any]:
    return [message[0], *message[1:]]


def run_trace(trace: dict[str, Any]) -> None:
    """Run one trace; raise AssertionError on a mismatch, Refused or NotRun as named."""

    check_trace(trace)
    missing = operators_of(trace) - SHIPPED
    if missing:
        raise NotRun("not shipped", ", ".join(sorted(missing)))
    holder: dict[str, Graph] = {}

    def graph_of() -> Graph:
        return holder["graph"]

    holder["graph"] = Graph()
    run = Run(trace, holder["graph"])
    for node in trace["nodes"]:
        build_node(run.graph, node, graph_of)
    for index, (step, expected) in enumerate(zip(trace["steps"], trace["expect"], strict=True)):
        run.log = []
        try:
            _apply(run, step, holder, graph_of)
        except (Refused, NotRun):
            raise
        except Exception as error:  # a request refused to the caller is a fail
            raise AssertionError(f"step {index} {step[0]} was refused: {error!r}") from error
        compare(index, expected, run.log, trace["detail"])
    # Nothing arrives after the last step as far as Python can see: every request is
    # synchronous, and no timer fires without an advance step. A trace says nothing of timers
    # still running after its last step.


def _apply(run: Run, step: list[Any], holder: dict[str, Graph], graph_of: Any) -> None:
    kind = step[0]
    graph = run.graph
    if kind == "subscribe":
        _, sink, node_id = step
        run.subscriptions[(sink, node_id)] = _find(graph, node_id).subscribe(
            run.sink(sink, node_id)
        )
    elif kind == "unsubscribe":
        subscription = run.subscriptions.pop((step[1], step[2]), None)
        if subscription is None:
            raise Refused(f"unsubscribe of {step[1]} from {step[2]} on this graph")
        subscription()
    elif kind == "set":
        _state(graph, step[1]).set(step[2])
    elif kind == "invalidate":
        _state(graph, step[1]).invalidate()
    elif kind == "complete":
        _state(graph, step[1]).complete()
    elif kind == "error":
        _state(graph, step[1]).error(step[2])
    elif kind == "batch":

        def body() -> None:
            for inner in step[1]:
                _apply(run, inner, holder, graph_of)

        graph.batch(body)
    elif kind == "restore":
        checkpoint = graph.checkpoint()
        restored = restore_graph(checkpoint, registry=registry(graph_of))
        run.epoch += 1
        run.subscriptions = {}
        run.graph = restored
        holder["graph"] = restored
        run.clock = Clock()  # the captured graph's timers are left behind
    elif kind == "advance":
        run.clock.advance(step[1])
    elif kind == "replace":
        raise NotRun("step", "no shipped operator is replaced through the public API")
    elif kind in ("resolve", "reject"):
        raise Refused(f"{kind}: no job of {step[1]} for {step[2]!r} was started")


def _state(graph: Graph, node_id: str) -> State[Any]:
    node = _find(graph, node_id)
    if not isinstance(node, State):
        raise Refused(f"{node_id} is not a state")
    return node


# ---- comparing ---------------------------------------------------------------------------------


def json_equal(expected: Any, actual: Any) -> bool:
    """Equal as JSON values: a bool is no number, and a list is compared item by item."""

    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(expected) is type(actual) and expected == actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return expected == actual
    if isinstance(expected, list) and isinstance(actual, (list, tuple)):
        return len(expected) == len(actual) and all(
            json_equal(e, a) for e, a in zip(expected, actual, strict=True)
        )
    if isinstance(expected, dict) and isinstance(actual, dict):
        return expected.keys() == actual.keys() and all(
            json_equal(expected[k], actual[k]) for k in expected
        )
    if expected is None or actual is None:
        return expected is None and actual is None
    if actual is SENTINEL:
        return False
    return type(expected) is type(actual) and bool(expected == actual)


def _message_matches(expected: list[Any], actual: list[Any]) -> bool:
    if expected == ["ERROR"] and actual and actual[0] == "ERROR":
        return True  # a payload-less ERROR matches any payload
    return json_equal(expected, actual)


def _array_matches(expected: list[Any], actual: list[Any]) -> bool:
    return len(expected) == len(actual) and all(
        _message_matches(e, a) for e, a in zip(expected, actual, strict=True)
    )


def _arrays_match(expected: list[Any], actual: list[Any]) -> bool:
    return len(expected) == len(actual) and all(
        _array_matches(e, a) for e, a in zip(expected, actual, strict=True)
    )


def _by_receiver(entries: list[Any]) -> dict[tuple[str, str], list[Any]]:
    grouped: dict[tuple[str, str], list[Any]] = {}
    for sink, node, messages in entries:
        grouped.setdefault((sink, node), []).append(messages)
    return grouped


def _occurrences(arrays: list[Any]) -> list[Any]:
    kept = {"DATA", "INVALIDATE", "COMPLETE", "ERROR"}
    return [m for array in arrays for m in array if m[0] in kept]


def compare(index: int, expected: list[Any], received: list[Any], detail: str) -> None:
    """Compare one step receiver by receiver; the order between receivers is not compared."""

    want, got = _by_receiver(expected), _by_receiver(received)
    if detail == "occurrences":
        want = {k: [_occurrences(v)] for k, v in want.items()}
        got = {k: [_occurrences(v)] for k, v in got.items() if _occurrences(v)}
    if want.keys() != got.keys():
        raise AssertionError(f"step {index}: receivers {sorted(want)} != {sorted(got)}: {received}")
    for key, arrays in want.items():
        if not _arrays_match(arrays, got[key]):
            raise AssertionError(f"step {index}: {key} expected {arrays}, got {got[key]}")


# ---- the report -------------------------------------------------------------------------------


def result_of(trace: dict[str, Any]) -> dict[str, Any]:
    try:
        run_trace(trace)
    except NotRun as not_run:
        return {
            "id": trace["id"],
            "result": "not run",
            "reason": not_run.reason,
            "detail": str(not_run),
        }
    except Refused as refused:
        return {"id": trace["id"], "result": "fail", "detail": f"refused: {refused}"}
    except AssertionError as failure:
        return {"id": trace["id"], "result": "fail", "detail": str(failure)}
    except Exception as error:  # the runner's own failure is a fail, named
        return {"id": trace["id"], "result": "fail", "detail": f"runner: {error!r}"}
    return {"id": trace["id"], "result": "pass"}


def refusals(traces: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Every trace the runner would refuse as written, shipped or not: findings for the root."""

    found = []
    for trace in traces:
        try:
            check_trace(trace)
        except Refused as refused:
            found.append({"id": trace["id"], "refused": str(refused)})
    return found


def _git(path: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def report(root: Path, source_revision: str | None = None) -> dict[str, Any]:
    ledger = root / "operators" / "traces.jsonl"
    raw = ledger.read_bytes()
    traces = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    live = [t for t in traces if "succeeded_by" not in t]
    results = [result_of(t) for t in live]
    counts: dict[str, int] = {}
    for r in results:
        key = r["result"] if r["result"] != "not run" else f"not run: {r['reason']}"
        counts[key] = counts.get(key, 0) + 1
    package = Path(__file__).resolve().parent.parent
    return {
        "package": "graphrefly-py",
        "root_commit": _git(root, "rev-parse", "HEAD"),
        "traces_sha256": hashlib.sha256(raw).hexdigest(),
        "source_revision": source_revision or _git(package, "rev-parse", "HEAD"),
        "operators_shipped": sorted(SHIPPED),
        "not_the_contracts": NOT_THE_CONTRACTS,
        "counts": dict(sorted(counts.items())),
        "refused_as_written": refusals(live),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="a checkout of the graphrefly root")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent.parent
        / "qualification"
        / "operator-traces"
        / "report.json",
    )
    parser.add_argument("--source-revision", help="the package revision the report names")
    options = parser.parse_args(argv)
    result = report(options.root, options.source_revision)
    options.out.parent.mkdir(parents=True, exist_ok=True)
    options.out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps(result["counts"]), f"refused as written: {len(result['refused_as_written'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
