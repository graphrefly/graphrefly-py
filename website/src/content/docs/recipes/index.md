---
title: "Recipes"
description: "Python package recipes for runtime and graph boundaries."
---

Recipes describe Python-specific composition around the clean-slate graph
facade. Cross-language protocol guarantees stay in the shared docs; exact Python
syntax stays here.

## Give the graph its async runner

Async work belongs at package-owned source and adapter boundaries. The host gives
the graph one runner, and every async node of the graph runs its jobs on it; no
node takes a runner of its own, and a graph without one refuses an async node
when it is built:

```python
from graphrefly import Graph, from_awaitable, asyncio_runner

async def load_value() -> int:
    return 7

graph = Graph(runner=asyncio_runner())
node = from_awaitable(graph, load_value, name="value")
```

A checkpoint holds neither the clock nor the runner: `restore_graph(checkpoint,
registry=..., clock=..., runner=...)` takes them again.

## Keep re-entry explicit

When host-owned work completes away from the graph owner thread, say so with
`queued_runner`. The graph then puts each result in its own re-entry queue, and
the host applies them on the graph owner thread. The queue is not a public graph
mutation channel; it only drains GraphReFly-owned completions.

```python
from graphrefly import Graph, queued_runner

graph = Graph(runner=queued_runner(host_owned_runner))
...
graph.reentry_queue().drain()  # on the graph owner thread
```

Closing the queue cancels the jobs under way and drops the results that wait.
The graph then has a new queue, and the next job of any async node uses it. A
node whose job was cancelled this way sends nothing for it and waits for its
next input or activation.
