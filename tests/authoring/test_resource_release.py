"""Tests for custom resource release callbacks in the authoring API."""

from __future__ import annotations

from typing import Any, cast

import pytest

import gliderx as gx
from gliderx import AuthoringError, Message, ModelContext
from gliderx.kernel import NodeStateError


class Job(Message):
    service: float = 1.0
    priority: int = 1
    label: str = "standard"


def test_release_hook_validation_and_context_errors() -> None:
    with pytest.raises(AuthoringError, match="on_release"):
        gx.Resource("clerk", on_release=cast("Any", 5))

    model = gx.Model("bad_hold")
    model.add(gx.Exit("sink"))
    model.add(gx.Autonomous("bad", on_activate=lambda ctx: ctx.hold_resource_release()))
    model.activate("bad", at=0.0)
    with pytest.raises(NodeStateError, match="only valid inside a Resource on_release"):
        model.run(seed=1, until=1.0)

    wrong_target = gx.Model("wrong_release_target")
    wrong_target.add(gx.Exit("sink"))
    wrong_target.add(gx.Autonomous("bad", on_activate=lambda ctx: ctx.release_resource("sink")))
    wrong_target.activate("bad", at=0.0)
    with pytest.raises(NodeStateError, match="not a Resource"):
        wrong_target.run(seed=1, until=1.0)

    unknown_target = gx.Model("unknown_release_target")
    unknown_target.add(gx.Exit("sink"))
    unknown_target.add(gx.Autonomous("bad", on_activate=lambda ctx: ctx.release_resource("ghost")))
    unknown_target.activate("bad", at=0.0)
    with pytest.raises(AuthoringError, match="has no node named 'ghost'"):
        unknown_target.run(seed=1, until=1.0)

    bad_amount = gx.Model("bad_amount")
    bad_amount.add(gx.Exit("sink"))
    bad_amount.add(gx.Autonomous("bad", on_activate=lambda ctx: ctx.release_resource("sink", -1.0)))
    bad_amount.activate("bad", at=0.0)
    with pytest.raises(AuthoringError, match="release amount"):
        bad_amount.run(seed=1, until=1.0)


def test_authoring_release_hook_can_modify_and_route_before_free() -> None:
    seen: list[tuple[float, float, float, float, int]] = []
    alternate_seen: list[tuple[float, int, str]] = []
    main_seen: list[tuple[float, int]] = []

    def release(ctx: ModelContext, message: Message) -> None:
        job = cast("Job", message)
        seen.append(
            (
                ctx.now,
                ctx.resource_in_use(),
                ctx.resource_available(),
                ctx.held_resource_capacity(),
                job.priority,
            )
        )
        job.priority = 5
        job.label = "vip"
        ctx.send(job, "alternate")

    model = gx.Model("custom_release")
    source = model.add(
        gx.Input(
            "source",
            on_activate=lambda ctx: ctx.send(ctx.create(Job, service=2.0, priority=1)),
        )
    )
    clerk = model.add(gx.Resource("clerk", capacity=1, service_time=2.0, on_release=release))
    alternate = model.add(
        gx.Exit(
            "alternate",
            on_receive=lambda ctx, message: alternate_seen.append(
                (ctx.now, cast("Job", message).priority, cast("Job", message).label)
            ),
        )
    )
    main = model.add(
        gx.Exit(
            "main",
            on_receive=lambda ctx, message: main_seen.append((ctx.now, message.id)),
        )
    )
    model.connect(source, clerk).connect(clerk, main).connect(alternate).connect(main)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=4.0)

    assert seen == [(2.0, 1.0, 0.0, 0.0, 1)]
    assert alternate_seen == [(2.0, 5, "vip")]
    assert main_seen == []
    assert result.value("resource.clerk.admitted") == 1
    assert result.value("resource.clerk.departed") == 1
    assert result.value("resource.clerk.active") == 0
    assert result.value("resource.clerk.in_use.final") == 0.0
    assert result.value("resource.clerk.allocated_time") == pytest.approx(2.0)


def test_authoring_release_hook_adjustment_without_send_keeps_default_route() -> None:
    seen: list[tuple[float, str]] = []

    def release(ctx: ModelContext, message: Message) -> None:
        del ctx
        cast("Job", message).label = "vip"

    model = gx.Model("release_default")
    source = model.add(
        gx.Input(
            "source",
            on_activate=lambda ctx: ctx.send(ctx.create(Job, service=2.0, priority=1)),
        )
    )
    clerk = model.add(gx.Resource("clerk", capacity=1, service_time=2.0, on_release=release))
    sink = model.add(
        gx.Exit(
            "sink",
            on_receive=lambda ctx, message: seen.append((ctx.now, cast("Job", message).label)),
        )
    )
    model.connect(source, clerk).connect(clerk, sink).connect(sink)
    model.activate(source, at=0.0)

    result = model.run(seed=1, until=3.0)
    assert seen == [(2.0, "vip")]
    assert result.value("resource.clerk.active") == 0


def test_authoring_release_hook_holds_and_releases_capacity_later() -> None:
    exits: list[tuple[float, int, int]] = []
    held_seen: list[tuple[object, ...]] = []
    controller_seen: list[tuple[object, ...]] = []

    def release(ctx: ModelContext, message: Message) -> None:
        job = cast("Job", message)
        if job.priority == 1:
            ctx.hold_resource_release()
        ctx.send(job, "alternate")

    def send_first(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job, service=1.0, priority=1))
        ctx.schedule_after(0.5)

    def send_second(ctx: ModelContext) -> None:
        ctx.send(ctx.create(Job, service=1.0, priority=2))

    calls = 0

    def schedule(ctx: ModelContext) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            send_first(ctx)
        else:
            send_second(ctx)

    def observe_held(ctx: ModelContext) -> None:
        held_seen.append(
            (
                ctx.now,
                ctx.resource_in_use("clerk"),
                ctx.resource_available("clerk"),
                ctx.held_resource_capacity("clerk"),
                ctx.list_length("EL_clerk"),
            )
        )

    def controller(ctx: ModelContext) -> None:
        controller_seen.append(
            (
                "before",
                ctx.now,
                ctx.resource_in_use("clerk"),
                ctx.held_resource_capacity("clerk"),
                ctx.resource_available("clerk"),
            )
        )
        freed = ctx.release_resource("clerk")
        controller_seen.append(
            (
                "released",
                freed,
                ctx.resource_in_use("clerk"),
                ctx.held_resource_capacity("clerk"),
                ctx.resource_available("clerk"),
            )
        )

    model = gx.Model("hold_release")
    source = model.add(gx.Input("source", on_activate=schedule))
    clerk = model.add(gx.Resource("clerk", capacity=1, service_time=1.0, on_release=release))
    alternate = model.add(
        gx.Exit(
            "alternate",
            on_receive=lambda ctx, message: exits.append(
                (ctx.now, message.id, cast("Job", message).priority)
            ),
        )
    )
    observer = model.add(gx.Autonomous("observer", on_activate=observe_held))
    controller_node = model.add(gx.Autonomous("controller", on_activate=controller))
    model.connect(source, clerk).connect(clerk, alternate).connect(alternate)
    model.connect(observer).connect(controller_node)
    model.activate(source, at=0.0)
    model.activate(observer, at=1.5)
    model.activate(controller_node, at=2.0)

    result = model.run(seed=1, until=4.0)

    assert held_seen == [(1.5, 1.0, 0.0, 1.0, 1)]
    assert controller_seen == [
        ("before", 2.0, 1.0, 1.0, 0.0),
        ("released", 1.0, 0.0, 0.0, 1.0),
    ]
    assert exits == [(1.0, 1, 1), (3.0, 2, 2)]
    assert result.value("resource.clerk.admitted") == 2
    assert result.value("resource.clerk.departed") == 2
    assert result.value("resource.clerk.active") == 0
    assert result.value("resource.clerk.in_use.mean") == pytest.approx(3.0 / 4.0)
    assert result.value("resource.clerk.allocated_time") == pytest.approx(3.0)
    assert result.value("queue.EL_clerk.entries") == 2
    assert result.value("queue.EL_clerk.length.final") == 0
