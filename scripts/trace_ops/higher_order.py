"""The higher-order family's contract operators as the package's (graphrefly-py:D30)."""

from __future__ import annotations

from typing import Any

from graphrefly import operators as op


def _with_project(operator: Any) -> Any:
    def build(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
        project, recipe = kit.callback("project", kind="project")
        return operator(g, deps[0], project, name=name, recipe=recipe)

    return build


def _merge_map(g: Any, deps: list[Any], args: dict[str, Any], kit: Any, name: str) -> Any:
    project, recipe = kit.callback("project", kind="project")
    return op.merge_map(g, deps[0], project, args.get("capacity"), name=name, recipe=recipe)


BUILD = {
    "switchMap": _with_project(op.switch_map),
    "mergeMap": _merge_map,
    "concatMap": _with_project(op.concat_map),
    "exhaustMap": _with_project(op.exhaust_map),
}
