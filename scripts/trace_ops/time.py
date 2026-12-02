"""The time family's contract operators as the package's (graphrefly-py:D30). They read the
graph's clock, which the runner gives every graph it builds or restores."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _with_ms(operator: Any) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        return operator(g, deps[0], args["ms"], name=name)

    return build


BUILD = {
    "debounce": _with_ms(op.debounce),
    "throttle": _with_ms(op.throttle),
    "auditTime": _with_ms(op.audit_time),
    "delay": _with_ms(op.delay),
    "bufferTime": _with_ms(op.buffer_time),
    "timeout": _with_ms(op.timeout),
}
