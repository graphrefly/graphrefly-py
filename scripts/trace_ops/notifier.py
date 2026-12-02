"""The notifier family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _of_two(operator: Any) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        return operator(g, deps[0], deps[1], name=name)

    return build


def _buffer_count(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    return op.buffer_count(g, deps[0], args["n"], name=name)


BUILD = {
    "sample": _of_two(op.sample),
    "takeUntil": _of_two(op.take_until),
    "buffer": _of_two(op.buffer),
    "bufferCount": _buffer_count,
}
