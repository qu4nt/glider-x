"""Tests for declarative node defaults and distribution-backed callbacks."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message, ModelContext
from gliderx.distributions import Distribution, sample


class Job(Message):
    service: float = 1.0


def test_input_default_behavior_counts_generates_routes_and_reschedules() -> None:
    arrivals_seen: list[tuple[float, int, float]] = []
    exits_seen: list[tuple[float, int]] = []

    model = gx.Model("input_defaults")
    source = model.add(
        gx.Input(
            "source",
            message=Job,
            interarrival=Distribution("exponential", mean=2.0),
            on_arrival=lambda ctx, job: arrivals_seen.append(
                (ctx.now, job.id, cast("Job", job).service)
            ),
        )
    )
    sink = model.add(
        gx.Exit(
            "sink",
            on_receive=lambda ctx, job: exits_seen.append((ctx.now, job.id)),
        )
    )
    model.connect(source, sink).connect(sink)
    model.activate(source, at=0.0)

    result = model.run(seed=42, until=1.0)

    generated = cast("int", result.value("source.generated"))
    assert generated >= 1
    assert len(arrivals_seen) == generated
    assert len(exits_seen) == generated
    assert arrivals_seen[0] == (0.0, 1, 1.0)
    assert exits_seen[0] == (0.0, 1)

    arrivals_seen.clear()
    exits_seen.clear()
    long_result = model.run(seed=42, until=20.0)
    long_generated = cast("int", long_result.value("source.generated"))
    assert long_generated == cast("int", long_result.value("exit.sink.count"))
    assert long_generated > generated
    assert len(arrivals_seen) == len(exits_seen) == long_generated


def test_input_accepts_distribution_tuple_and_keeps_stream_key() -> None:
    def build(interarrival: object) -> gx.Model:
        model = gx.Model("interval")
        source = model.add(
            gx.Input(
                "arrivals",
                message=Job,
                interarrival=cast("Any", interarrival),
            )
        )
        model.add(gx.Resource("server", service_time=1.0))
        model.add(gx.Exit("sink"))
        model.activate(source, at=0.0)
        return model

    tuple_result = build(("exponential", {"mean": 2.0})).run(seed=5, until=20.0)
    distribution_result = build(Distribution("exponential", mean=2.0)).run(seed=5, until=20.0)
    string_result = build("exponential").run(seed=5, until=20.0)

    assert tuple_result.to_dict() == distribution_result.to_dict()
    default_result = build(Distribution("exponential", mean=1.0)).run(seed=5, until=20.0)
    assert string_result.to_dict() == default_result.to_dict()

    model = build(None)
    # No interarrival schedules only the initial activation.
    assert model.run(seed=1, until=5.0).value("arrivals.generated") == 1

    with pytest.raises(AuthoringError, match="interarrival"):
        build(("-bad", {}))
    with pytest.raises(AuthoringError, match="interarrival"):
        build(-1.0)


def test_input_rejects_invalid_interarrival_and_hook_combinations() -> None:
    with pytest.raises(AuthoringError, match="on_arrival"):
        gx.Input("source", message=Job, on_arrival=cast("Any", 123))
    with pytest.raises(AuthoringError, match="not both"):
        gx.Input(
            "source",
            message=Job,
            interarrival=1.0,
            on_arrival=lambda ctx, job: None,
            on_activate=lambda ctx: None,
        )

    model = gx.Model("negative_interval")
    source = model.add(
        gx.Input(
            "source",
            message=Job,
            interarrival=Distribution("normal", mean=-1.0, std_dev=0.1),
        )
    )
    sink = model.add(gx.Exit("sink"))
    model.connect(source, sink).connect(sink)
    model.activate(source, at=0.0)
    with pytest.raises(AuthoringError, match="interarrival"):
        model.run(seed=1, until=1.0)


def test_resource_default_service_distribution_matches_explicit_callback() -> None:
    def build(service_time: object) -> gx.Model:
        model = gx.Model("service_default")
        source = model.add(
            gx.Input(
                "arrivals",
                message=Job,
                interarrival=Distribution("exponential", mean=1.5),
            )
        )
        model.add(
            gx.Resource(
                "clerk",
                service_time=cast("Any", service_time),
            )
        )
        model.add(gx.Exit("sink"))
        model.activate(source, at=0.0)
        return model

    distribution = Distribution("positive_normal", mean=2.0, std_dev=0.5)

    def explicit(ctx: ModelContext, job: Message) -> float:
        del job
        return cast("float", sample(ctx.rng, distribution))

    default_result = build(distribution).run(seed=7, until=50.0)
    explicit_result = build(explicit).run(seed=7, until=50.0)
    tuple_result = build(("positive_normal", {"mean": 2.0, "std_dev": 0.5})).run(seed=7, until=50.0)
    assert default_result.to_dict() == explicit_result.to_dict()
    assert default_result.to_dict() == tuple_result.to_dict()

    fixed_model = gx.Model("fixed_service")
    fixed_source = fixed_model.add(gx.Input("arrivals", message=Job, interarrival=10.0))
    fixed_model.add(
        gx.Resource(
            "clerk",
            service_time=Distribution("normal", mean=2.0, std_dev=0.0),
        )
    )
    fixed_model.add(gx.Exit("sink"))
    fixed_model.activate(fixed_source, at=0.0)
    degenerate = fixed_model.run(seed=1, until=5.0)
    assert degenerate.value("exit.sink.sojourn.mean") == pytest.approx(2.0)
    assert degenerate.value("exit.sink.count") == 1

    with pytest.raises(AuthoringError, match="service_time"):
        gx.Resource("clerk", service_time=cast("Any", "missing_distribution"))
    with pytest.raises(AuthoringError, match="service_time"):
        gx.Resource("clerk", service_time=cast("Any", ("exponential", {"mean": -1})))


def test_autonomous_default_behavior_reports_and_stops() -> None:
    later_calls: list[float] = []
    model = gx.Model("report_default")
    source = model.add(gx.Input("source", message=Job, interarrival=1.0))
    sink = model.add(gx.Exit("sink"))
    result_node = model.add(gx.Autonomous("result"))
    later = model.add(gx.Autonomous("later", on_activate=lambda ctx: later_calls.append(ctx.now)))
    model.connect(source, sink).connect(sink).connect(result_node).connect(later)
    model.activate(source, at=0.0)
    model.activate(result_node, at=5.0)
    model.activate(later, at=10.0)

    result = model.run(seed=1, until=100.0)

    assert result.value("simulation.end_time") == 5.0
    assert result.value("result.reported_at") == 5.0
    assert later_calls == []
    assert result.value("source.generated") == 6
    assert result.metric("result.reported_at") is not None
    metric = result.metric("result.reported_at")
    assert metric is not None
    assert metric.unit == "time"


def test_custom_autonomous_callback_replaces_default_report_behavior() -> None:
    seen: list[float] = []
    model = gx.Model("custom_autonomous")
    source = model.add(gx.Input("source", message=Job))
    sink = model.add(gx.Exit("sink"))
    observer = model.add(gx.Autonomous("observer", on_activate=lambda ctx: seen.append(ctx.now)))
    model.connect(source, sink).connect(sink).connect(observer)
    model.activate(source, at=0.0)
    model.activate(observer, at=2.0)

    result = model.run(seed=1, until=5.0)

    assert seen == [2.0]
    assert result.value("simulation.end_time") == 5.0
    assert result.metric("observer.reported_at") is None
