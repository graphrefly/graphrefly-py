"""The accumulate family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _seeded(operator: Any) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        f, recipe = kit.callback("f")
        return operator(g, deps[0], f, args["seed"], name=name, recipe=recipe)

    return build


BUILD = {
    "scan": _seeded(op.scan),
    "reduce": _seeded(op.reduce),
}
