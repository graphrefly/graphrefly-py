"""The transform family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _with_callback(operator: Any, key: str) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        callback, recipe = kit.callback(key)
        return operator(g, deps[0], callback, name=name, recipe=recipe)

    return build


BUILD = {
    "map": _with_callback(op.map, "f"),
    "filter": _with_callback(op.filter, "p"),
    "tap": _with_callback(op.tap, "f"),
}
