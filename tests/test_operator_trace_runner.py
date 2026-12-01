"""The operator trace runner (scripts/operator_traces.py) on traces written here.

The canonical traces live in the root and are run by the script's command; these tests hold
the runner's own reading of graphrefly operators/README.md: what it refuses, how it compares,
and that a wrong operator fails a trace.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import operator_traces as ot  # noqa: E402


def _derived_trace() -> dict[str, Any]:
    return {
        "id": "T-1",
        "detail": "messages",
        "nodes": [
            {"id": "a", "state": [1]},
            {"id": "b", "state": [10]},
            {"id": "c", "op": "derived", "deps": ["a", "b"], "args": {"f": "tuple"}},
        ],
        "steps": [["subscribe", "k", "c"], ["set", "a", 2]],
        "expect": [
            [["k", "c", [["START"], ["DATA", [1, 10]]]]],
            [["k", "c", [["PENDING"], ["DATA", [2, 10]]]]],
        ],
    }


def test_a_derived_trace_passes() -> None:
    assert ot.result_of(_derived_trace()) == {"id": "T-1", "result": "pass"}


def test_a_wrong_callback_fails_the_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    real = ot._plain
    monkeypatch.setattr(
        ot, "_plain", lambda name: (lambda *v: list(reversed(v))) if name == "tuple" else real(name)
    )
    assert ot.result_of(_derived_trace())["result"] == "fail"


def test_a_trace_survives_a_restore() -> None:
    trace = _derived_trace()
    trace["steps"] = [
        ["subscribe", "k", "c"],
        ["restore"],
        ["set", "a", 2],
        ["subscribe", "k", "c"],
    ]
    trace["expect"] = [
        [["k", "c", [["START"], ["DATA", [1, 10]]]]],
        [],
        [],
        [["k", "c", [["START"], ["DATA", [2, 10]]]]],
    ]
    assert ot.result_of(trace)["result"] == "pass"


def test_an_operator_not_shipped_is_not_run() -> None:
    trace = _derived_trace()
    trace["nodes"][2] = {"id": "c", "op": "map", "deps": ["a"], "args": {"f": "double"}}
    assert ot.result_of(trace)["result"] == "not run"
    assert ot.result_of(trace)["reason"] == "not shipped"


@pytest.mark.parametrize(
    ("node", "step"),
    [
        ({"id": "c", "op": "derived", "deps": ["a"], "args": {"f": "tuple"}, "x": 1}, None),
        ({"id": "c", "op": "derived", "deps": ["a"], "args": {"f": "tuple", "ms": 1}}, None),
        ({"id": "c", "op": "derived", "deps": [], "args": {"f": "tuple"}}, None),
        ({"id": "c", "op": "derived", "deps": ["a"], "args": {"f": "nope"}}, None),
        ({"id": "c", "op": "sample", "deps": ["a"]}, None),
        ({"id": "c", "op": "retry", "deps": ["a"], "args": {"of": {"op": "repeat"}}}, None),
        (None, ["unsubscribe", "k", "c"]),
        (None, ["batch", [["advance", 1]]]),
        (None, ["replace", "a", ["a"]]),
        (None, ["resolve", "c", 1, 2]),
        (None, ["advance", 0]),
    ],
)
def test_the_runner_refuses_what_the_readme_names(
    node: dict[str, Any] | None, step: list[Any] | None
) -> None:
    trace: dict[str, Any] = {
        "id": "T-2",
        "detail": "messages",
        "nodes": [
            {"id": "a", "state": [1]},
            node or {"id": "c", "op": "derived", "deps": ["a"], "args": {"f": "tuple"}},
        ],
        "steps": [step] if step else [["subscribe", "k", "c"]],
        "expect": [[]],
    }
    with pytest.raises(ot.Refused):
        ot.check_trace(trace)
    assert ot.result_of(trace)["result"] == "fail"


def test_a_payload_less_error_matches_any_payload_and_a_bool_is_no_number() -> None:
    ot.compare(0, [["k", "c", [["ERROR"]]]], [("k", "c", [["ERROR", ValueError("x")]])], "messages")
    with pytest.raises(AssertionError):
        ot.compare(0, [["k", "c", [["DATA", 1]]]], [("k", "c", [["DATA", True]])], "messages")
    with pytest.raises(AssertionError):
        ot.compare(0, [["k", "c", [["DATA", 1]]]], [("j", "c", [["DATA", 1]])], "messages")


def test_the_order_between_receivers_is_not_compared() -> None:
    expected = [["k", "c", [["DATA", 1]]], ["j", "c", [["DATA", 1]]]]
    ot.compare(0, expected, [("j", "c", [["DATA", 1]]), ("k", "c", [["DATA", 1]])], "messages")


def test_the_helpers_send_each_element_as_one_array() -> None:
    trace: dict[str, Any] = {
        "id": "T-3",
        "detail": "messages",
        "nodes": [
            {"id": "s", "state": [[[1, 2]]]},
            {"id": "x", "op": "arrays", "deps": ["s"]},
            {"id": "e", "op": "empty", "deps": []},
            {"id": "o", "op": "once", "deps": [], "args": {"value": 7}},
        ],
        "steps": [
            ["subscribe", "k", "x"],
            ["set", "s", [[4], {"error": "x"}]],
            ["subscribe", "k", "e"],
            ["subscribe", "k", "o"],
        ],
        "expect": [
            [["k", "x", [["START"], ["DATA", 1], ["DATA", 2]]]],
            [["k", "x", [["PENDING"], ["DATA", 4]]], ["k", "x", [["PENDING"], ["ERROR", "x"]]]],
            [["k", "e", [["START"], ["COMPLETE"]]]],
            [["k", "o", [["START"], ["DATA", 7]]]],
        ],
    }
    assert ot.result_of(trace) == {"id": "T-3", "result": "pass"}


def test_the_clock_fires_each_timer_due_within_an_advance() -> None:
    clock = ot.Clock()
    fired: list[int] = []

    def tick() -> None:
        fired.append(clock.now)
        if clock.now < 30:
            clock.call_at(clock.now + 10, tick)

    clock.call_at(10, tick)
    clock.advance(25)
    assert fired == [10, 20]
    clock.advance(100)
    assert fired == [10, 20, 30]
    assert clock.now == 125
