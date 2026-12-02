"""The combine family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _of_list(operator: Any) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        return operator(g, deps, name=name)

    return build


def _with_latest_from(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    return op.with_latest_from(g, deps[0], deps[1:], name=name)


BUILD = {
    "merge": _of_list(op.merge),
    "zip": _of_list(op.zip),
    "concat": _of_list(op.concat),
    "race": _of_list(op.race),
    "withLatestFrom": _with_latest_from,
}
