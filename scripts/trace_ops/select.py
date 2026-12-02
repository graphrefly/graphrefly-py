"""The select family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _counted(operator: Any) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        return operator(g, deps[0], args["n"], name=name)

    return build


def _predicate(operator: Any, *, optional: bool) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        if optional and not kit.has("p"):
            return operator(g, deps[0], name=name)
        p, recipe = kit.callback("p")
        return operator(g, deps[0], p, name=name, recipe=recipe)

    return build


BUILD = {
    "take": _counted(op.take),
    "skip": _counted(op.skip),
    "takeWhile": _predicate(op.take_while, optional=False),
    "first": _predicate(op.first, optional=True),
    "last": _predicate(op.last, optional=True),
}
