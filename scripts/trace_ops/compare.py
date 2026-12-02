"""The compare family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _distinct(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    if not kit.has("equal"):
        return op.distinct_until_changed(g, deps[0], name=name)
    equal, recipe = kit.callback("equal")
    return op.distinct_until_changed(g, deps[0], equal, name=name, recipe=recipe)


def _pairwise(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    return op.pairwise(g, deps[0], name=name)


BUILD = {
    "distinctUntilChanged": _distinct,
    "pairwise": _pairwise,
}
