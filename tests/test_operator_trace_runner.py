"""The operator trace runner (scripts/operator_traces.py) on traces written here.

The canonical traces live in the root and are run by the script's command; these tests hold
the runner's own reading of graphrefly operators/README.md: what it refuses, how it compares,
and that a wrong operator fails a trace.
"""

from __future__ import annotations

import json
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


def test_an_operator_not_shipped_is_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ot, "SHIPPED", {"derived"})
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


def _concat_replace_trace() -> dict[str, Any]:
    return {
        "id": "T-4",
        "detail": "messages",
        "nodes": [
            {"id": "a", "state": [1]},
            {"id": "b", "state": [2]},
            {"id": "c", "state": [3]},
            {"id": "d", "state": [4]},
            {"id": "k1", "op": "concat", "deps": ["a", "b"]},
        ],
        "steps": [
            ["subscribe", "k", "k1"],
            ["replace", "k1", ["c", "d"]],
            ["complete", "c"],
            ["set", "d", 5],
        ],
        "expect": [
            [["k", "k1", [["START"], ["DATA", 1]]]],
            [["k", "k1", [["START"], ["DATA", 3]]]],
            [["k", "k1", [["PENDING"], ["RESOLVED"]]], ["k", "k1", [["PENDING"], ["DATA", 4]]]],
            [["k", "k1", [["PENDING"], ["DATA", 5]]]],
        ],
    }


def test_a_replace_builds_the_operator_from_its_op_and_args_over_the_new_names() -> None:
    assert ot.result_of(_concat_replace_trace())["result"] == "pass"


@pytest.mark.parametrize(
    ("node", "step"),
    [
        ({"id": "c", "op": "derived", "deps": "a", "args": {"f": "tuple"}}, None),
        ({"id": "c", "op": "repeat", "deps": ["a"], "args": {"of": {"op": "derived"}}}, None),
        (
            {"id": "c", "op": "derived", "deps": ["a"], "args": {"f": "tuple"}},
            ["replace", "c", "a"],
        ),
    ],
)
def test_the_runner_refuses_what_the_review_found_it_took(
    node: dict[str, Any], step: list[Any] | None
) -> None:
    trace: dict[str, Any] = {
        "id": "T-5",
        "detail": "messages",
        "nodes": [{"id": "a", "state": [1]}, node],
        "steps": [step] if step else [["subscribe", "k", "c"]],
        "expect": [[]],
    }
    with pytest.raises(ot.Refused):
        ot.check_trace(trace)


def test_a_map_replaced_over_two_inputs_is_refused() -> None:
    trace = _concat_replace_trace()
    trace["nodes"][4] = {"id": "k1", "op": "map", "deps": ["a"], "args": {"f": "double"}}
    trace["steps"][1] = ["replace", "k1", ["c", "d"]]
    with pytest.raises(ot.Refused, match="does not take 2"):
        ot.check_trace(trace)


def test_a_tuple_payload_does_not_match_a_list() -> None:
    assert not ot.json_equal([1, 2], (1, 2))


def test_a_replace_of_a_retry_is_refused() -> None:
    trace: dict[str, Any] = {
        "id": "T-6",
        "detail": "messages",
        "nodes": [
            {"id": "s", "state": [1]},
            {"id": "t", "state": [2]},
            {
                "id": "x",
                "op": "retry",
                "deps": ["s"],
                "args": {"of": {"op": "derived", "args": {"f": "tuple"}}, "maxAttempts": 2},
            },
        ],
        "steps": [["subscribe", "k", "x"], ["replace", "x", ["t"]]],
        "expect": [[["k", "x", [["START"], ["DATA", [1]]]]], []],
    }
    result = ot.result_of(trace)
    assert result["result"] == "fail" and "places nodes of its own" in result["detail"]


def test_a_replaced_latest_async_keeps_its_jobs() -> None:
    trace: dict[str, Any] = {
        "id": "T-7",
        "detail": "messages",
        "nodes": [
            {"id": "s", "state": []},
            {"id": "t", "state": []},
            {"id": "x", "op": "latestAsync", "deps": ["s"], "args": {"f": "job"}},
        ],
        "steps": [
            ["subscribe", "k", "x"],
            ["replace", "x", ["t"]],
            ["set", "t", 1],
            ["resolve", "x", 1, 10],
        ],
        "expect": [
            [["k", "x", [["START"]]]],
            [["k", "x", [["START"]]]],
            [["k", "x", [["PENDING"], ["RESOLVED"]]]],
            [["k", "x", [["PENDING"], ["DATA", 10]]]],
        ],
    }
    assert ot.result_of(trace) == {"id": "T-7", "result": "pass"}


def test_the_report_is_refused_while_the_traces_it_would_name_are_uncommitted(
    tmp_path: Path,
) -> None:
    import subprocess

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    traces = tmp_path / "operators" / "traces.jsonl"
    traces.parent.mkdir()
    traces.write_text(json.dumps(_derived_trace()) + "\n")
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "traces")
    traces.write_text("")
    with pytest.raises(SystemExit, match="uncommitted changes"):
        ot.report(tmp_path)


def test_two_adapters_cannot_each_give_the_graphs_runner(tmp_path: Path) -> None:
    """Every graph of a trace has one runner (graphrefly-py:D36): a second adapter that
    gives another is refused when the adapters are loaded, not taken by file order."""

    # The same object in both: any second RUNNER is refused, not only another one.
    (tmp_path / "a.py").write_text("RUNNER = len\nBUILD = {}\n")
    (tmp_path / "b.py").write_text("RUNNER = len\nBUILD = {}\n")
    try:
        with pytest.raises(RuntimeError, match=r"a\.py and b\.py each give a RUNNER"):
            ot._load_adapters(tmp_path)
        (tmp_path / "b.py").write_text("BUILD = {}\n")
        assert ot._load_adapters(tmp_path)[3] is not None
    finally:  # the loader registers what it loads; leave none of these behind
        for name in ("trace_ops.a", "trace_ops.b"):
            sys.modules.pop(name, None)
