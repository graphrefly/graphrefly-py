"""The higher_order family of the root's operator contracts (https://graphrefly.dev/operators/)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from graphrefly._facade import RecipeContext

RECIPES: dict[str, Callable[[Any, RecipeContext], Any]] = {}

__all__: list[str] = []
