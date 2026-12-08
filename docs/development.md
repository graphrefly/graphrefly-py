# Python development

Use [package metadata](../pyproject.toml) and [docs policy](docs.jsonl) for the
package/tooling contract. The package is pure Python (graphrefly:D800,
graphrefly-py:D6): no Rust toolchain or sibling checkout is needed. uv manages the
environment only; tests and type checks import the package from `src`, and scripts
run with `PYTHONPATH=src` (graphrefly-py:D13).

```sh
uv sync --group dev --group docs
uv run pytest
uv run ruff check .
uv run mypy src
uv run python scripts/check_api_docs.py
uv build
cd website
pnpm docs:gen:check
pnpm build
```

uv manages the environment only (`package = false`); tests import the package from
`src` through pytest's `pythonpath`. Scripts that import it run with
`PYTHONPATH=src`:

```sh
PYTHONPATH=src uv run python scripts/bench_kernel.py
PYTHONPATH=src uv run python scripts/diff_reference.py --count 3000
PYTHONPATH=src uv run python scripts/operator_traces.py ../graphrefly
```

`bench_kernel.py` measures time per node run on the root benchmark scenarios (a
reference, not a gate); `diff_reference.py` compares sink traces with the root
reference kernel on random graphs (needs `node`; reads the root checkout only).
`operator_traces.py` regenerates the operator trace report from a root checkout; it names
the root commit and this package's commit, so it refuses while either has uncommitted changes.

## Package layout

- `graphrefly._kernel` is the private pure-Python kernel for the rules active by
  graphrefly:D798, D799, D801 and D802 (graphrefly-py:D2). It is single-threaded,
  catches `Exception` only (but not `RecursionError` or `MemoryError`, which are
  fatal, graphrefly-py:D10), and has no awaitables. Delivery, activation and
  deactivation run on explicit stacks, not recursion, so a chain's length is not
  bounded by the Python recursion limit (`tests/kernel/test_kernel_depth.py`).
- `graphrefly._checkpoint` is capture and restore over the kernel (R-checkpoint).
- `graphrefly._wire` is the bridge module over the kernel (R-bridge): `bridge` (wire
  edge groups, gate, frame source and sink), `envelope` (numbered envelopes, acks,
  ack-timeout facts) and `protobuf` (the strict canonical codec, no dependency);
  `graphrefly._wire_facade` is its public facade (graphrefly-py:D8). The C-1a tests
  read the golden vectors from the sibling `graphrefly` checkout. CI checks out a pinned
  root revision and fails if those fixtures are missing; local runs may skip them.
  `wire_bridge.events` emits `{index, event}` with a monotonically increasing index.
  The core, events and ack driver use public retains until release/graph close, so
  removing external subscribers neither loses ingress commands nor resets sequence
  numbers. The status projection declares a JSON ledger dependency; its high water
  filters snapshot replay and its cumulative state catches up after inactivity
  (graphrefly-py:D19).
- `graphrefly._facade` is the public facade (graphrefly-py:D4); `graphrefly` exports it.
- `tests/kernel/` qualifies the kernel scenarios against `graphrefly._kernel`;
  the other tests cover the facade.

## Python facade boundary

- PyPI distribution/project name: `graphrefly`; import package/module name: `graphrefly`.
- `None` is valid Python DATA. No-DATA is presence, never a `None` sentinel;
  `graphrefly.SENTINEL` is never legal DATA or an ERROR diagnostic.
- `Node.cache()` raises `GraphReflyNoDataError` when no DATA is held;
  `cache(default=...)` is the explicit fallback.
- `subscribe` and `observe` call back once per array, with a tuple of message
  tuples, `(DATA, v)`, `(ERROR, e)` or `(TYPE,)` (graphrefly-py:D12); the first array
  is START and the snapshot. `observe(nodes, callback)` is an ordinary subscriber to
  each node, so it activates them, and hands on `GraphEvent(id, msgs)`
  (R-graph-surface, graphrefly-py:D15).
- The graph layer (R-graph-surface, graphrefly-py:D15): `find(id)` gives the node
  (a state as its `State`) or `None`; `describe()` gives `{id, kind, deps, quiet}`
  per node, deps current; `retain(node)` is a subscriber that ignores what it gets.
  None of `find` and `describe` activates anything.
- `subscribe`, `observe` and `retain` return a stop to call, as TS (`() => void`)
  and Rust (`FnOnce()`) do; `stop()` is idempotent. For `subscribe` and `retain` it
  is an unsubscribe request: called during a wave, the wave's remaining arrays still
  arrive and nothing does after it (R-request-order, C-33). `observe`'s stop takes
  effect at once (R-graph-surface). Python adds a `with` block that stops on exit and
  `.closed`; there is no `unsubscribe` (graphrefly-py:D16, D17).
- Host input lives only on `State` (`set`, `invalidate`, `complete`, `error`);
  `set(callable)` computes from the current value in request order. A plain `Node`
  has no write and no public `down`.
- `Graph.node(deps, callback, ...)` gives the callback a `Ctx`: `ctx.deps[i]` (`id`,
  `waves`, `terminal`, `has`, `value`, `invalidated`), private `state`, `emit`,
  `down(list)` (checked by the kernel), the lifetime `signal` and `rewire`. A
  dependency views are readable only during their own setup/function invocation;
  saved contexts and saved views refuse later reads with the shared D808 error.
  A node's `setup` runs once per lifetime and may return its cleanup. `derived`,
  `effect` and `producer` keep a first-run gate: Python sugar, not protocol.
- `node`, `derived`, `effect` and `producer` take an optional `recipe`, which makes
  the node restorable; for the sugar, the registered factory gives the value-level
  callback and restore rebuilds the same sugar (graphrefly-py:D18). The sugar keeps
  nothing in a node's private state, so a graph that ran it can be checkpointed.
  A node that cannot be saved is refused at capture as `not restorable: <id>: <reason>`,
  the first in creation order, a reason of what is not JSON before a missing recipe: a
  local-only node (no recipe), a recipe without a reference, private state or values that
  are not JSON. `from_http`, `from_sse` and `frame_source` take no recipe and are refused
  as `a live connection is not restored`, or for a value they hold that is not JSON, so
  no request header reaches a checkpoint; a graph that requires recipes refuses them when
  they are built. `from_awaitable`, `from_async_iter` and `async_node` take no recipe
  either and are local-only. The wire edge groups, the wire bridge and its ack driver
  carry no recipe and hold values or private state that are not JSON, and are refused for
  the one or the other (graphrefly-py:D39). An ended node saves only its values and terminal. A restore names a missing
  recipe's reference (R-checkpoint@3). `Graph(require_recipe=True)` refuses a computed node
  or replace without a recipe when it is asked for (graphrefly-py:D27); a restore asks for
  it again with the same keyword.
- `Graph(clock=...)` gives what waits its time: a `Clock` with `schedule(delay_ms, callback)`,
  `ManualClock` for tests or `asyncio_clock()` on the loop's thread. Only a restartable whose
  retry waits, and the time operators, need one (graphrefly-py:D26).
- `Graph(runner=...)` gives the async nodes the runner of their jobs: `from_awaitable`,
  `from_async_iter`, `async_node`, `from_http`, `from_sse` and `op.latest_async` take none of
  their own, and a graph without one refuses such a node when it is built. `restore_graph`
  takes `clock` and `runner` again; a checkpoint holds neither. A runner whose jobs finish
  on another thread is given as `queued_runner(runner)`: the graph queues their results and
  the host applies them with `graph.reentry_queue().drain()` on the graph's thread. A node
  takes the graph's queue at each job, so closing the queue cancels what is under way and
  later jobs run on the graph's new one (graphrefly-py:D36, graphrefly:D832).
- `graphrefly.operators` (graphrefly-py:D30) holds the 38 operators of the root's operator
  contracts ([operators/README.md](https://github.com/graphrefly/graphrefly/blob/main/operators/README.md)),
  `derived` being `Graph.derived`. `scripts/operator_traces.py` runs the root's canonical traces
  against them, one adapter per family in `scripts/trace_ops`, and writes
  `qualification/operator-traces/report.json`. `OPERATOR_RECIPES` goes in
  `restore_graph`'s registry as it is; a restored `latest_async` runs on the runner the
  restore is given (graphrefly-py:D36).
- The pause, history, demand and restart modules (`pausable`, `history`, `pullable`,
  `restartable`, graphrefly-py:D28) place ordinary nodes with recipes; `MODULE_RECIPES` goes
  in `restore_graph`'s registry and each `*_of` rebuilds a handle after a restore.
- A callback `Exception` becomes the node's ERROR, its payload the exception's message,
  `str(error)` (R-failure@5, graphrefly-py:D23); an async job's failure does the same. A
  subscribe/observe callback `Exception` goes to `Graph(report=...)` as a
  `SubscriberCallbackError` (logged on the `graphrefly` logger without a reporter);
  nothing keeps it (graphrefly-py:D11). A fatal `BaseException` (KeyboardInterrupt, SystemExit, ...), a
  `RecursionError` or a `MemoryError` propagates to the caller and poisons the graph
  facade (graphrefly-py:D2, D10).
- `Graph.close()` / context managers release facade subscriptions (observers and
  retains included) and async work; they send no protocol message.
- Async enters only through the graph's runner, sources and adapters; their results are
  later waves on the graph owner thread (graphrefly:D477, D480).

## Local and generated names

[Root R-naming@1](../../graphrefly/spec/rules.jsonl) reserves `::` for mounted
addresses; local names also reject leading or trailing `:`. Internal single colons
and other caller spelling remain unchanged. Generated module paths use `/` and
lower camelCase roles, preserving meaningful factory words. Repeated generated
scopes use the first free name in `base`, `base1`, `base2` order; anonymous core
nodes keep their `#N` IDs. Admission rejects invalid names before registration or
restore factories run. Python has no mount or topology-group API.

## Existing contribution and migration constraints


When changing authority records or resolving an execution, spend, retry, or stalled-work
authorization boundary, load and follow the personal
`$project-governance` skill at `~/.codex/skills/project-governance/SKILL.md`. It governs
cross-project record and permission classification; Python-local and root GraphReFly authorities
remain canonical for their own concerns. The concrete GraphReFly family mapping is proposed as
`graphrefly:B137`; do not invent that schema or migrate history before its separate approval, and do
not mint a D# merely for an attempt, rerun, receipt, incident, provider/model change, or spend grant.

- No protocol/tier/message/ctx/batch semantic changes from this repo. Route any such need through spec-amend in `~/src/graphrefly`.
- Do not restore retired pre-clean-slate Python core surfaces, subgraph locks,
  the old port model, or structural cross-language parity.
- Cross-runtime parity is behavioral conformance, not matching symbols.
- Async belongs at source/pool/adapter boundaries, not inside the sync wave core.
- A graph is bound to the thread that created it.
- Generated documentation output must be regenerated through the Starlight API generator,
  not edited by hand.
- Decision admission is owner-first: Python-only facade, lifetime, packaging or ecosystem locks
  belong in the local ledger; protocol, cross-runtime and cross-project locks remain upstream.
  New cross-repo refs are origin-qualified and decision bodies are never copied.


## Documentation and review

[Docs policy](docs.jsonl) owns local docstrings, generated Python API, Starlight
source pages, examples and release material. Shared website/blog/protocol content
remains [root-owned](../../graphrefly/guide/docs.jsonl); do not migrate skills.
Generated API output must be regenerated from public docstrings through the
Starlight/griffe pipeline, not edited by hand.

Follow [the authority contract](../../graphrefly/authority/README.md) for admission;
root-origin history is relocation-only. Local/shared build, QA and human review
route through [AGENTS](../AGENTS.md). See the [category map](README.md) for current
work, drafts and executed evidence. A passing check is not acceptance or dispatch.
