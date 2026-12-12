"""The operators of the root's active operator contracts (graphrefly:D813; see
https://github.com/graphrefly/graphrefly/blob/main/operators/README.md), with their Python
names (graphrefly-py:D30): ``from graphrefly import operators as op``.

Each operator is ``op.<name>(g, inputs..., args..., *, name=None, recipe=None)`` and returns
its Node. ``OPERATOR_RECIPES`` goes in ``restore_graph``'s registry; the time operators run
on the graph's clock and ``latest_async`` on its runner, which a restore is given again
(graphrefly-py:D26, D36). ``derived`` is ``Graph.derived``.
"""

from __future__ import annotations

from typing import Any

from graphrefly.operators._accumulate import RECIPES as _accumulate_recipes
from graphrefly.operators._accumulate import (
    reduce,
    scan,
)
from graphrefly.operators._async import RECIPES as _async_recipes
from graphrefly.operators._async import (
    latest_async,
)
from graphrefly.operators._combine import RECIPES as _combine_recipes
from graphrefly.operators._combine import (
    concat,
    merge,
    race,
    with_latest_from,
    zip,
)
from graphrefly.operators._compare import RECIPES as _compare_recipes
from graphrefly.operators._compare import (
    distinct_until_changed,
    pairwise,
)
from graphrefly.operators._gate import RECIPES as _gate_recipes
from graphrefly.operators._gate import (
    pause,
    valve,
)
from graphrefly.operators._higher_order import RECIPES as _higher_order_recipes
from graphrefly.operators._higher_order import (
    concat_map,
    exhaust_map,
    merge_map,
    switch_map,
)
from graphrefly.operators._notifier import RECIPES as _notifier_recipes
from graphrefly.operators._notifier import (
    buffer,
    buffer_count,
    sample,
    take_until,
)
from graphrefly.operators._recover import RECIPES as _recover_recipes
from graphrefly.operators._recover import (
    catch_error,
    repeat,
    retry,
)
from graphrefly.operators._select import RECIPES as _select_recipes
from graphrefly.operators._select import (
    first,
    last,
    skip,
    take,
    take_while,
)
from graphrefly.operators._time import RECIPES as _time_recipes
from graphrefly.operators._time import (
    audit_time,
    buffer_time,
    debounce,
    delay,
    throttle,
    timeout,
)
from graphrefly.operators._transform import RECIPES as _transform_recipes
from graphrefly.operators._transform import (
    filter,
    map,
    tap,
)

#: Every operator recipe reference with its factory, for ``restore_graph``'s registry.
OPERATOR_RECIPES: dict[str, Any] = (
    _transform_recipes
    | _accumulate_recipes
    | _compare_recipes
    | _select_recipes
    | _combine_recipes
    | _notifier_recipes
    | _gate_recipes
    | _higher_order_recipes
    | _time_recipes
    | _recover_recipes
    | _async_recipes
)

# The recipes of the operators that place each inner in a node of their own and rewire to it.
_PLACES_INNERS = tuple(
    OPERATOR_RECIPES[f"operators.{name}"]
    for name in ("switchMap", "mergeMap", "concatMap", "exhaustMap", "catchError")
)

__all__ = [
    "OPERATOR_RECIPES",
    "audit_time",
    "buffer",
    "buffer_count",
    "buffer_time",
    "catch_error",
    "concat",
    "concat_map",
    "debounce",
    "delay",
    "distinct_until_changed",
    "exhaust_map",
    "filter",
    "first",
    "last",
    "latest_async",
    "map",
    "merge",
    "merge_map",
    "pairwise",
    "pause",
    "race",
    "reduce",
    "repeat",
    "retry",
    "sample",
    "scan",
    "skip",
    "switch_map",
    "take",
    "take_until",
    "take_while",
    "tap",
    "throttle",
    "timeout",
    "valve",
    "with_latest_from",
    "zip",
]
