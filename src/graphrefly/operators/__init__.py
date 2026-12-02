"""The operators of the root's active operator contracts (graphrefly operators/contracts.jsonl,
https://graphrefly.dev/operators/; graphrefly:D813), with their Python names
(graphrefly-py:D30): ``from graphrefly import operators as op``.

Each operator is ``op.<name>(g, inputs..., args..., *, name=None, recipe=None)`` and returns
its Node. ``OPERATOR_RECIPES`` goes in ``restore_graph``'s registry. ``derived`` is
``Graph.derived``.
"""

from __future__ import annotations

from typing import Any

from graphrefly.operators import (
    _accumulate,
    _async,
    _combine,
    _compare,
    _gate,
    _higher_order,
    _notifier,
    _recover,
    _select,
    _time,
    _transform,
)

_FAMILIES = (
    _transform,
    _accumulate,
    _compare,
    _select,
    _combine,
    _notifier,
    _gate,
    _higher_order,
    _time,
    _recover,
    _async,
)

#: Every operator recipe reference with its factory, for ``restore_graph``'s registry.
OPERATOR_RECIPES: dict[str, Any] = {}
for _family in _FAMILIES:
    OPERATOR_RECIPES.update(_family.RECIPES)
    for _name in _family.__all__:
        globals()[_name] = getattr(_family, _name)

__all__ = ["OPERATOR_RECIPES", *sorted(n for f in _FAMILIES for n in f.__all__)]
