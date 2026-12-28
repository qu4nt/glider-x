"""Serial and process-based replication execution with manifests and result refs."""

from __future__ import annotations

import contextlib
import multiprocessing as mp
import os
import pickle
from collections.abc import Sequence
from dataclasses import dataclass
from multiprocessing.connection import Connection
from multiprocessing.connection import wait as wait_connections
from typing import Any, cast

from gliderx.experiments.cancellation import CancelEvent
from gliderx.experiments.canonical import canonical_hash, result_content_hash
from gliderx.experiments.errors import ExperimentError
from gliderx.experiments.provenance import (
    ReplicationManifest,
    ReplicationOutcome,
    ResultReference,
    RunManifest,
    RunStatus,
    ScenarioRun,
)
from gliderx.experiments.scenario import Scenario
from gliderx.kernel.random import StreamSeed
from gliderx.kernel.results import SimulationResult

_RUN_ID_DOMAIN = "glider-x:run:v1"


@dataclass(frozen=True, slots=True)
class _WorkerPayload:
    index: int
    seed: int
    status: RunStatus
    result: SimulationResult | None
    stream_seeds: tuple[StreamSeed, ...]
    error: str | None


_fork_scenario: Scenario | None = None


def _engine_version() -> str:
    import gliderx

    return gliderx.__version__


def _error_text(exc: BaseException) -> str:
    message = str(exc)
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def _validate_max_workers(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ExperimentError(f"max_workers must be a positive integer or None, got {value!r}.")
    return value


def _validate_parallel(value: object) -> bool:
    if type(value) is not bool:
        raise ExperimentError(f"parallel must be a bool, got {value!r}.")
    return value


def _validate_cancel_event(value: object) -> CancelEvent | None:
    if value is None:
        return None
    checker = getattr(value, "is_set", None)
    if not callable(checker):
        raise ExperimentError("cancel_event must provide an is_set() method.")
    return cast("CancelEvent", value)


def _cancelled_payload(index: int, seed: int) -> _WorkerPayload:
    return _WorkerPayload(
        index=index,
        seed=seed,
        status=RunStatus.CANCELLED,
        result=None,
        stream_seeds=(),
        error=None,
    )


def _failed_payload(index: int, seed: int, error: str) -> _WorkerPayload:
    return _WorkerPayload(
        index=index,
        seed=seed,
        status=RunStatus.FAILED,
        result=None,
        stream_seeds=(),
        error=error,
    )


def _execute_replication_payload(
    scenario: Scenario,
    index: int,
    seed: int,
) -> _WorkerPayload:
    """Run one replication, converting failures into a per-replication payload."""
    session = None
    stream_seeds: tuple[StreamSeed, ...] = ()
    try:
        session = scenario.model.session(
            seed=seed,
            until=scenario.horizon,
            inputs=scenario.inputs,
            cleanup=False,
        )
        try:
            result = session.run()
        except Exception as exc:
            try:
                stream_seeds = session.resolved_stream_seeds
            except Exception:
                stream_seeds = ()
            return _WorkerPayload(
                index=index,
                seed=seed,
                status=RunStatus.FAILED,
                result=None,
                stream_seeds=stream_seeds,
                error=_error_text(exc),
            )
        stream_seeds = session.resolved_stream_seeds
        return _WorkerPayload(
            index=index,
            seed=seed,
            status=RunStatus.COMPLETED,
            result=result,
            stream_seeds=stream_seeds,
            error=None,
        )
    except Exception as exc:
        if session is not None:
            try:
                stream_seeds = session.resolved_stream_seeds
            except Exception:
                stream_seeds = ()
        return _WorkerPayload(
            index=index,
            seed=seed,
            status=RunStatus.FAILED,
            result=None,
            stream_seeds=stream_seeds,
            error=_error_text(exc),
        )
    finally:
        if session is not None:
            with contextlib.suppress(Exception):
                session.close()


def _run_serial(
    scenario: Scenario,
    seeds: Sequence[int],
    cancel_event: CancelEvent | None,
    *,
    executor: str,
) -> tuple[list[_WorkerPayload], str]:
    payloads: list[_WorkerPayload] = []
    for index, seed in enumerate(seeds):
        if cancel_event is not None and cancel_event.is_set():
            payloads.append(_cancelled_payload(index, seed))
        else:
            payloads.append(_execute_replication_payload(scenario, index, seed))
    return payloads, executor


def _fork_worker_entry(index: int, seed: int, connection: Connection) -> None:
    scenario = _fork_scenario
    if scenario is None:
        payload = _failed_payload(
            index,
            seed,
            "ExperimentError: forked worker has no active scenario.",
        )
    else:
        payload = _execute_replication_payload(scenario, index, seed)
    try:
        connection.send(payload)
    finally:
        connection.close()


def _spawn_worker_entry(
    scenario: Scenario,
    index: int,
    seed: int,
    connection: Connection,
) -> None:
    payload = _execute_replication_payload(scenario, index, seed)
    try:
        connection.send(payload)
    finally:
        connection.close()


def _receive_payload(
    connection: Connection,
    *,
    process: Any,
    index: int,
    seed: int,
) -> _WorkerPayload:
    try:
        raw: object = connection.recv()
    except EOFError:
        process.join(timeout=5.0)
        exitcode = process.exitcode
        return _failed_payload(
            index,
            seed,
            f"WorkerProcessError: worker exited with code {exitcode} before returning a result.",
        )
    except Exception as exc:
        process.join(timeout=5.0)
        return _failed_payload(
            index,
            seed,
            f"WorkerProcessError: could not read worker result: {_error_text(exc)}",
        )
    if not isinstance(raw, _WorkerPayload):
        return _failed_payload(
            index,
            seed,
            f"WorkerProcessError: worker returned invalid payload type {type(raw).__name__}.",
        )
    if raw.index != index or raw.seed != seed:
        return _failed_payload(
            index,
            seed,
            f"WorkerProcessError: worker returned replication "
            f"{raw.index}/{raw.seed}, expected {index}/{seed}.",
        )
    return raw


def _run_process_pool(
    scenario: Scenario,
    seeds: Sequence[int],
    cancel_event: CancelEvent | None,
    *,
    mode: str,
    max_workers: int,
) -> tuple[list[_WorkerPayload], str]:
    global _fork_scenario
    context: Any = mp.get_context(mode)
    process_factory: Any = context.Process
    active: dict[Connection, tuple[Any, int, int]] = {}
    pending: list[tuple[int, int]] = list(enumerate(seeds))
    collected: dict[int, _WorkerPayload] = {}
    worker_limit = max(1, min(max_workers, len(seeds)))
    if mode == "fork":
        _fork_scenario = scenario
    try:
        while pending or active:
            if cancel_event is not None and cancel_event.is_set():
                while pending:
                    index, seed = pending.pop(0)
                    collected[index] = _cancelled_payload(index, seed)
            while pending and len(active) < worker_limit:
                index, seed = pending.pop(0)
                receive_end, send_end = context.Pipe(duplex=False)
                if mode == "fork":
                    process = process_factory(
                        target=_fork_worker_entry,
                        args=(index, seed, send_end),
                    )
                else:
                    process = process_factory(
                        target=_spawn_worker_entry,
                        args=(scenario, index, seed, send_end),
                    )
                try:
                    process.start()
                except Exception as exc:
                    send_end.close()
                    receive_end.close()
                    collected[index] = _failed_payload(
                        index,
                        seed,
                        f"WorkerProcessError: could not start worker: {_error_text(exc)}",
                    )
                    continue
                send_end.close()
                active[receive_end] = (process, index, seed)
            if not active:
                continue
            ready = cast("list[Connection]", wait_connections(list(active), timeout=0.05))
            for connection in ready:
                process, index, seed = active.pop(connection)
                payload = _receive_payload(
                    connection,
                    process=process,
                    index=index,
                    seed=seed,
                )
                connection.close()
                process.join(timeout=5.0)
                collected[index] = payload
        payloads = [collected[index] for index in range(len(seeds))]
        return payloads, f"process_{mode}"
    finally:
        if mode == "fork":
            _fork_scenario = None
        for connection, (process, _index, _seed) in list(active.items()):
            with contextlib.suppress(Exception):
                connection.close()
            if process.is_alive():
                process.terminate()
            process.join(timeout=5.0)


def _select_parallel_mode(scenario: Scenario) -> str:
    try:
        mp.get_context("fork")
    except ValueError:
        pass
    else:
        return "fork"
    try:
        mp.get_context("spawn")
    except ValueError:
        return "fallback"
    try:
        pickle.dumps(scenario)
    except Exception:
        return "fallback"
    return "spawn"


def _run_id_for(scenario_hash: str, engine_version: str) -> str:
    return canonical_hash(
        {
            "domain": _RUN_ID_DOMAIN,
            "scenario_hash": scenario_hash,
            "engine_version": engine_version,
        }
    )


def _build_run(
    scenario: Scenario,
    payloads: Sequence[_WorkerPayload],
    executor: str,
) -> ScenarioRun:
    engine_version = _engine_version()
    run_id = _run_id_for(scenario.content_hash, engine_version)
    replications: list[ReplicationManifest] = []
    outcomes: list[ReplicationOutcome] = []
    for expected_index, payload in enumerate(payloads):
        if payload.index != expected_index:
            raise ExperimentError(
                f"Replication payload order mismatch at {expected_index}: got {payload.index}."
            )
        expected_seed = scenario.design.seed_for(expected_index)
        if payload.seed != expected_seed:
            raise ExperimentError(
                f"Replication {expected_index} seed {payload.seed} does not match "
                f"design seed {expected_seed}."
            )
        manifest_entry: ReplicationManifest
        if payload.status is RunStatus.COMPLETED:
            if payload.result is None:
                raise ExperimentError("Completed worker payload is missing its result.")
            reference = ResultReference(
                run_id=run_id,
                scenario_hash=scenario.content_hash,
                model_hash=scenario.model_hash,
                replication_index=payload.index,
                seed=payload.seed,
                result_hash=result_content_hash(payload.result),
            )
            manifest_entry = ReplicationManifest(
                index=payload.index,
                seed=payload.seed,
                status=RunStatus.COMPLETED,
                stream_seeds=payload.stream_seeds,
                result_reference=reference,
            )
            outcome = ReplicationOutcome(manifest=manifest_entry, result=payload.result)
        elif payload.status is RunStatus.FAILED:
            error = payload.error or "ExperimentError: replication failed without a message."
            manifest_entry = ReplicationManifest(
                index=payload.index,
                seed=payload.seed,
                status=RunStatus.FAILED,
                stream_seeds=payload.stream_seeds,
                result_reference=None,
                error=error,
            )
            outcome = ReplicationOutcome(manifest=manifest_entry, result=None)
        else:
            manifest_entry = ReplicationManifest(
                index=payload.index,
                seed=payload.seed,
                status=RunStatus.CANCELLED,
                stream_seeds=(),
                result_reference=None,
                error=None,
            )
            outcome = ReplicationOutcome(manifest=manifest_entry, result=None)
        replications.append(manifest_entry)
        outcomes.append(outcome)
    manifest = RunManifest(
        run_id=run_id,
        engine_version=engine_version,
        model_name=scenario.model.name,
        model_hash=scenario.model_hash,
        scenario_name=scenario.name,
        scenario_hash=scenario.content_hash,
        input_items=scenario.input_items,
        horizon=scenario.horizon,
        label_items=scenario.label_items,
        design=scenario.design,
        replications=tuple(replications),
    )
    return ScenarioRun(
        manifest=manifest,
        replications=tuple(outcomes),
        executor=executor,
    )


def run_scenario(
    scenario: Scenario,
    *,
    parallel: bool = False,
    max_workers: int | None = None,
    cancel_event: CancelEvent | None = None,
) -> ScenarioRun:
    """Run all designed replications of an immutable scenario.

    Args:
        scenario: Content-addressed :class:`Scenario` to execute.
        parallel: When true, execute replications in worker processes when
            possible. POSIX platforms with ``fork`` use forked worker
            processes that inherit the model. Platforms without ``fork`` use
            spawned processes when the scenario/model are picklable, and fall
            back to serial execution otherwise.
        max_workers: Maximum concurrent worker processes (positive integer;
            defaults to the available CPU count).
        cancel_event: Optional object with ``is_set()`` (for example
            :class:`threading.Event`). Cancellation is checked before each
            replication is dispatched; in-flight replications finish and their
            results are preserved while unstarted replications are reported as
            cancelled.

    Returns:
        Immutable :class:`ScenarioRun` with the complete manifest, stream-seed
        provenance, result references, and per-replication outcomes.
    """
    raw_scenario: object = cast("object", scenario)
    if not isinstance(raw_scenario, Scenario):
        raise ExperimentError(f"run_scenario() requires a Scenario, got {type(scenario).__name__}.")
    typed_scenario = raw_scenario
    parallel_enabled = _validate_parallel(parallel)
    validated_workers = _validate_max_workers(max_workers)
    cancellation = _validate_cancel_event(cancel_event)
    typed_scenario.verify()
    seeds = typed_scenario.design.root_seeds()
    if not parallel_enabled:
        payloads, executor = _run_serial(
            typed_scenario,
            seeds,
            cancellation,
            executor="serial",
        )
    else:
        mode = _select_parallel_mode(typed_scenario)
        if mode == "fallback":
            payloads, executor = _run_serial(
                typed_scenario,
                seeds,
                cancellation,
                executor="serial_fallback",
            )
        else:
            workers = (
                validated_workers
                if validated_workers is not None
                else min(32, max(1, os.cpu_count() or 1))
            )
            payloads, executor = _run_process_pool(
                typed_scenario,
                seeds,
                cancellation,
                mode=mode,
                max_workers=workers,
            )
    return _build_run(typed_scenario, payloads, executor)


__all__ = ["CancelEvent", "run_scenario"]
