"""Tests for the reaction/scan phase loop."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gliderx.kernel import (
    InvalidTimeError,
    ReactionCycleError,
    ReactionGuard,
    ReactionLimitError,
    ReactionLoop,
    ReactionResult,
    ReactionStateError,
    TraceKind,
    TraceRecord,
)


def test_reaction_loop_converges_and_reports_iterations() -> None:
    trace: list[TraceRecord] = []
    results = iter(
        [
            ReactionResult(True, state=("step", 1)),
            ReactionResult(True, state=("step", 2)),
            ReactionResult(False),
        ]
    )
    loop = ReactionLoop(trace=trace.append)

    iterations = loop.run(lambda: next(results), at_time=2.5)

    assert iterations == 3
    assert [record.kind for record in trace] == [
        TraceKind.REACTION_STARTED,
        TraceKind.REACTION_STEP,
        TraceKind.REACTION_STEP,
        TraceKind.REACTION_STEP,
        TraceKind.REACTION_FINISHED,
    ]
    assert [(record.iteration, record.changed) for record in trace[1:4]] == [
        (1, True),
        (2, True),
        (3, False),
    ]
    assert all(record.time == 2.5 for record in trace)
    assert trace[-1].message == "quiescent"


def test_reaction_loop_stops_on_the_first_quiescent_step() -> None:
    calls = 0

    def step() -> ReactionResult:
        nonlocal calls
        calls += 1
        return ReactionResult(False)

    assert ReactionLoop().run(step, at_time=0.0) == 1
    assert calls == 1


def test_reaction_cycle_is_detected_before_guard_exhaustion() -> None:
    trace: list[TraceRecord] = []
    results = iter(
        [
            ReactionResult(True, state="a"),
            ReactionResult(True, state="b"),
            ReactionResult(True, state="a"),
        ]
    )
    loop = ReactionLoop(ReactionGuard(max_iterations=10), trace=trace.append)

    with pytest.raises(ReactionCycleError) as excinfo:
        loop.run(lambda: next(results), at_time=4.0)

    error = excinfo.value
    assert error.at_time == 4.0
    assert error.iterations == 3
    assert error.max_iterations == 10
    assert error.repeated_state == "a"
    assert "cycle" in str(error)
    assert trace[-1].kind is TraceKind.REACTION_FAILED
    assert "cycle" in (trace[-1].message or "")


def test_reaction_guard_fails_a_runaway_loop() -> None:
    trace: list[TraceRecord] = []
    calls = 0

    def step() -> ReactionResult:
        nonlocal calls
        calls += 1
        return ReactionResult(True)

    loop = ReactionLoop(ReactionGuard(max_iterations=4), trace=trace.append)

    with pytest.raises(ReactionLimitError) as excinfo:
        loop.run(step, at_time=12.0)

    error = excinfo.value
    assert calls == 4
    assert error.iterations == 4
    assert error.max_iterations == 4
    assert error.at_time == 12.0
    assert "within 4 iterations" in str(error)
    assert trace[-1].kind is TraceKind.REACTION_FAILED


def test_cycle_takes_precedence_at_the_iteration_limit() -> None:
    results = iter([ReactionResult(True, state="same"), ReactionResult(True, state="same")])
    loop = ReactionLoop(ReactionGuard(max_iterations=2))

    with pytest.raises(ReactionCycleError) as excinfo:
        loop.run(lambda: next(results), at_time=1.0)

    assert excinfo.value.iterations == 2
    assert excinfo.value.max_iterations == 2


def test_non_changing_result_is_quiescent_even_with_a_repeated_state() -> None:
    results = iter(
        [
            ReactionResult(True, state="same"),
            ReactionResult(False, state="same"),
        ]
    )
    assert ReactionLoop().run(lambda: next(results), at_time=0.0) == 2


def test_unhashable_state_is_reported_as_reaction_state_error() -> None:
    loop = ReactionLoop()
    bad_state = cast("Any", [1, 2])

    with pytest.raises(ReactionStateError, match="hashable"):
        loop.run(lambda: ReactionResult(True, state=bad_state), at_time=1.0)


def test_unexpected_step_exception_is_traced_and_propagated() -> None:
    trace: list[TraceRecord] = []

    def fail() -> ReactionResult:
        raise RuntimeError("model bug")

    with pytest.raises(RuntimeError, match="model bug"):
        ReactionLoop(trace=trace.append).run(fail, at_time=3.0)

    assert trace[-1].kind is TraceKind.REACTION_FAILED
    assert trace[-1].message == "RuntimeError: model bug"


@pytest.mark.parametrize("value", [0, -1, True])
def test_reaction_guard_rejects_invalid_iteration_limits(value: Any) -> None:
    with pytest.raises(ValueError, match="max_iterations"):
        ReactionGuard(max_iterations=cast("Any", value))


def test_reaction_loop_validates_time() -> None:
    with pytest.raises(InvalidTimeError, match="at_time"):
        ReactionLoop().run(lambda: ReactionResult(False), at_time=-1.0)
