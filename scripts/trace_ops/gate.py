"""The gate family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _of_two(operator: Any) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        return operator(g, deps[0], deps[1], name=name)

    return build


BUILD = {
    "valve": _of_two(op.valve),
    "pause": _of_two(op.pause),
}
