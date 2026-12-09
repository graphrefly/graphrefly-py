"""valve and pause: the gate family (O-valve, O-pause of the root's operator contracts,
https://github.com/graphrefly/graphrefly/blob/main/operators/README.md).

Each is one node over a source and a control, with manual terminals and INVALIDATE: the source's
INVALIDATE retracts the output and the control's alone retracts nothing, and the source's
COMPLETE ends the node and the control's alone does not. Neither takes a callback, so each
always carries a recipe of its own and can be restored. ``pause`` runs the pause module's
pausable function (R-pause).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from graphrefly import _kernel as _k
from graphrefly._facade import Ctx, Dep, Graph, Node, Recipe, RecipeContext
from graphrefly._modules import _pausable_run
from graphrefly.operators._common import MANUAL, check_distinct, data, over, place


def _ended(dep: Dep, kind: str) -> bool:
    terminal = dep.terminal
    return terminal is not None and terminal[0] == kind


def _valve_run(ctx: Ctx) -> None:
    source, control = ctx.deps
    if source.invalidated:
        ctx.down([(_k.INVALIDATE,)])
    error = next((dep.terminal for dep in ctx.deps if _ended(dep, _k.ERROR)), None)
    if error is not None:
        ctx.down([error])
        return
    # Open only on an explicit true: a control without a value, before its first or after its
    # INVALIDATE, keeps the valve closed. The control's value after the wave decides.
    if control.has and control.value is True:
        for wave in source.waves:
            if wave:
                ctx.down(data(wave))
    if _ended(source, _k.COMPLETE):
        ctx.down([(_k.COMPLETE,)])


def valve(g: Graph, src: Node[Any], control: Node[Any], *, name: str | None = None) -> Node[Any]:
    """Send ``src``'s DATA while ``control``'s value is ``True`` and drop it otherwise; it
    starts closed, and reopening replays nothing (O-valve)."""

    check_distinct("valve", [src, control])
    return g.node(
        [src, control],
        _valve_run,
        place(g, name, "valve"),
        recipe=Recipe("operators.valve"),
        **MANUAL,
    )


def pause(g: Graph, src: Node[Any], locks: Node[Any], *, name: str | None = None) -> Node[Any]:
    """Hold ``src``'s arrays while ``locks``'s value is a nonempty list and send them, each as
    it arrived, when it no longer is (O-pause, R-pause)."""

    check_distinct("pause", [src, locks])
    return g.node(
        [src, locks],
        _pausable_run,
        place(g, name, "pause"),
        recipe=Recipe("operators.pause"),
        **MANUAL,
    )


RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {
    "operators.valve": over("valve", 2, lambda _config, _at: _valve_run),
    "operators.pause": over("pause", 2, lambda _config, _at: _pausable_run),
}

__all__ = ["pause", "valve"]
