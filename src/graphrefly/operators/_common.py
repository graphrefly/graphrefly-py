"""What the operator families share: callback and recipe checks, the inputs check and DATA
arrays (graphrefly-py:D30; O-common@2 of graphrefly operators/contracts.jsonl)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from inspect import isasyncgenfunction, iscoroutinefunction
from typing import Any, Final

from graphrefly import _kernel as _k
from graphrefly._facade import (
    Graph,
    Node,
    Recipe,
    RecipeContext,
    _over,
    _refuse_unbuilt,
    _restored_over,
)
from graphrefly._sentinel import SENTINEL
from graphrefly.exceptions import GraphReflyValueError

#: Refuses a restored node's saved dependencies that building it would not give it
#: (R-checkpoint@4, graphrefly:D836).
restored_over = _restored_over
refuse_unbuilt = _refuse_unbuilt
#: A recipe factory that refuses those dependencies first.
over = _over

#: The root's contracts, which every operator's docstring links (graphrefly:D813).
CONTRACTS: Final = "https://github.com/graphrefly/graphrefly/blob/main/operators/README.md"

#: Manual terminals and INVALIDATE: the operator's function sees its inputs' ends and
#: retractions and decides what goes out.
MANUAL: Final[Mapping[str, Any]] = {"complete": "manual", "error": "manual", "invalidate": "manual"}

type Factory = Callable[[Any, RecipeContext], Any]


def check_callable(
    where: str, callback: object, *, may_be_async: bool = False
) -> Callable[..., Any]:
    """Refuse a callback that is not callable, or that is async where the operator needs its
    result at once, when the operator is built."""

    if not callable(callback):
        msg = f"{where}: its callback is a function"
        raise GraphReflyValueError(msg)
    call = getattr(type(callback), "__call__", None)  # noqa: B004 - an object's async __call__
    if not may_be_async and any(
        iscoroutinefunction(f) or isasyncgenfunction(f) for f in (callback, call)
    ):
        msg = f"{where}: its callback is synchronous; an async one gives a coroutine, not a result"
        raise GraphReflyValueError(msg)
    return callback


def check_distinct(where: str, inputs: Sequence[Node[Any]]) -> None:
    """An operator's inputs are distinct nodes: one given twice is refused (O-common@2)."""

    seen: set[str] = set()
    for node in inputs:
        if node.name in seen:
            msg = f"{where}: its inputs are distinct nodes; {node.name} is given twice"
            raise GraphReflyValueError(msg)
        seen.add(node.name)


def check_count(where: str, n: object, *, at_least: int = 0) -> int:
    """A count: an integer, not a bool, at least ``at_least``."""

    if isinstance(n, bool) or not isinstance(n, int) or n < at_least:
        msg = f"{where}: n must be an integer >= {at_least}"
        raise GraphReflyValueError(msg)
    return n


def callback_recipe(ref: str, key: str, recipe: Recipe | None) -> Recipe | None:
    """The operator's recipe when its callback comes with one: the callback's recipe goes in
    the operator's configuration under ``key``."""

    if recipe is None:
        return None
    if not isinstance(recipe, Recipe) or not isinstance(recipe.ref, str) or not recipe.ref:
        msg = f"{ref}: a callback's recipe is a graphrefly.Recipe with a non-empty ref"
        raise GraphReflyValueError(msg)
    return Recipe(ref, {key: {"ref": recipe.ref, "config": recipe.config}})


def callback_of(at: RecipeContext, saved: object) -> Callable[..., Any]:
    """The callback a restored operator's configuration names, built from the registry."""

    if not isinstance(saved, dict) or not isinstance(saved.get("ref"), str):
        msg = f"{at.name}: its callback's recipe is missing"
        raise GraphReflyValueError(msg)
    callback, setup = at.make(saved["ref"], saved.get("config"), at.name)
    if setup is not None:
        msg = f"{at.name}: a callback's recipe gives a function alone, without a setup"
        raise GraphReflyValueError(msg)
    return callback


def a_value(result: object) -> object:
    """A callback's result that the operator sends as DATA must be a value (O-common@2)."""

    if result is SENTINEL:
        msg = "the callback's result is not a value"
        raise GraphReflyValueError(msg)
    return result


def holds(result: object) -> bool:
    """Whether a predicate's or an equality's result holds: Python truthiness, but a result of
    no value (``SENTINEL``) is the operator's ERROR (graphrefly-py:D34)."""

    if result is SENTINEL:
        msg = "the callback's result is not a value"
        raise GraphReflyValueError(msg)
    return bool(result)


def data(values: Iterable[object]) -> list[Any]:
    """One array of DATA messages."""

    return [(_k.DATA, value) for value in values]


def place(graph: Graph, name: str | None, default: str, *, places_under: bool = False) -> str:
    """The operator node's name: the one given, or the module default (R-naming@1). An
    operator that places nodes of its own under its name (``<name>/inner``) refuses a name
    given that already has nodes under it."""

    if (
        places_under
        and name is not None
        and any(node.startswith(f"{name}/") for node in graph._nodes)
    ):
        msg = f"{name}: nodes already sit under this name; give the operator another"
        raise GraphReflyValueError(msg)
    return graph._module_name(name, default)


__all__ = [
    "CONTRACTS",
    "MANUAL",
    "Factory",
    "a_value",
    "callback_of",
    "callback_recipe",
    "check_callable",
    "check_count",
    "check_distinct",
    "data",
    "holds",
    "place",
]
