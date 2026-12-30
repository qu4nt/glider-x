"""Tests for the tidy result store, alignment, exports, and schema."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

import gliderx as gx
from gliderx import (
    ALIGNED_TRAJECTORY_COLUMNS,
    BUILTIN_TABLE_COLUMNS,
    ID_COLUMNS,
    METRIC_COLUMNS,
    REPLICATION_COLUMNS,
    RESULT_STORE_KIND,
    RESULT_STORE_SCHEMA_VERSION,
    TRAJECTORY_COLUMNS,
    ResultStore,
    ResultStoreError,
    StoreRun,
    align_trajectories,
    export_result_store,
    export_result_store_csv,
    export_result_store_json,
    export_result_store_parquet,
    load_result_store,
    load_result_store_csv,
    load_result_store_json,
    load_result_store_parquet,
)
from gliderx.experiments import Scenario, ScenarioRun, SeedPolicy, run_scenario
from gliderx.kernel import ResultTable
from gliderx.metrics import MetricCatalogueError
from gliderx.schemas import schema_document, schema_documents


def _build_model() -> gx.Model:
    model = gx.Model("store_model")
    model.add_metric("balance", description="Account balance.", unit="currency")
    model.add_metric("flag", description="Boolean flag.", unit="boolean")
    model.add_metric("note", description="Numeric-looking note.", unit="label")
    model.add_metric("optional_note", description="Optional note.", unit=None)
    model.add_metric("float_value", description="Floating-point value.", unit="ratio")
    model.add_trajectory("fast", unit="items", description="Fast trajectory samples.")
    model.add_trajectory("slow", unit="items", description="Slow trajectory sample.")
    model.add_table_recorder(
        "events",
        ("kind", "amount", "flag", "optional"),
        description="Recorded events.",
    )

    def finish(ctx: gx.ModelContext) -> None:
        ctx.increment_metric("balance", 5, initial=0)
        ctx.set_metric("flag", True)
        ctx.set_metric("note", "123")
        ctx.set_metric("optional_note", None)
        ctx.set_metric("float_value", 0.1 + 0.2)
        ctx.sample("fast", 10.0)
        ctx.record_row(
            "events",
            {"kind": "alpha", "amount": 2, "flag": True, "optional": None},
        )
        ctx.record_row(
            "events",
            {"kind": "beta", "amount": -1.5, "flag": False, "optional": "123"},
        )
        ctx.record_row(
            "events",
            {"kind": "gamma", "amount": "123", "flag": True, "optional": 0.0},
        )

    def later(ctx: gx.ModelContext) -> None:
        ctx.sample("fast", 11.0)
        ctx.sample("slow", 20.0)

    finish_node = model.add(gx.Autonomous("finish", on_activate=finish))
    later_node = model.add(gx.Autonomous("later", on_activate=later))
    model.activate(finish_node, at=1.0)
    model.activate(later_node, at=2.0)
    return model


def _make_run(
    *,
    scenario_name: str = "baseline",
    base_seed: int = 1,
    replications: int = 2,
) -> tuple[gx.Model, ScenarioRun]:
    model = _build_model()
    scenario = Scenario(
        model,
        name=scenario_name,
        horizon=4.0,
        replications=replications,
        seed_policy=SeedPolicy.sequential(base_seed=base_seed),
        labels={"site": "main"},
    )
    return model, run_scenario(scenario)


def _make_store() -> tuple[gx.Model, ScenarioRun, ResultStore]:
    model, run = _make_run()
    store = ResultStore.from_run(
        run,
        catalogue=model.metric_catalogue(),
        metadata={"study": "demo", "tags": ("a", ("b", 2))},
    )
    return model, run, store


def _records(table: ResultTable) -> list[dict[str, object]]:
    return [dict(record) for record in table.to_records()]


def _schema_registry() -> Registry[Any]:
    registry: Registry[Any] = Registry()
    for document in schema_documents().values():
        schema_id = document["$id"]
        assert isinstance(schema_id, str)
        registry = registry.with_resource(schema_id, Resource.from_contents(document))
    return registry


def test_result_store_from_run_tidy_columns_identifiers_and_metadata() -> None:
    model, run, store = _make_store()
    manifest = run.manifest

    assert store.schema_version == RESULT_STORE_SCHEMA_VERSION == "0.1"
    assert [table.name for table in store.tables] == [
        "events",
        "metrics",
        "replications",
        "trajectories",
    ]
    assert store.table("missing") is None
    assert store.table("metrics") is store.metrics
    assert store.replications.columns == REPLICATION_COLUMNS
    assert store.metrics.columns == METRIC_COLUMNS
    assert store.trajectories.columns == TRAJECTORY_COLUMNS
    assert store.result_tables == (store.table("events"),)
    assert BUILTIN_TABLE_COLUMNS == {
        "replications": REPLICATION_COLUMNS,
        "metrics": METRIC_COLUMNS,
        "trajectories": TRAJECTORY_COLUMNS,
    }
    assert ID_COLUMNS == (
        "scenario_name",
        "scenario_hash",
        "model_name",
        "model_hash",
        "run_id",
        "replication_index",
        "seed",
    )

    assert store.metadata == (("study", "demo"), ("tags", ("a", ("b", 2))))
    assert len(store.runs) == 1
    stored_run = store.runs[0]
    assert isinstance(stored_run, StoreRun)
    assert stored_run.run_id == manifest.run_id
    assert stored_run.scenario_name == "baseline"
    assert stored_run.scenario_hash == manifest.scenario_hash
    assert stored_run.model_name == "store_model"
    assert stored_run.model_hash == manifest.model_hash
    assert stored_run.input_items == ()
    assert stored_run.horizon == 4.0
    assert stored_run.label_items == (("site", "main"),)
    assert stored_run.executor == "serial"
    assert stored_run.engine_version == manifest.engine_version
    assert stored_run.hash_algorithm == "sha256"
    assert stored_run.rng_algorithm == "pcg64"
    assert StoreRun.from_dict(stored_run.to_dict()) == stored_run
    assert stored_run.to_dict() == {
        "run_id": manifest.run_id,
        "engine_version": manifest.engine_version,
        "hash_algorithm": "sha256",
        "rng_algorithm": "pcg64",
        "manifest_schema_version": "0.1",
        "model": {"name": "store_model", "hash": manifest.model_hash},
        "scenario": {"name": "baseline", "hash": manifest.scenario_hash},
        "inputs": {},
        "horizon": 4.0,
        "labels": {"site": "main"},
        "replication_design": {
            "replications": 2,
            "seed_policy": {"kind": "sequential", "base_seed": 1, "step": 1},
        },
        "executor": "serial",
    }

    replication_records = _records(store.replications)
    assert len(replication_records) == 2
    assert [record["replication_index"] for record in replication_records] == [0, 1]
    assert [record["seed"] for record in replication_records] == [1, 2]
    assert {record["scenario_name"] for record in replication_records} == {"baseline"}
    assert {record["scenario_hash"] for record in replication_records} == {manifest.scenario_hash}
    assert {record["model_name"] for record in replication_records} == {"store_model"}
    assert {record["model_hash"] for record in replication_records} == {manifest.model_hash}
    assert {record["run_id"] for record in replication_records} == {manifest.run_id}
    assert {record["status"] for record in replication_records} == {"completed"}
    assert {record["executor"] for record in replication_records} == {"serial"}
    assert all(record["error"] is None for record in replication_records)
    assert [record["result_hash"] for record in replication_records] == [
        outcome.result_reference.result_hash
        for outcome in run.replications
        if outcome.result_reference is not None
    ]

    metric_records = _records(store.metrics)
    assert len(metric_records) == 12
    balance_rows = [record for record in metric_records if record["metric"] == "balance"]
    assert len(balance_rows) == 2
    assert [row["value"] for row in balance_rows] == [5, 5]
    assert all(type(row["value"]) is int for row in balance_rows)
    assert {row["unit"] for row in balance_rows} == {"currency"}
    assert {row["description"] for row in balance_rows} == {"Account balance."}
    assert {row["aggregation_level"] for row in balance_rows} == {"replication"}
    assert {row["origin"] for row in balance_rows} == {"model"}

    end_time_rows = [
        record for record in metric_records if record["metric"] == "simulation.end_time"
    ]
    assert len(end_time_rows) == 2
    assert {row["value"] for row in end_time_rows} == {4.0}
    assert {row["unit"] for row in end_time_rows} == {"time"}
    assert {row["origin"] for row in end_time_rows} == {"standard"}
    assert {row["description"] for row in end_time_rows} == {
        "Simulation time at which the run ended."
    }

    note_row = next(record for record in metric_records if record["metric"] == "note")
    assert note_row["value"] == "123"
    assert type(note_row["value"]) is str
    optional_row = next(record for record in metric_records if record["metric"] == "optional_note")
    assert optional_row["value"] is None
    float_row = next(record for record in metric_records if record["metric"] == "float_value")
    assert float_row["value"] == pytest.approx(0.1 + 0.2)
    flag_row = next(record for record in metric_records if record["metric"] == "flag")
    assert flag_row["value"] is True
    assert type(flag_row["value"]) is bool

    event_table = store.table("events")
    assert event_table is not None
    assert event_table.columns == (
        *ID_COLUMNS,
        "row_index",
        "kind",
        "amount",
        "flag",
        "optional",
    )
    assert event_table.description == "Recorded events."
    event_records = _records(event_table)
    assert len(event_records) == 6
    assert [record["replication_index"] for record in event_records] == [0, 0, 0, 1, 1, 1]
    assert [record["seed"] for record in event_records] == [1, 1, 1, 2, 2, 2]
    assert [record["row_index"] for record in event_records] == [0, 1, 2, 0, 1, 2]
    assert [record["kind"] for record in event_records] == [
        "alpha",
        "beta",
        "gamma",
        "alpha",
        "beta",
        "gamma",
    ]
    assert event_records[0]["amount"] == 2
    assert type(event_records[0]["amount"]) is int
    assert event_records[1]["amount"] == -1.5
    assert type(event_records[1]["amount"]) is float
    assert event_records[2]["amount"] == "123"
    assert type(event_records[2]["amount"]) is str
    assert event_records[0]["optional"] is None
    assert event_records[1]["optional"] == "123"
    assert event_records[2]["optional"] == 0.0

    trajectory_records = _records(store.trajectories)
    assert len(trajectory_records) == 6
    assert {record["trajectory"] for record in trajectory_records} == {"fast", "slow"}
    assert {record["unit"] for record in trajectory_records} == {"items"}
    assert {record["scenario_name"] for record in trajectory_records} == {"baseline"}
    assert {record["seed"] for record in trajectory_records} == {1, 2}
    assert {record["description"] for record in trajectory_records} == {
        "Fast trajectory samples.",
        "Slow trajectory sample.",
    }

    assert store.catalogue.definition("balance") == model.metric("balance")
    assert store.catalogue.definition("simulation.end_time").unit == "time"


def test_result_store_merges_multiple_runs_and_rejects_invalid_results() -> None:
    model, baseline_run = _make_run()
    variant_scenario = Scenario(
        model,
        name="variant",
        horizon=4.0,
        replications=1,
        seed_policy=SeedPolicy.sequential(base_seed=5),
        labels={"site": "branch"},
    )
    variant_run = run_scenario(variant_scenario)
    store = ResultStore.from_runs(
        (variant_run, baseline_run),
        catalogue=model.metric_catalogue(),
        metadata={"study": "multi"},
    )

    assert [run.scenario_name for run in store.runs] == ["baseline", "variant"]
    replication_records = _records(store.replications)
    assert len(replication_records) == 3
    assert [
        (r["scenario_name"], r["replication_index"], r["seed"]) for r in replication_records
    ] == [
        ("baseline", 0, 1),
        ("baseline", 1, 2),
        ("variant", 0, 5),
    ]
    assert len(store.metrics.rows) == 18
    assert len(store.table("events").rows) == 9
    assert len(store.trajectories.rows) == 9
    for record in _records(store.table("events")):
        assert record["scenario_name"] in {"baseline", "variant"}
        assert record["scenario_hash"] in {
            baseline_run.manifest.scenario_hash,
            variant_run.manifest.scenario_hash,
        }

    with pytest.raises(ResultStoreError, match="Duplicate scenario run_id"):
        ResultStore.from_runs((baseline_run, baseline_run))

    missing_model = gx.Model("missing_declared_metric")
    missing_model.add_metric("required_metric", description="Never emitted.")
    node = missing_model.add(gx.Autonomous("noop", on_activate=lambda ctx: None))
    missing_model.activate(node, at=1.0)
    missing_scenario = Scenario(missing_model, name="missing", horizon=2.0)
    missing_run = run_scenario(missing_scenario)
    with pytest.raises(ResultStoreError, match="missing_metric") as excinfo:
        ResultStore.from_run(
            missing_run,
            catalogue=missing_model.metric_catalogue(),
        )
    assert "required_metric" in str(excinfo.value)

    reserved_model = gx.Model("reserved_table_model")
    reserved_model.add_table_recorder("metrics", ("value",))
    reserved_node = reserved_model.add(
        gx.Autonomous(
            "record",
            on_activate=lambda ctx: ctx.record_row("metrics", {"value": 1}),
        )
    )
    reserved_model.activate(reserved_node, at=1.0)
    reserved_run = run_scenario(Scenario(reserved_model, name="reserved", horizon=2.0))
    with pytest.raises(ResultStoreError, match="reserved"):
        ResultStore.from_run(reserved_run)


def test_result_store_preserves_failed_and_cancelled_replications() -> None:
    class Cancelled:
        def is_set(self) -> bool:
            return True

    model = gx.Model("cancelled_store")
    node = model.add(gx.Autonomous("finish", on_activate=lambda ctx: None))
    model.activate(node, at=1.0)
    scenario = Scenario(model, name="cancelled", horizon=2.0, replications=2)
    cancelled_run = run_scenario(scenario, cancel_event=Cancelled())
    cancelled_store = ResultStore.from_run(cancelled_run)
    cancelled_records = _records(cancelled_store.replications)
    assert len(cancelled_records) == 2
    assert {record["status"] for record in cancelled_records} == {"cancelled"}
    assert all(record["result_hash"] is None for record in cancelled_records)
    assert all(record["error"] is None for record in cancelled_records)
    assert cancelled_store.metrics.rows == ()
    assert cancelled_store.trajectories.rows == ()

    failing_model = gx.Model("failed_store")

    def explode(ctx: gx.ModelContext) -> None:
        del ctx
        raise RuntimeError("forced failure")

    failing_model.add(gx.Autonomous("explode", on_activate=explode))
    failing_model.activate(failing_model.nodes[0], at=1.0)
    failing_run = run_scenario(Scenario(failing_model, name="failing", horizon=2.0, replications=2))
    failing_store = ResultStore.from_run(failing_run)
    failing_records = _records(failing_store.replications)
    assert len(failing_records) == 2
    assert {record["status"] for record in failing_records} == {"failed"}
    assert all(
        isinstance(record["error"], str) and "forced failure" in record["error"]
        for record in failing_records
    )
    assert all(record["result_hash"] is None for record in failing_records)
    assert failing_store.metrics.rows == ()


def test_align_trajectories_common_grid_and_missing_data() -> None:
    _, _, store = _make_store()

    aligned = store.align_trajectories(grid=(0.0, 1.0, 2.0))
    assert aligned.times == (0.0, 1.0, 2.0)
    assert len(aligned.series) == 4
    assert aligned.missing_count == 6
    assert aligned.observed_count == 6
    by_key = {(series.replication_index, series.trajectory): series for series in aligned.series}
    fast0 = by_key[(0, "fast")]
    fast1 = by_key[(1, "fast")]
    slow0 = by_key[(0, "slow")]
    slow1 = by_key[(1, "slow")]
    assert fast0.values == (None, 10.0, 11.0)
    assert fast1.values == (None, 10.0, 11.0)
    assert slow0.values == (None, None, 20.0)
    assert slow1.values == (None, None, 20.0)
    assert fast0.missing_count == 1
    assert fast0.observed_count == 2
    assert slow0.missing_count == 2
    assert slow0.observed_count == 1
    assert fast0.scenario_name == "baseline"
    assert fast0.seed == 1
    assert fast0.unit == "items"
    assert fast0.description == "Fast trajectory samples."

    aligned_table = aligned.to_table()
    assert aligned_table.columns == ALIGNED_TRAJECTORY_COLUMNS
    assert aligned_table.row_count == 12
    aligned_records = _records(aligned_table)
    missing_fast = next(
        record
        for record in aligned_records
        if record["replication_index"] == 0
        and record["trajectory"] == "fast"
        and record["time"] == 0.0
    )
    assert missing_fast["value"] is None
    assert missing_fast["observed"] is False
    observed_fast = next(
        record
        for record in aligned_records
        if record["replication_index"] == 0
        and record["trajectory"] == "fast"
        and record["time"] == 1.0
    )
    assert observed_fast["value"] == 10.0
    assert observed_fast["observed"] is True
    assert observed_fast["scenario_name"] == "baseline"
    assert observed_fast["unit"] == "items"

    observed_only = aligned.to_table(include_missing=False)
    assert observed_only.row_count == 6
    assert all(record["value"] is not None for record in _records(observed_only))
    assert all(record["observed"] is True for record in _records(observed_only))

    default_aligned = align_trajectories(store)
    assert default_aligned.times == (1.0, 2.0)
    assert default_aligned.missing_count == 2
    default_by_key = {
        (series.replication_index, series.trajectory): series for series in default_aligned.series
    }
    assert default_by_key[(0, "fast")].values == (10.0, 11.0)
    assert default_by_key[(0, "slow")].values == (None, 20.0)

    filtered = store.align_trajectories(
        grid=(1.0, 2.0),
        trajectories="slow",
    )
    assert len(filtered.series) == 2
    assert all(series.trajectory == "slow" for series in filtered.series)
    assert all(series.values == (None, 20.0) for series in filtered.series)

    with pytest.raises(ResultStoreError, match="Unknown stored trajectory"):
        store.align_trajectories(trajectories="missing")
    with pytest.raises(ResultStoreError, match="strictly increasing"):
        store.align_trajectories(grid=(0.0, 0.0, 1.0))
    with pytest.raises(ResultStoreError, match="non-negative"):
        store.align_trajectories(grid=(-1.0, 1.0))
    with pytest.raises(ResultStoreError, match="strictly increasing"):
        store.align_trajectories(grid=(2.0, 1.0))

    with_aligned = store.with_table(aligned_table)
    assert with_aligned.table("aligned_trajectories") == aligned_table
    with pytest.raises(ResultStoreError, match="already has a table"):
        with_aligned.with_table(aligned_table)


def test_result_store_json_export_roundtrip_and_schema() -> None:
    _, _, store = _make_store()
    aligned = store.align_trajectories(grid=(0.0, 1.0, 2.0))
    store = store.with_table(aligned.to_table())

    assert ResultStore.from_json(store.to_json()) == store
    assert ResultStore.from_dict(store.to_dict()) == store
    assert store.to_dict()["kind"] == RESULT_STORE_KIND
    assert store.to_dict()["schema_version"] == RESULT_STORE_SCHEMA_VERSION
    assert store.to_dict()["metadata"] == {
        "study": "demo",
        "tags": ["a", ["b", 2]],
    }

    validator = Draft202012Validator(
        schema_document("result_store"),
        registry=_schema_registry(),
    )
    errors = list(validator.iter_errors(store.to_dict()))
    assert errors == []

    with pytest.raises(ResultStoreError, match="Unsupported result store schema version"):
        ResultStore.from_dict({**store.to_dict(), "schema_version": "9.9"})
    with pytest.raises(ResultStoreError, match="unknown key"):
        ResultStore.from_dict({**store.to_dict(), "extra": True})
    with pytest.raises(ResultStoreError, match="kind"):
        ResultStore.from_dict({**store.to_dict(), "kind": "other"})
    with pytest.raises(ResultStoreError, match="Invalid result store JSON"):
        ResultStore.from_json("{not json")


def test_result_store_json_csv_and_parquet_file_roundtrips(tmp_path: Path) -> None:
    _, _, store = _make_store()
    aligned = store.align_trajectories(grid=(0.0, 1.0, 2.0))
    store = store.with_table(aligned.to_table())
    loaded_by_format: list[ResultStore] = []

    json_path = tmp_path / "store.json"
    assert export_result_store_json(store, json_path) == store.to_json()
    json_loaded = load_result_store_json(json_path)
    assert json_loaded == store
    loaded_by_format.append(json_loaded)
    assert load_result_store(json_path) == store

    csv_dir = tmp_path / "csv_store"
    csv_paths = export_result_store_csv(store, csv_dir)
    assert set(csv_paths) == {table.name for table in store.tables}
    assert (csv_dir / "manifest.json").is_file()
    assert (csv_dir / "metrics.csv").is_file()
    assert (csv_dir / "metrics.csv").read_text(encoding="utf-8").splitlines()[0] == ",".join(
        METRIC_COLUMNS
    )
    csv_loaded = load_result_store_csv(csv_dir)
    assert csv_loaded == store
    loaded_by_format.append(csv_loaded)
    assert load_result_store(csv_dir) == store
    assert load_result_store(csv_dir, format="csv") == store

    parquet_dir = tmp_path / "parquet_store"
    parquet_paths = export_result_store_parquet(store, parquet_dir)
    assert set(parquet_paths) == {table.name for table in store.tables}
    assert (parquet_dir / "manifest.json").is_file()
    assert (parquet_dir / "metrics.parquet").is_file()
    parquet_loaded = load_result_store_parquet(parquet_dir)
    assert parquet_loaded == store
    loaded_by_format.append(parquet_loaded)
    assert load_result_store(parquet_dir) == store
    assert load_result_store(parquet_dir, format="parquet") == store

    for loaded in loaded_by_format:
        assert loaded.metadata == store.metadata
        assert loaded.catalogue == store.catalogue
        assert loaded.runs == store.runs
        metrics_records = _records(loaded.metrics)
        balance = next(
            record
            for record in metrics_records
            if record["metric"] == "balance" and record["replication_index"] == 0
        )
        flag = next(
            record
            for record in metrics_records
            if record["metric"] == "flag" and record["replication_index"] == 0
        )
        note = next(
            record
            for record in metrics_records
            if record["metric"] == "note" and record["replication_index"] == 0
        )
        optional_note = next(
            record
            for record in metrics_records
            if record["metric"] == "optional_note" and record["replication_index"] == 0
        )
        float_value = next(
            record
            for record in metrics_records
            if record["metric"] == "float_value" and record["replication_index"] == 0
        )
        assert balance["value"] == 5
        assert type(balance["value"]) is int
        assert flag["value"] is True
        assert type(flag["value"]) is bool
        assert note["value"] == "123"
        assert type(note["value"]) is str
        assert optional_note["value"] is None
        assert float_value["value"] == 0.1 + 0.2
        assert type(float_value["value"]) is float
        events = _records(loaded.table("events"))
        assert events[0]["amount"] == 2
        assert type(events[0]["amount"]) is int
        assert events[1]["amount"] == -1.5
        assert type(events[1]["amount"]) is float
        assert events[2]["amount"] == "123"
        assert type(events[2]["amount"]) is str
        assert events[0]["optional"] is None
        assert events[1]["optional"] == "123"
        assert events[2]["optional"] == 0.0
        aligned_table = loaded.table("aligned_trajectories")
        assert aligned_table == store.table("aligned_trajectories")

    unified_json = tmp_path / "unified.json"
    assert isinstance(export_result_store(store, unified_json), str)
    assert load_result_store(unified_json) == store


def test_result_store_export_error_handling(tmp_path: Path) -> None:
    _, _, store = _make_store()
    with pytest.raises(ResultStoreError, match="not found"):
        load_result_store(tmp_path / "missing")
    with pytest.raises(ResultStoreError, match="format"):
        export_result_store(
            store,
            tmp_path / "store.bad",
            format=cast("Any", "yaml"),
        )

    csv_dir = tmp_path / "broken_csv"
    export_result_store_csv(store, csv_dir)
    (csv_dir / "metrics.csv").unlink()
    with pytest.raises(ResultStoreError, match="CSV table not found"):
        load_result_store_csv(csv_dir)

    csv_dir2 = tmp_path / "broken_csv2"
    export_result_store_csv(store, csv_dir2)
    (csv_dir2 / "replications.csv").write_text(
        "wrong\n1\n",
        encoding="utf-8",
    )
    with pytest.raises(ResultStoreError, match="does not match manifest columns"):
        load_result_store_csv(csv_dir2)

    csv_dir3 = tmp_path / "broken_csv3"
    export_result_store_csv(store, csv_dir3)
    lines = (csv_dir3 / "replications.csv").read_text(encoding="utf-8").splitlines()
    lines[1] = "not-json " + lines[1]
    (csv_dir3 / "replications.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ResultStoreError, match="invalid scalar"):
        load_result_store_csv(csv_dir3)

    parquet_dir = tmp_path / "broken_parquet"
    export_result_store_parquet(store, parquet_dir)
    (parquet_dir / "metrics.parquet").unlink()
    with pytest.raises(ResultStoreError, match="Parquet table not found"):
        load_result_store_parquet(parquet_dir)

    manifest_path = tmp_path / "bad_manifest" / "manifest.json"
    manifest_path.parent.mkdir()
    manifest_path.write_text("[]", encoding="utf-8")
    with pytest.raises(ResultStoreError, match="manifest must be a JSON object"):
        load_result_store_csv(manifest_path.parent)


def test_result_store_validation_errors() -> None:
    _, _, store = _make_store()
    with pytest.raises(ResultStoreError, match="missing built-in"):
        ResultStore(tables=cast("Any", []))
    with pytest.raises(ResultStoreError, match="built-in"):
        ResultStore(tables=tuple(table for table in store.tables if table.name != "metrics"))
    bad_columns = ResultTable("metrics", ("wrong",), ((1,),))
    with pytest.raises(ResultStoreError, match="must have columns"):
        ResultStore(
            tables=tuple(
                bad_columns if table.name == "metrics" else table for table in store.tables
            )
        )
    duplicate_table = ResultTable("extra", ("a",), ())
    with pytest.raises(ResultStoreError, match="more than once"):
        ResultStore(tables=(*store.tables, duplicate_table, duplicate_table))
    with pytest.raises(ResultStoreError, match="metadata"):
        ResultStore(tables=store.tables, metadata=(("bad",),))
    with pytest.raises(ResultStoreError, match="Unsupported result store schema"):
        ResultStore(tables=store.tables, schema_version="9.9")
    with pytest.raises(MetricCatalogueError, match="not defined"):
        _ = store.catalogue.definition("missing")
