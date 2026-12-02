"""The recover family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import RetryPolicy
from graphrefly import operators as op


def _catch_error(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    handler, recipe = kit.callback("handler", kind="handler")
    return op.catch_error(g, deps[0], handler, name=name, recipe=recipe)


def _inner(kit: Any, of: dict[str, Any]) -> Any:
    def build(g: Any, deps: list[Any], name: str) -> Any:
        return kit.build(of["op"], deps, of.get("args", {}), name)

    return build


def _policy(args: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "maxAttempts": "max_attempts",
        "initialMs": "initial_ms",
        "factor": "factor",
        "maxMs": "max_ms",
    }
    return {keys[k]: v for k, v in args.items() if k in keys}


def _retry(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    return op.retry(g, deps, _inner(kit, args["of"]), **_policy(args), name=name)


def _repeat(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    policy = RetryPolicy(**_policy(args["retry"])) if "retry" in args else None
    return op.repeat(g, deps, _inner(kit, args["of"]), args.get("rounds", 1), policy, name=name)


BUILD = {
    "catchError": _catch_error,
    "retry": _retry,
    "repeat": _repeat,
}
