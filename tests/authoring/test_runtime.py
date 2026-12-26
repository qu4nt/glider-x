"""Tests for running authoring models, contexts, sessions, and result access."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message, ModelContext, SimulationResult, SimulationSession


class Patient(Message):
    service: float
    priority: int = 1


class Recorder:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def on_event(self, event: Any) -> None:
        self.events.append(event)


def make_clinic() -> gx.Model:
    model = gx.Model("clinic")
    arrivals = model.add(
        gx.Input(
            "arrivals",
            message=Patient,
            payload=lambda ctx: Patient(service=ctx.rng.normal(3.8, 0.8)),
            interarrival=lambda ctx: ctx.rng.exponential(4.0),
        )
    )
    model.add(gx.Resource("teller", capacity=1, service_time=lambda ctx, patient: patient.service))
    model.add(gx.Exit("sink"))
    model.activate(arrivals, 0.0)
    return model


def test_simple_teller_runs_with_public_api_and_result_access() -> None:
    model = make_clinic()
    result = model.run(seed=42, until=1000.0)

    assert isinstance(result, SimulationResult)
    assert result.value("simulation.end_time") == 1000.0
    assert dict(result.metadata) == {"model": "clinic", "seed": 42}
    exit_count = result.value("exit.sink.count")
    assert isinstance(exit_count, int)
    assert exit_count > 100
    assert 0.0 <= cast("float", result.value("resource.teller.utilisation.mean")) <= 1.0
    assert cast("float", result.value("resource.teller.utilisation.mean")) > 0.5
    assert cast("float", result.value("queue.EL_teller.length.mean")) > 0.5
    assert cast("float", result.value("queue.EL_teller.wait.mean")) > 0.0
    assert cast("float", result.value("queue.IL_teller.wait.mean")) > 0.0
    assert cast("int", result.value("queue.EL_teller.wait.count")) >= exit_count
    assert cast("float", result.value("exit.sink.sojourn.mean")) > 0.0

    # Result is immutable and detached from later runs.
    with pytest.raises(FrozenInstanceError):
        result.metrics = ()  # type: ignore[misc]
    report = result.format_text(title="Simple Teller")
    assert report.startswith("Simple Teller\n\nMetrics:\n")
    assert "exit.sink.count" in report
    assert "resource.teller.utilisation.mean" in report


def test_runs_are_seeded_and_isolated() -> None:
    model = make_clinic()

    first = model.run(seed=42, until=500.0)
    second = model.run(seed=42, until=500.0)
    different = model.run(seed=43, until=500.0)

    assert first is not second
    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()


def test_session_cleanup_setting_and_single_use() -> None:
    model = make_clinic()
    expected = model.run(seed=42, until=500.0)

    auto = model.session(seed=42, until=500.0, cleanup=True)
    assert isinstance(auto, SimulationSession)
    assert not auto.closed
    auto_result = auto.run()
    assert auto_result.to_dict() == expected.to_dict()
    assert auto.closed
    auto.close()
    with pytest.raises(AuthoringError, match="closed"):
        auto.run()

    manual = model.session(seed=42, until=500.0, cleanup=False)
    manual_result = manual.run()
    assert manual_result.to_dict() == expected.to_dict()
    assert not manual.closed
    with pytest.raises(AuthoringError, match="already been run"):
        manual.run()
    manual.close()
    assert manual.closed
    manual.close()


def test_run_setting_validation() -> None:
    model = make_clinic()
    for seed in (-1, 2**64, True, 1.5):
        with pytest.raises(AuthoringError, match="seed"):
            model.run(seed=cast("Any", seed), until=10.0)
    for until in (0.0, -1.0, float("nan"), float("inf"), True):
        with pytest.raises(AuthoringError):
            model.run(seed=1, until=cast("Any", until))
    with pytest.raises(AuthoringError, match="cleanup"):
        model.run(seed=1, until=10.0, cleanup=cast("Any", "yes"))
    with pytest.raises(AuthoringError, match="Observer at index 0"):
        model.run(seed=1, until=10.0, observers=cast("Any", [object()]))


def test_input_hook_multi_target_copies_typed_views_and_custom_outputs() -> None:
    left_seen: list[tuple[Any, ...]] = []
    right_seen: list[tuple[Any, ...]] = []
    produced = 0
    delivered_snapshots: list[tuple[Any, ...]] = []

    def emit(ctx: ModelContext) -> None:
        nonlocal produced
        produced += 1
        assert ctx.node_name == "source"
        assert ctx.node is not None
        message = ctx.create(Patient, service=2.0, priority=produced)
        assert isinstance(message, Patient)
        assert message.id >= 1
        assert message.created_at == ctx.now
        delivered = ctx.send(message, targets=["left", "right"])
        assert len(delivered) == 2
        delivered_snapshots.append(
            tuple((item.id, item.root_id, item.parent_id, item.copy_index) for item in delivered)
        )
        delivered[0].priority = 99
        ctx.set_metric("last.priority", message.priority)
        ctx.observe("produced", float(produced))
        if produced < 2:
            ctx.schedule_after(3.0)

    def on_left(ctx: ModelContext, job: Message) -> None:
        assert isinstance(job, Patient)
        left_seen.append(
            (ctx.now, job.id, job.root_id, job.parent_id, job.copy_index, job.priority, job.service)
        )
        job.service = 7.5

    def on_right(ctx: ModelContext, job: Message) -> None:
        assert isinstance(job, Patient)
        right_seen.append(
            (ctx.now, job.id, job.root_id, job.parent_id, job.copy_index, job.priority, job.service)
        )

    model = gx.Model("fanout")
    source = model.add(gx.Input("source", on_activate=emit))
    left = model.add(gx.Exit("left", on_receive=on_left))
    right = model.add(gx.Exit("right", on_receive=on_right))
    model.connect(source, left, right).connect(left).connect(right)
    model.activate(source, 0.0)

    result = model.run(seed=1, until=10.0)

    assert produced == 2
    assert delivered_snapshots == [((2, 1, 1, 0), (3, 1, 1, 1)), ((5, 4, 4, 0), (6, 4, 4, 1))]
    assert left_seen == [
        (0.0, 2, 1, 1, 0, 99, 2.0),
        (3.0, 5, 4, 4, 0, 99, 2.0),
    ]
    assert right_seen == [
        (0.0, 3, 1, 1, 1, 1, 2.0),
        (3.0, 6, 4, 4, 1, 2, 2.0),
    ]
    assert result.value("last.priority") == 2
    assert result.value("exit.left.count") == 2
    assert result.value("exit.right.count") == 2
    trajectory = result.trajectory("produced")
    assert trajectory is not None
    assert trajectory.times == (0.0, 3.0)
    assert trajectory.values == (1.0, 2.0)


def test_exit_hook_can_forward_live_typed_message_or_destroy_it() -> None:
    received: list[tuple[float, int, object, int]] = []
    destroyed: list[int] = []

    def emit(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Patient, service=2.0, priority=1))
        ctx.send(ctx.create(Patient, service=2.0, priority=2))

    def forward(ctx: ModelContext, job: Message) -> None:
        assert isinstance(job, Patient)
        if job.priority == 1:
            job.service = job.service + 1.0
            ctx.send(job)
        else:
            destroyed.append(job.id)

    model = gx.Model("forwarding")
    source = model.add(gx.Input("source", on_activate=emit))
    router = model.add(gx.Exit("router", on_receive=forward))
    sink = model.add(
        gx.Exit(
            "sink",
            on_receive=lambda ctx, job: received.append(
                (ctx.now, job.id, cast("Patient", job).service, cast("Patient", job).priority)
            ),
        )
    )
    model.connect(source, router).connect(router, sink).connect(sink)
    model.activate(source, 0.0)

    result = model.run(seed=1, until=1.0)

    assert received == [(0.0, 1, 3.0, 1)]
    assert destroyed == [2]
    assert result.value("exit.router.count") == 2
    assert result.value("exit.sink.count") == 1
    assert cast("float", result.value("exit.router.sojourn.mean")) == 0.0


def _service_model(service_callback: Any) -> gx.Model:
    model = gx.Model("service")
    source = model.add(
        gx.Input(
            "source",
            message=Patient,
            payload=Patient(service=2.0),
            interarrival=10.0,
        )
    )
    model.add(gx.Resource("clerk", service_time=service_callback))
    model.add(gx.Exit("sink"))
    model.activate(source, 0.0)
    return model


def test_resource_service_can_use_ctx_stay_or_return_a_duration() -> None:
    def via_stay(ctx: ModelContext, patient: Message) -> None:
        assert isinstance(patient, Patient)
        ctx.stay(patient.service)

    def via_return(ctx: ModelContext, patient: Message) -> float:
        assert isinstance(patient, Patient)
        return patient.service

    for callback in (via_stay, via_return):
        result = _service_model(callback).run(seed=1, until=5.0)
        assert result.value("exit.sink.count") == 1
        assert result.value("exit.sink.sojourn.mean") == pytest.approx(2.0)
        assert result.value("resource.clerk.admitted") == 1
        assert result.value("resource.clerk.departed") == 1
        assert result.value("resource.clerk.allocated_time") == pytest.approx(2.0)


def test_ctx_stay_errors() -> None:
    def both(ctx: ModelContext, patient: Message) -> float:
        ctx.stay(1.0)
        return 1.0

    with pytest.raises(AuthoringError, match=r"cannot both return a duration and call ctx\.stay"):
        _service_model(both).run(seed=1, until=5.0)

    def neither(ctx: ModelContext, patient: Message) -> None:
        return None

    with pytest.raises(AuthoringError, match=r"must return a duration or call ctx\.stay"):
        _service_model(neither).run(seed=1, until=5.0)

    def twice(ctx: ModelContext, patient: Message) -> None:
        ctx.stay(1.0)
        ctx.stay(2.0)

    with pytest.raises(AuthoringError, match="only be called once"):
        _service_model(twice).run(seed=1, until=5.0)

    def negative(ctx: ModelContext, patient: Message) -> None:
        ctx.stay(-1.0)

    with pytest.raises(AuthoringError, match="stay duration"):
        _service_model(negative).run(seed=1, until=5.0)

    def invalid_return(ctx: ModelContext, patient: Message) -> object:
        return "slow"

    with pytest.raises(AuthoringError, match="service_time return value"):
        _service_model(invalid_return).run(seed=1, until=5.0)

    def invalid_return_negative(ctx: ModelContext, patient: Message) -> object:
        return -1.0

    with pytest.raises(AuthoringError, match="service_time return value"):
        _service_model(invalid_return_negative).run(seed=1, until=5.0)


def test_ctx_stay_outside_resource_callback_is_rejected() -> None:
    def in_input(ctx: ModelContext) -> None:
        ctx.stay(1.0)

    model = gx.Model("bad_stay")
    source = model.add(gx.Input("source", on_activate=in_input))
    sink = model.add(gx.Exit("sink", on_receive=lambda ctx, job: ctx.stay(1.0)))
    model.connect(source, sink).connect(sink)
    model.activate(source, 0.0)

    with pytest.raises(AuthoringError, match="only valid inside a Resource"):
        model.run(seed=1, until=1.0)

    model2 = gx.Model("bad_stay_exit")
    source2 = model2.add(gx.Input("source", message=Patient, payload=Patient(service=2.0)))
    sink2 = model2.add(gx.Exit("sink", on_receive=lambda ctx, job: ctx.stay(1.0)))
    model2.connect(source2, sink2).connect(sink2)
    model2.activate(source2, 0.0)
    with pytest.raises(AuthoringError, match="only valid inside a Resource"):
        model2.run(seed=1, until=1.0)


def test_context_rng_and_stream_keys_are_seeded_and_node_relative() -> None:
    keys: list[tuple[str, str, str, bool]] = []
    values: list[tuple[float, float, float]] = []

    def emit(ctx: ModelContext) -> None:
        aux = ctx.stream("aux")
        anti = ctx.stream("aux", antithetic=True)
        keys.append((ctx.rng.key, aux.key, anti.key, anti.antithetic))
        normal_value = ctx.rng.normal(0.0, 1.0)
        uniform_value, antithetic_value = aux.uniform(), anti.uniform()
        values.append((normal_value, uniform_value, antithetic_value))
        ctx.set_metric("sample.normal", normal_value)

    model = gx.Model("randomness")
    source = model.add(gx.Input("source", on_activate=emit))
    sink = model.add(gx.Exit("sink"))
    model.connect(source, sink).connect(sink)
    model.activate(source, 0.0)

    first = model.run(seed=11, until=2.0)
    first_values = list(values)
    values.clear()
    second = model.run(seed=11, until=2.0)
    assert values == first_values
    assert first.to_dict()["metrics"] == second.to_dict()["metrics"]
    values.clear()
    different = model.run(seed=12, until=2.0)
    assert values != first_values
    assert first.to_dict()["metrics"] != different.to_dict()["metrics"]
    assert keys == [("source", "source.aux", "source.aux", True)] * 3
    normal_value, uniform_value, antithetic_value = first_values[0]
    assert normal_value != 0.0 or uniform_value != 0.0
    assert uniform_value + antithetic_value == pytest.approx(1.0)


def test_user_observers_and_auto_statistics_coexist() -> None:
    recorder = Recorder()
    model = gx.Model("observed")
    source = model.add(
        gx.Input(
            "source",
            message=Patient,
            payload=Patient(service=2.0),
            interarrival=5.0,
        )
    )
    model.add(gx.Resource("clerk", service_time=lambda ctx, job: 1.0))
    model.add(gx.Exit("sink"))
    model.activate(source, 0.0)

    result = model.run(seed=2, until=7.0, observers=[recorder])

    assert len(recorder.events) > 0
    assert [event.time for event in recorder.events] == sorted(
        event.time for event in recorder.events
    )
    assert result.value("exit.sink.count") == 2
    assert result.value("resource.clerk.admitted") == 2


def test_runtime_payload_and_routing_authoring_errors() -> None:
    def bad_payload(ctx: ModelContext) -> object:
        return 42

    model = gx.Model("bad_payload")
    source = model.add(gx.Input("source", message=Patient, payload=bad_payload, interarrival=1.0))
    sink = model.add(gx.Exit("sink"))
    model.connect(source, sink).connect(sink)
    model.activate(source, 0.0)
    with pytest.raises(AuthoringError, match="payload callback must return Patient"):
        model.run(seed=1, until=5.0)

    def bad_delay(ctx: ModelContext) -> float:
        return -1.0

    model = gx.Model("bad_delay")
    source = model.add(
        gx.Input(
            "source",
            message=Patient,
            payload=Patient(service=1.0),
            interarrival=bad_delay,
        )
    )
    sink = model.add(gx.Exit("sink"))
    model.connect(source, sink).connect(sink)
    model.activate(source, 0.0)
    with pytest.raises(AuthoringError, match="interarrival"):
        model.run(seed=1, until=5.0)

    model = gx.Model("bad_send")
    source = model.add(
        gx.Input(
            "source",
            on_activate=lambda ctx: ctx.send(Patient(service=1.0)),
        )
    )
    sink = model.add(gx.Exit("sink"))
    model.connect(source, sink).connect(sink)
    model.activate(source, 0.0)
    with pytest.raises(AuthoringError, match="template, not a live message"):
        model.run(seed=1, until=1.0)

    model = gx.Model("unknown_target")
    source = model.add(
        gx.Input(
            "source",
            on_activate=lambda ctx: ctx.send(ctx.create(Patient, service=1.0), "ghost"),
        )
    )
    sink = model.add(gx.Exit("sink"))
    model.connect(source, sink).connect(sink)
    model.activate(source, 0.0)
    with pytest.raises(AuthoringError, match="no node named 'ghost'"):
        model.run(seed=1, until=1.0)


def test_zero_time_run_is_reported_clearly_and_validate_does_not_execute_hooks() -> None:
    def explode(ctx: ModelContext) -> None:
        raise RuntimeError("hook should not run during validation")

    model = gx.Model("zero_time")
    source = model.add(
        gx.Input("source", message=Patient, payload=Patient(service=2.0), interarrival=5.0)
    )
    model.add(gx.Resource("clerk", service_time=lambda ctx, job: explode(ctx)))
    model.add(gx.Exit("sink"))
    model.activate(source, 0.0)

    model.validate()

    def failing_hook(ctx: ModelContext) -> None:
        raise RuntimeError("boom")

    model2 = gx.Model("failing")
    source2 = model2.add(gx.Input("source", on_activate=failing_hook))
    sink2 = model2.add(gx.Exit("sink"))
    model2.connect(source2, sink2).connect(sink2)
    model2.activate(source2, 0.0)
    model2.validate()
    with pytest.raises(RuntimeError, match="boom"):
        model2.run(seed=1, until=2.0)

    model3 = gx.Model("instant")
    source3 = model3.add(gx.Input("source", message=Patient, payload=Patient(service=1.0)))
    sink3 = model3.add(gx.Exit("sink"))
    model3.connect(source3, sink3).connect(sink3)
    model3.activate(source3, 0.0)
    with pytest.raises(AuthoringError, match="simulation time 0"):
        model3.run(seed=1)


def test_context_helpers_for_queue_length_metrics_and_end_simulation() -> None:
    received: list[int] = []
    later_calls: list[str] = []
    holder: dict[str, gx.Exit] = {}

    def emit(ctx: ModelContext) -> None:
        assert ctx.queue_length(holder["sink"]) == 0
        ctx.increment_metric("count", 2, unit="items", description="Number of items")
        ctx.increment_metric("count", 1)
        ctx.set_metric("note", "hello")
        assert ctx.get_metric("count") == 3
        assert ctx.get_metric("missing", "fallback") == "fallback"
        ctx.send(ctx.create(Patient, service=1.0))
        ctx.send(ctx.create(Patient, service=1.0))
        assert ctx.queue_length("sink") == 2

    def finish(ctx: ModelContext) -> None:
        ctx.set_metric("finished.at", ctx.now)
        ctx.end_simulation()

    model = gx.Model("ctx_helpers")
    source = model.add(gx.Input("source", on_activate=emit))
    sink = model.add(
        gx.Exit(
            "sink",
            on_receive=lambda ctx, job: received.append(job.id),
        )
    )
    holder["sink"] = sink
    finisher = model.add(gx.Autonomous("finish", on_activate=finish))
    later = model.add(gx.Autonomous("later", on_activate=lambda ctx: later_calls.append("later")))
    model.connect(source, sink).connect(sink).connect(finisher).connect(later)
    model.activate(source, 0.0)
    model.activate(finisher, 1.0)
    model.activate(later, 2.0)

    result = model.run(seed=1, until=5.0)

    assert received == [1, 2]
    assert later_calls == []
    assert result.value("count") == 3
    count_metric = result.metric("count")
    assert count_metric is not None
    assert count_metric.unit == "items"
    assert count_metric.description == "Number of items"
    assert result.value("note") == "hello"
    assert result.value("finished.at") == 1.0
    assert result.value("simulation.end_time") == 1.0
    assert result.value("exit.sink.count") == 2


def test_context_metric_and_queue_length_helpers_validate_errors() -> None:
    model = gx.Model("helper_errors")
    source = model.add(
        gx.Input(
            "source",
            on_activate=lambda ctx: ctx.queue_length("observer"),
        )
    )
    observer = model.add(gx.Autonomous("observer"))
    model.connect(source).connect(observer)
    model.activate(source, 0.0)
    with pytest.raises(AuthoringError, match="no entry list"):
        model.run(seed=1, until=2.0)

    model = gx.Model("increment_errors")
    source = model.add(
        gx.Input(
            "source",
            on_activate=lambda ctx: (
                ctx.set_metric("label", "text"),
                ctx.increment_metric("label"),
            ),
        )
    )
    observer = model.add(gx.Autonomous("observer"))
    model.connect(source).connect(observer)
    model.activate(source, 0.0)
    with pytest.raises(AuthoringError, match="not numeric"):
        model.run(seed=1, until=2.0)

    model = gx.Model("increment_value_errors")
    source = model.add(
        gx.Input(
            "source",
            on_activate=lambda ctx: ctx.increment_metric("count", cast("Any", float("nan"))),
        )
    )
    observer = model.add(gx.Autonomous("observer"))
    model.connect(source).connect(observer)
    model.activate(source, 0.0)
    with pytest.raises(AuthoringError, match="Metric increment"):
        model.run(seed=1, until=2.0)
