"""Tests for scenario definitions, replications, seed policies, and provenance."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import multiprocessing as mp
import os
import pickle
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, cast

import pytest

import gliderx as gx
from examples.antithetic_queue import build_model as build_antithetic_model
from examples.bank_teller import build_model as build_bank_model
from examples.bureaucratic_system import build_model as build_bureaucratic_model
from examples.port_ships import build_model as build_port_model
from examples.queue_file import build_model as build_queue_file_model
from examples.queue_graph import build_model as build_queue_graph_model
from examples.simple_teller import build_model as build_simple_teller_model
from examples.three_queues import ThreeQueuesParameters
from examples.three_queues import build_model as build_three_queues_model
from gliderx.experiments import (
    HASH_ALGORITHM,
    MANIFEST_SCHEMA_VERSION,
    SCENARIO_SCHEMA_VERSION,
    ExperimentError,
    ReplicationDesign,
    ReplicationManifest,
    ResultReference,
    RunStatus,
    Scenario,
    ScenarioError,
    ScenarioModifiedError,
    SeedPolicy,
    SeedPolicyKind,
    StreamSeed,
    model_fingerprint,
    result_content_hash,
    run_scenario,
)
from gliderx.kernel import RandomStreams
from gliderx.spec.model import MAX_SEED


class Job(gx.Message):
    pass


class PicklableJob(gx.Message):
    pass


def build_test_model() -> gx.Model:
    """Small stochastic model with hook callbacks and two scenario inputs."""
    model = gx.Model(
        "scenario_test_model",
        description="Small test queue for scenario and provenance acceptance tests.",
    )
    model.add_input(
        "mean_interarrival",
        2.0,
        constraint=gx.Positive(),
        description="Mean exponential interarrival time.",
    )
    model.add_input(
        "service_time",
        1.0,
        constraint=gx.Positive(),
        description="Mean exponential service time.",
    )

    def arrive(ctx: gx.ModelContext) -> None:
        delay = ctx.stream("interarrival").exponential(
            cast("float", ctx.input("mean_interarrival"))
        )
        ctx.increment_metric(
            "arrivals.generated",
            1,
            initial=0,
            description="Generated jobs.",
        )
        ctx.send(ctx.create(Job))
        ctx.inter_activate(delay)

    def serve(ctx: gx.ModelContext, _job: gx.Message) -> float:
        return ctx.stream("service").exponential(cast("float", ctx.input("service_time")))

    arrivals = gx.Input("arrivals", on_activate=arrive)
    teller = gx.Resource("teller", capacity=1, service_time=serve)
    exit_node = gx.Exit("exit")
    model.add(arrivals)
    model.add(teller)
    model.add(exit_node)
    model.connect(arrivals, teller)
    model.connect(teller, exit_node)
    model.connect(exit_node)
    model.activate(arrivals, at=0.0)
    return model


def build_failing_model() -> gx.Model:
    """Model that fails for replications whose first uniform draw is below 0.5."""
    model = gx.Model("failing_model")

    def activate(ctx: gx.ModelContext) -> None:
        draw = ctx.stream("check").uniform()
        if draw < 0.5:
            raise RuntimeError(f"forced failure at draw {draw:.6f}")
        ctx.increment_metric(
            "successful_replications",
            1,
            initial=0,
            description="One for each successful callback activation.",
        )

    input_node = gx.Input("arrivals", on_activate=activate)
    model.add(input_node)
    model.connect(input_node)
    model.activate(input_node, at=0.0)
    return model


def build_cancelling_model(event: threading.Event) -> gx.Model:
    """Model whose first replication requests cancellation of later ones."""
    model = gx.Model("cancelling_model")

    def activate(ctx: gx.ModelContext) -> None:
        ctx.increment_metric("runs", 1, initial=0, description="Callback activations.")
        event.set()

    input_node = gx.Input("arrivals", on_activate=activate)
    model.add(input_node)
    model.connect(input_node)
    model.activate(input_node, at=0.0)
    return model


def build_picklable_model() -> gx.Model:
    """Declarative model that is pickleable for spawn-based process workers."""
    model = gx.Model("picklable_test_model")
    arrivals = gx.Input(
        "arrivals",
        message=PicklableJob,
        interarrival=gx.Distribution("exponential", mean=2.0),
    )
    teller = gx.Resource(
        "teller",
        capacity=1,
        service_time=gx.Distribution("exponential", mean=1.0),
    )
    exit_node = gx.Exit("exit")
    model.add(arrivals)
    model.add(teller)
    model.add(exit_node)
    model.connect(arrivals, teller)
    model.connect(teller, exit_node)
    model.connect(exit_node)
    model.activate(arrivals, at=0.0)
    return model


def test_seed_policy_derived_sequential_validation_and_canonical_dict() -> None:
    derived = SeedPolicy.derived(base_seed=42, namespace="study.a")
    assert derived.kind is SeedPolicyKind.DERIVED
    assert derived.algorithm == "sha256"
    assert derived.to_dict() == {
        "kind": "derived",
        "base_seed": 42,
        "namespace": "study.a",
    }
    seeds = [derived.seed_for(index) for index in range(5)]
    assert len(set(seeds)) == 5
    assert all(0 <= seed <= MAX_SEED for seed in seeds)
    assert seeds == [derived.seed_for(index) for index in range(5)]
    expected = int.from_bytes(
        hashlib.sha256(b"glider-x:seed-policy:derived:v1:study.a:42:3").digest()[:8],
        "big",
    )
    assert derived.seed_for(3) == expected
    assert SeedPolicy.derived(base_seed=43, namespace="study.a").seed_for(3) != expected
    assert SeedPolicy.derived(base_seed=42, namespace="study.b").seed_for(3) != expected

    sequential = SeedPolicy.sequential(base_seed=10, step=3)
    assert sequential.kind is SeedPolicyKind.SEQUENTIAL
    assert sequential.algorithm == "arithmetic"
    assert [sequential.seed_for(index) for index in range(4)] == [10, 13, 16, 19]
    assert sequential.to_dict() == {
        "kind": "sequential",
        "base_seed": 10,
        "step": 3,
    }
    assert SeedPolicy(kind="sequential", base_seed=5).seed_for(2) == 7

    with pytest.raises(ExperimentError, match="base_seed"):
        SeedPolicy.derived(base_seed=-1)
    with pytest.raises(ExperimentError, match="base_seed"):
        SeedPolicy.derived(base_seed=MAX_SEED + 1)
    with pytest.raises(ExperimentError, match="base_seed"):
        SeedPolicy.derived(base_seed=cast("Any", True))
    with pytest.raises(ExperimentError, match="step"):
        SeedPolicy.sequential(base_seed=1, step=0)
    with pytest.raises(ExperimentError, match="step"):
        SeedPolicy.sequential(base_seed=1, step=-2)
    with pytest.raises(ExperimentError, match="step"):
        SeedPolicy.sequential(base_seed=1, step=cast("Any", True))
    with pytest.raises(ExperimentError, match="namespace"):
        SeedPolicy.derived(namespace="Bad Namespace")
    with pytest.raises(ExperimentError, match="namespace"):
        SeedPolicy.derived(namespace=cast("Any", 5))
    with pytest.raises(ExperimentError, match="step"):
        SeedPolicy(kind="derived", base_seed=1, step=2)
    with pytest.raises(ExperimentError, match="namespace"):
        SeedPolicy(kind="sequential", base_seed=1, namespace="study")
    with pytest.raises(ExperimentError, match="kind"):
        SeedPolicy(kind=cast("Any", "unknown"))
    with pytest.raises(ExperimentError, match="non-negative"):
        derived.seed_for(-1)
    with pytest.raises(ExperimentError, match="non-negative"):
        derived.seed_for(cast("Any", True))
    with pytest.raises(ExperimentError, match="overflows"):
        SeedPolicy.sequential(base_seed=MAX_SEED, step=2).seed_for(1)

    design = ReplicationDesign(
        replications=3,
        seed_policy=SeedPolicy.sequential(base_seed=7, step=2),
    )
    assert design.root_seeds() == (7, 9, 11)
    assert design.seed_for(2) == 11
    assert design.to_dict() == {
        "replications": 3,
        "seed_policy": {"kind": "sequential", "base_seed": 7, "step": 2},
    }
    assert ReplicationDesign().replications == 1
    assert ReplicationDesign().root_seeds() == (SeedPolicy.derived().seed_for(0),)
    with pytest.raises(ExperimentError, match="outside"):
        design.seed_for(3)
    with pytest.raises(ExperimentError, match="non-negative"):
        design.seed_for(-1)
    for bad in (0, -1, True, 1.5):
        with pytest.raises(ExperimentError, match="Replication count"):
            ReplicationDesign(replications=cast("Any", bad))
    with pytest.raises(ExperimentError, match="seed_policy"):
        ReplicationDesign(seed_policy=cast("Any", "derived"))
    with pytest.raises(ExperimentError, match="overflows"):
        ReplicationDesign(
            replications=2,
            seed_policy=SeedPolicy.sequential(base_seed=MAX_SEED, step=1),
        )


def test_stream_seed_metadata_resolution_and_overrides() -> None:
    streams = RandomStreams(42)
    derived_info = streams.resolve_stream_seed("arrivals.interarrival")
    assert derived_info.key == "arrivals.interarrival"
    assert derived_info.antithetic is False
    assert derived_info.algorithm == "pcg64"
    assert derived_info.root_seed == 42
    assert derived_info.override_seed is None
    assert len(derived_info.spawn_key) == 4
    derived_anti = streams.resolve_stream_seed("arrivals.interarrival", antithetic=True)
    assert derived_anti.antithetic is True
    assert derived_anti.spawn_key == derived_info.spawn_key
    assert streams.resolved_streams() == ()

    normal = streams.stream("arrivals.interarrival")
    antithetic = streams.stream("arrivals.interarrival", antithetic=True)
    assert normal.uniform() >= 0.0
    assert antithetic.uniform() >= 0.0
    assert streams.resolved_streams() == (derived_info, derived_anti)
    assert derived_info.to_dict() == {
        "key": "arrivals.interarrival",
        "antithetic": False,
        "algorithm": "pcg64",
        "root_seed": 42,
        "override_seed": None,
        "spawn_key": list(derived_info.spawn_key),
    }

    overridden = RandomStreams(7, overrides={"clerk.service": 12345})
    info = overridden.resolve_stream_seed("clerk.service")
    assert info.root_seed == 7
    assert info.override_seed == 12345
    assert info.spawn_key == ()
    assert overridden.resolved_streams() == ()
    overridden.stream("clerk.service")
    assert overridden.resolved_streams() == (info,)

    with pytest.raises(TypeError, match="Model"):
        model_fingerprint(cast("Any", object()))
    with pytest.raises(TypeError, match="SimulationResult"):
        result_content_hash(cast("Any", object()))


def test_scenario_canonical_content_hashing_and_immutability() -> None:
    model = build_test_model()
    other_model = build_test_model()
    assert model_fingerprint(model) == model_fingerprint(other_model)
    assert len(model_fingerprint(model)) == 64

    labels = {"study": "baseline", "owner": "alice"}
    inputs = {"service_time": 1.5}
    scenario = Scenario(
        model,
        name="baseline_scenario",
        inputs=inputs,
        horizon=30.0,
        replications=4,
        seed_policy=SeedPolicy.derived(base_seed=7, namespace="test"),
        labels=labels,
    )
    equivalent = Scenario(
        other_model,
        name="baseline_scenario",
        inputs={"service_time": 1.5},
        horizon=30,
        design=ReplicationDesign(
            replications=4,
            seed_policy=SeedPolicy.derived(base_seed=7, namespace="test"),
        ),
        labels={"owner": "alice", "study": "baseline"},
    )
    assert scenario == equivalent
    assert hash(scenario) == hash(equivalent)
    assert scenario.content_hash == equivalent.content_hash == scenario.scenario_hash
    assert scenario.model_hash == model_fingerprint(model)
    assert scenario.model is model
    assert scenario.replications == 4
    assert scenario.seed_policy == SeedPolicy.derived(base_seed=7, namespace="test")
    assert scenario.design == equivalent.design
    assert scenario.inputs == {"mean_interarrival": 2.0, "service_time": 1.5}
    assert scenario.labels == {"owner": "alice", "study": "baseline"}
    assert scenario.to_dict() == {
        "schema_version": SCENARIO_SCHEMA_VERSION,
        "kind": "scenario",
        "name": "baseline_scenario",
        "model": {"name": "scenario_test_model", "hash": scenario.model_hash},
        "inputs": {"mean_interarrival": 2.0, "service_time": 1.5},
        "horizon": 30.0,
        "replications": 4,
        "seed_policy": {
            "kind": "derived",
            "base_seed": 7,
            "namespace": "test",
        },
        "labels": {"owner": "alice", "study": "baseline"},
    }
    assert scenario.content_hash == hashlib.sha256(scenario.canonical_json().encode()).hexdigest()
    assert json.loads(scenario.canonical_json()) == scenario.to_dict()
    assert json.loads(scenario.to_json()) == scenario.to_dict()

    # Source mappings are copied; returned snapshots cannot mutate the scenario.
    inputs["service_time"] = 99.0
    labels["study"] = "changed"
    assert scenario.inputs["service_time"] == 1.5
    assert scenario.labels["study"] == "baseline"
    snapshot = scenario.inputs
    snapshot["service_time"] = 77.0
    assert scenario.inputs["service_time"] == 1.5
    label_snapshot = scenario.labels
    label_snapshot["study"] = "changed"
    assert scenario.labels["study"] == "baseline"
    with pytest.raises(dataclasses.FrozenInstanceError):
        scenario.name = "other"

    scenario.verify()
    scenario.verify_model()
    tampered = Scenario(model, name="tampered_scenario", horizon=30.0)
    object.__setattr__(tampered, "horizon", 31.0)
    with pytest.raises(ScenarioModifiedError, match="content"):
        tampered.verify()

    variants = [
        Scenario(
            model,
            name="other_name",
            inputs={"service_time": 1.5},
            horizon=30.0,
            replications=4,
            seed_policy=SeedPolicy.derived(base_seed=7, namespace="test"),
            labels={"study": "baseline", "owner": "alice"},
        ),
        Scenario(
            model,
            name="baseline_scenario",
            inputs={"service_time": 2.0},
            horizon=30.0,
            replications=4,
            seed_policy=SeedPolicy.derived(base_seed=7, namespace="test"),
            labels={"study": "baseline", "owner": "alice"},
        ),
        Scenario(
            model,
            name="baseline_scenario",
            inputs={"service_time": 1.5},
            horizon=31.0,
            replications=4,
            seed_policy=SeedPolicy.derived(base_seed=7, namespace="test"),
            labels={"study": "baseline", "owner": "alice"},
        ),
        Scenario(
            model,
            name="baseline_scenario",
            inputs={"service_time": 1.5},
            horizon=30.0,
            replications=3,
            seed_policy=SeedPolicy.derived(base_seed=7, namespace="test"),
            labels={"study": "baseline", "owner": "alice"},
        ),
        Scenario(
            model,
            name="baseline_scenario",
            inputs={"service_time": 1.5},
            horizon=30.0,
            replications=4,
            seed_policy=SeedPolicy.derived(base_seed=8, namespace="test"),
            labels={"study": "baseline", "owner": "alice"},
        ),
        Scenario(
            model,
            name="baseline_scenario",
            inputs={"service_time": 1.5},
            horizon=30.0,
            replications=4,
            seed_policy=SeedPolicy.derived(base_seed=7, namespace="test"),
            labels={"study": "variant", "owner": "alice"},
        ),
    ]
    hashes = {scenario.content_hash}
    for variant in variants:
        assert variant.content_hash not in hashes
        hashes.add(variant.content_hash)

    # Mutating the bound model after scenario creation is detected.
    model.add_input("late_input", 3, constraint=gx.Positive())
    with pytest.raises(ScenarioModifiedError, match="modified"):
        scenario.verify()
    with pytest.raises(ScenarioModifiedError, match="modified"):
        run_scenario(scenario)


def test_scenario_validation_errors_and_model_fingerprint_examples() -> None:
    model = build_test_model()
    for bad_name in ("Bad Name", "1bad", ""):
        with pytest.raises(ScenarioError, match="snake_case"):
            Scenario(model, name=bad_name)
    for bad_horizon in (0.0, -1.0, float("nan"), float("inf"), True, "10"):
        with pytest.raises(ScenarioError, match="horizon"):
            Scenario(model, horizon=cast("Any", bad_horizon))
    # None is the valid no-horizon value.
    assert Scenario(model, horizon=None).horizon is None

    with pytest.raises(ScenarioError, match="Unknown scenario input"):
        Scenario(model, inputs={"missing": 1})
    with pytest.raises(ScenarioError, match="positive"):
        Scenario(model, inputs={"service_time": 0})
    with pytest.raises(ScenarioError, match="model"):
        Scenario(cast("Any", object()))
    with pytest.raises(ScenarioError, match="label"):
        Scenario(model, labels=cast("Any", {"bad key": "value"}))
    with pytest.raises(ScenarioError, match="label"):
        Scenario(model, labels=cast("Any", {"study": 5}))
    with pytest.raises(ScenarioError, match="labels"):
        Scenario(model, labels=cast("Any", [("study", "x")]))
    with pytest.raises(ScenarioError, match="either design"):
        Scenario(
            model,
            design=ReplicationDesign(),
            replications=2,
        )
    with pytest.raises(ScenarioError, match="design"):
        Scenario(model, design=cast("Any", object()))
    with pytest.raises(ScenarioError, match="seed_policy"):
        Scenario(model, seed_policy=cast("Any", object()))
    with pytest.raises(ScenarioError, match="replications"):
        Scenario(model, replications=cast("Any", True))
    with pytest.raises(ScenarioError, match="Replication count"):
        Scenario(model, replications=0)
    with pytest.raises(ScenarioError, match="overflows"):
        Scenario(
            model,
            replications=2,
            seed_policy=SeedPolicy.sequential(base_seed=MAX_SEED, step=1),
        )

    example_builders = (
        build_simple_teller_model,
        build_queue_file_model,
        build_queue_graph_model,
        build_bureaucratic_model,
        build_bank_model,
        build_port_model,
        lambda: build_three_queues_model(),
        build_antithetic_model,
    )
    for builder in example_builders:
        first = model_fingerprint(builder())
        second = model_fingerprint(builder())
        assert first == second
        assert len(first) == 64
    assert model_fingerprint(
        build_three_queues_model(ThreeQueuesParameters(service_a=4.0))
    ) != model_fingerprint(build_three_queues_model(ThreeQueuesParameters(service_a=5.0)))

    # Fingerprints change when a structural definition changes.
    fingerprint_model = build_test_model()
    before = model_fingerprint(fingerprint_model)
    fingerprint_model.add_trajectory("late_trajectory", unit="clients")
    assert model_fingerprint(fingerprint_model) != before


def test_run_manifest_result_references_stream_seeds_and_immutability() -> None:
    scenario = Scenario(
        build_test_model(),
        name="manifest_scenario",
        inputs={"mean_interarrival": 2.5, "service_time": 1.25},
        horizon=25.0,
        design=ReplicationDesign(
            replications=3,
            seed_policy=SeedPolicy.sequential(base_seed=100, step=2),
        ),
        labels={"experiment": "manifest"},
    )
    run = scenario.run()
    manifest = run.manifest
    seeds = scenario.design.root_seeds()
    expected_streams = tuple(
        StreamSeed(
            key=key,
            antithetic=False,
            algorithm="pcg64",
            root_seed=seed,
            override_seed=None,
            spawn_key=RandomStreams(seed).resolve_stream_seed(key).spawn_key,
        )
        for seed in seeds
        for key in ("arrivals.interarrival", "teller.service")
    )

    assert run.executor == "serial"
    assert run.status is RunStatus.COMPLETED
    assert run.scenario_name == "manifest_scenario"
    assert run.scenario_hash == scenario.content_hash
    assert run.model_name == "scenario_test_model"
    assert run.model_hash == scenario.model_hash
    assert len(run.replications) == 3
    assert len(run.results) == 3
    assert run.completed == run.replications
    assert run.failed == ()
    assert run.cancelled == ()
    scenario.verify()

    assert manifest.schema_version == MANIFEST_SCHEMA_VERSION
    assert manifest.engine_version == gx.__version__
    assert manifest.hash_algorithm == HASH_ALGORITHM
    assert manifest.rng_algorithm == "pcg64"
    assert manifest.model_name == "scenario_test_model"
    assert manifest.model_hash == scenario.model_hash
    assert manifest.scenario_name == "manifest_scenario"
    assert manifest.scenario_hash == scenario.content_hash
    assert manifest.input_items == scenario.input_items
    assert manifest.horizon == 25.0
    assert manifest.label_items == scenario.label_items
    assert manifest.design == scenario.design
    assert len(manifest.run_id) == 64
    assert [item.index for item in manifest.replications] == [0, 1, 2]
    assert [item.seed for item in manifest.replications] == list(seeds)
    assert manifest.seeds == seeds
    assert len(manifest.result_references) == 3

    for index, outcome in enumerate(run.replications):
        assert outcome.index == index
        assert outcome.seed == seeds[index]
        assert outcome.status is RunStatus.COMPLETED
        assert outcome.error is None
        assert outcome.result is not None
        result = outcome.result
        assert dict(result.metadata)["seed"] == seeds[index]
        assert dict(result.metadata)["model"] == "scenario_test_model"
        assert dict(result.metadata)["input.service_time"] == 1.25
        assert dict(result.metadata)["input.mean_interarrival"] == 2.5
        reference = outcome.result_reference
        assert reference is not None
        assert reference.run_id == manifest.run_id
        assert reference.scenario_hash == scenario.content_hash
        assert reference.model_hash == scenario.model_hash
        assert reference.replication_index == index
        assert reference.seed == seeds[index]
        assert reference.result_hash == result_content_hash(result)
        assert len(reference.result_hash) == 64
        expected_for_seed = tuple(
            item for item in expected_streams if item.root_seed == seeds[index]
        )
        assert outcome.stream_seeds == expected_for_seed
        assert [item.key for item in outcome.stream_seeds] == [
            "arrivals.interarrival",
            "teller.service",
        ]
        assert all(item.algorithm == "pcg64" for item in outcome.stream_seeds)
        assert all(item.override_seed is None for item in outcome.stream_seeds)
        assert all(len(item.spawn_key) == 4 for item in outcome.stream_seeds)
        expected_result = build_test_model().run(
            seed=seeds[index],
            until=25.0,
            inputs=scenario.inputs,
        )
        assert result == expected_result
        assert run.result(index) == result
        assert run.outcome(index) == outcome

    with pytest.raises(ExperimentError, match="no replication"):
        run.outcome(9)
    with pytest.raises(ExperimentError, match="non-negative"):
        run.outcome(-1)

    manifest_data = manifest.to_dict()
    assert set(manifest_data) == {
        "schema_version",
        "run_id",
        "engine_version",
        "hash_algorithm",
        "rng_algorithm",
        "model",
        "scenario",
        "inputs",
        "horizon",
        "labels",
        "replication_design",
        "replications",
    }
    assert manifest_data["model"] == {
        "name": "scenario_test_model",
        "hash": scenario.model_hash,
    }
    assert manifest_data["scenario"] == {
        "name": "manifest_scenario",
        "hash": scenario.content_hash,
    }
    assert manifest_data["inputs"] == {
        "mean_interarrival": 2.5,
        "service_time": 1.25,
    }
    assert manifest_data["labels"] == {"experiment": "manifest"}
    assert manifest_data["replication_design"] == {
        "replications": 3,
        "seed_policy": {"kind": "sequential", "base_seed": 100, "step": 2},
    }
    replication_data = cast("list[dict[str, object]]", manifest_data["replications"])
    assert len(replication_data) == 3
    assert set(replication_data[0]) == {
        "index",
        "seed",
        "status",
        "stream_seeds",
        "result_reference",
        "error",
    }
    stream_data = cast("list[dict[str, object]]", replication_data[0]["stream_seeds"])
    assert set(stream_data[0]) == {
        "key",
        "antithetic",
        "algorithm",
        "root_seed",
        "override_seed",
        "spawn_key",
    }
    reference_data = cast("dict[str, object]", replication_data[0]["result_reference"])
    assert set(reference_data) == {
        "run_id",
        "scenario_hash",
        "model_hash",
        "replication_index",
        "seed",
        "result_hash",
    }
    assert json.loads(manifest.to_json()) == manifest_data
    run_data = run.to_dict()
    assert set(run_data) == {"manifest", "executor", "results"}
    assert run_data["manifest"] == manifest_data
    assert run_data["executor"] == "serial"
    assert len(cast("list[object]", run_data["results"])) == 3
    assert json.loads(run.to_json()) == run_data

    # Repeated deterministic execution yields identical manifests, refs, and results.
    repeated = run_scenario(scenario)
    assert repeated == run
    assert repeated.manifest == manifest

    for obj, attribute in (
        (scenario, "name"),
        (run, "executor"),
        (manifest, "run_id"),
        (run.replications[0], "result"),
        (run.replications[0].manifest, "seed"),
        (run.replications[0].result_reference, "result_hash"),
    ):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(obj, attribute, "changed")

    # Validation helpers reject malformed provenance records.
    with pytest.raises(ExperimentError, match="lowercase hexadecimal"):
        ResultReference(
            run_id="r",
            scenario_hash="not-a-hash",
            model_hash=scenario.model_hash,
            replication_index=0,
            seed=0,
            result_hash="f" * 64,
        )
    with pytest.raises(ExperimentError, match="result_reference"):
        ReplicationManifest(index=0, seed=0, status=RunStatus.COMPLETED)
    with pytest.raises(ExperimentError, match="error"):
        ReplicationManifest(index=0, seed=0, status=RunStatus.FAILED)
    with pytest.raises(ExperimentError, match="result_reference"):
        ReplicationManifest(
            index=0,
            seed=0,
            status=RunStatus.CANCELLED,
            result_reference=run.replications[0].result_reference,
        )
    with pytest.raises(ExperimentError, match="result"):
        dataclasses.replace(run.replications[0], result=None)


def test_parallel_and_serial_replications_are_identical() -> None:
    scenario = Scenario(
        build_picklable_model(),
        name="parallel_scenario",
        horizon=20.0,
        replications=4,
        seed_policy=SeedPolicy.derived(base_seed=33),
    )
    serial = run_scenario(scenario, parallel=False)
    parallel = run_scenario(scenario, parallel=True, max_workers=2)
    if "fork" in mp.get_all_start_methods():
        assert parallel.executor == "process_fork"
    else:
        assert parallel.executor in {"process_spawn", "serial_fallback"}
    assert serial.executor == "serial"
    assert serial.status is RunStatus.COMPLETED
    assert parallel.status is RunStatus.COMPLETED
    assert serial.manifest == parallel.manifest
    assert serial == parallel
    assert serial.results == parallel.results
    assert serial.replications == parallel.replications
    assert [o.seed for o in serial.replications] == list(scenario.design.root_seeds())
    assert [o.status for o in serial.replications] == [RunStatus.COMPLETED] * 4
    assert all(
        o.result_reference == p.result_reference
        for o, p in zip(serial.replications, parallel.replications, strict=True)
    )
    assert serial.results[0] != serial.results[1]
    assert scenario.verify() is None

    # Scenario is pickleable when the model is pickleable; spawn workers can use it.
    restored = pickle.loads(pickle.dumps(scenario))
    assert restored == scenario
    assert restored.content_hash == scenario.content_hash
    assert restored.model_hash == scenario.model_hash

    # A scenario with nested callbacks still works via fork or serial fallback.
    hook_scenario = Scenario(
        build_test_model(),
        name="hook_parallel_scenario",
        horizon=15.0,
        replications=3,
        seed_policy=SeedPolicy.sequential(base_seed=3),
    )
    hook_serial = run_scenario(hook_scenario)
    hook_parallel = run_scenario(hook_scenario, parallel=True, max_workers=2)
    assert hook_parallel.manifest == hook_serial.manifest
    assert hook_parallel.results == hook_serial.results
    if "fork" in mp.get_all_start_methods():
        assert hook_parallel.executor == "process_fork"
    else:
        assert hook_parallel.executor in {"process_spawn", "serial_fallback"}

    with pytest.raises(ExperimentError, match="Scenario"):
        run_scenario(cast("Any", object()))
    for kwargs, message in (
        ({"parallel": cast("Any", 1)}, "parallel"),
        ({"parallel": True, "max_workers": 0}, "max_workers"),
        ({"parallel": True, "max_workers": -1}, "max_workers"),
        ({"parallel": True, "max_workers": True}, "max_workers"),
        ({"parallel": True, "max_workers": 1.5}, "max_workers"),
        ({"parallel": False, "max_workers": 0}, "max_workers"),
        ({"cancel_event": cast("Any", object())}, "cancel_event"),
    ):
        with pytest.raises(ExperimentError, match=message):
            run_scenario(scenario, **kwargs)


def test_failures_and_cancellations_are_reported_per_replication() -> None:
    failing_scenario = Scenario(
        build_failing_model(),
        name="failure_scenario",
        horizon=10.0,
        replications=4,
        seed_policy=SeedPolicy.sequential(base_seed=0),
    )
    serial = run_scenario(failing_scenario)
    statuses = [outcome.status for outcome in serial.replications]
    assert statuses == [
        RunStatus.COMPLETED,
        RunStatus.COMPLETED,
        RunStatus.FAILED,
        RunStatus.COMPLETED,
    ]
    assert serial.status is RunStatus.FAILED
    assert serial.manifest.status is RunStatus.FAILED
    failed = serial.failed
    assert len(failed) == 1
    failed_outcome = failed[0]
    assert failed_outcome.index == 2
    assert failed_outcome.error is not None
    assert "RuntimeError" in failed_outcome.error
    assert "forced failure" in failed_outcome.error
    assert failed_outcome.result is None
    assert failed_outcome.result_reference is None
    assert failed_outcome.stream_seeds == (
        StreamSeed(
            key="arrivals.check",
            antithetic=False,
            algorithm="pcg64",
            root_seed=2,
            override_seed=None,
            spawn_key=RandomStreams(2).resolve_stream_seed("arrivals.check").spawn_key,
        ),
    )
    assert len(serial.results) == 3
    assert len(serial.completed) == 3
    assert [outcome.index for outcome in serial.completed] == [0, 1, 3]
    assert serial.result(0).value("successful_replications") == 1
    with pytest.raises(ExperimentError, match="no result"):
        serial.result(2)
    failed_data = cast(
        "dict[str, object]",
        cast(
            "list[dict[str, object]]",
            serial.manifest.to_dict()["replications"],
        )[2],
    )
    assert failed_data["status"] == "failed"
    assert failed_data["result_reference"] is None
    assert failed_data["error"] == failed_outcome.error

    parallel = run_scenario(failing_scenario, parallel=True, max_workers=2)
    assert parallel.status is RunStatus.FAILED
    assert parallel.manifest == serial.manifest
    assert parallel.results == serial.results
    assert [o.status for o in parallel.replications] == statuses
    assert parallel.replications[2].error == failed_outcome.error

    # Pre-cancelled execution reports every replication as cancelled.
    cancelled_event = threading.Event()
    cancelled_event.set()
    valid_scenario = Scenario(
        build_test_model(),
        name="cancelled_scenario",
        horizon=10.0,
        replications=3,
        seed_policy=SeedPolicy.sequential(base_seed=10),
    )
    cancelled = run_scenario(valid_scenario, cancel_event=cancelled_event)
    assert cancelled.status is RunStatus.CANCELLED
    assert cancelled.manifest.status is RunStatus.CANCELLED
    assert cancelled.results == ()
    assert len(cancelled.cancelled) == 3
    assert all(outcome.status is RunStatus.CANCELLED for outcome in cancelled.replications)
    assert all(outcome.error is None for outcome in cancelled.replications)
    assert all(outcome.result is None for outcome in cancelled.replications)
    assert all(outcome.result_reference is None for outcome in cancelled.replications)
    assert all(outcome.stream_seeds == () for outcome in cancelled.replications)

    cancelled_parallel = run_scenario(
        valid_scenario,
        parallel=True,
        max_workers=2,
        cancel_event=cancelled_event,
    )
    assert cancelled_parallel.status is RunStatus.CANCELLED
    assert cancelled_parallel.manifest == cancelled.manifest
    assert cancelled_parallel.results == ()

    # Cancellation requested during the first serial replication preserves it and
    # cancels only replications that have not started.
    mid_event = threading.Event()
    mid_scenario = Scenario(
        build_cancelling_model(mid_event),
        name="partial_cancel_scenario",
        horizon=10.0,
        replications=3,
        seed_policy=SeedPolicy.sequential(base_seed=20),
    )
    partial = run_scenario(mid_scenario, cancel_event=mid_event)
    assert [outcome.status for outcome in partial.replications] == [
        RunStatus.COMPLETED,
        RunStatus.CANCELLED,
        RunStatus.CANCELLED,
    ]
    assert len(partial.results) == 1
    assert partial.result(0).value("runs") == 1
    assert partial.outcome(0).result_reference is not None
    assert partial.outcome(1).result_reference is None
    assert partial.status is RunStatus.CANCELLED


def test_model_and_scenario_hashes_are_stable_across_processes() -> None:
    from examples.simple_teller import SimpleTellerParameters

    model = build_simple_teller_model(SimpleTellerParameters(horizon=50.0))
    scenario = Scenario(
        model,
        name="cross_process_scenario",
        horizon=50.0,
        replications=2,
        seed_policy=SeedPolicy.derived(base_seed=12),
        labels={"mode": "cross-process"},
    )
    script = (
        "from examples.simple_teller import SimpleTellerParameters, build_model;"
        "from gliderx.experiments import Scenario, SeedPolicy, model_fingerprint;"
        "m = build_model(SimpleTellerParameters(horizon=50.0));"
        "s = Scenario(m, name='cross_process_scenario', horizon=50.0,"
        " replications=2, seed_policy=SeedPolicy.derived(base_seed=12),"
        " labels={'mode': 'cross-process'});"
        "print(model_fingerprint(m), s.content_hash, sep='|')"
    )
    repo_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    existing_path = env.get("PYTHONPATH")
    parts = [str(repo_root / "src"), str(repo_root)]
    if existing_path:
        parts.append(existing_path)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    model_hash, scenario_hash = completed.stdout.strip().split("|")
    assert model_hash == scenario.model_hash == model_fingerprint(model)
    assert scenario_hash == scenario.content_hash


def test_distribution_roundtrip_for_pickleable_experiment_models() -> None:
    distribution = gx.Distribution("exponential", mean=2.5)
    assert pickle.loads(pickle.dumps(distribution)) == distribution
    scenario = Scenario(
        build_picklable_model(),
        name="pickle_distribution_scenario",
        horizon=5.0,
        replications=1,
    )
    serialized = pickle.dumps(scenario)
    restored = pickle.loads(serialized)
    assert restored == scenario
    assert restored.content_hash == scenario.content_hash
