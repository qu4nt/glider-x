"""Property-based tests for resource FIFO service and capacity invariants."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from gliderx.kernel import (
    ExitNode,
    InputNode,
    NetworkRuntime,
    NodeContext,
    ResourceNode,
)
from tests.kernel.helpers import job_schema

ARRIVAL_TIMES = st.lists(st.integers(min_value=0, max_value=30), min_size=1, max_size=20)
SERVICE_TIME = 2.5


@settings(max_examples=75, deadline=None)
@given(ARRIVAL_TIMES)
def test_single_server_fifo_service_preserves_order_and_capacity(
    raw_arrivals: list[int],
) -> None:
    arrivals = sorted(float(value) for value in raw_arrivals)
    exits: list[tuple[float, int]] = []
    produced = 0

    def emit(ctx: NodeContext) -> None:
        nonlocal produced
        produced += 1
        ctx.send(ctx.create("job", {"service": float(produced), "priority": produced}))

    source = InputNode("source", on_activate=emit)
    resource = ResourceNode("clerk", capacity=1, service_time=SERVICE_TIME)
    exit_node = ExitNode(
        "exit",
        on_receive=lambda ctx, message: exits.append((ctx.now, message.id)),
    )
    network = NetworkRuntime(
        nodes=[source, resource, exit_node],
        messages=[job_schema()],
        connections={"exit": []},
    )
    for arrival in arrivals:
        network.schedule_activation("source", arrival)

    network.run()

    assert [message_id for _time, message_id in exits] == list(range(1, len(arrivals) + 1))
    exit_times = [time for time, _message_id in exits]
    expected_times: list[float] = []
    for index, arrival in enumerate(arrivals):
        if index == 0:
            expected_times.append(arrival + SERVICE_TIME)
        else:
            expected_times.append(max(arrival, expected_times[-1]) + SERVICE_TIME)
    assert exit_times == expected_times
    assert exit_times == sorted(exit_times)
    assert network.now == exit_times[-1]
    assert resource.in_use == 0.0
    assert resource.allocations == ()
    assert len(resource.entry_list) == 0
    assert len(resource.internal_list) == 0
    assert len(exit_node.entry_list) == 0
    assert network.scheduler.pending_count == 0
    assert produced == len(arrivals)
