"""Tests for versioned JSON/YAML project and scenario documents."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

import gliderx as gx
import gliderx.project as project_module
from gliderx.experiments import ResultReference, Scenario
from gliderx.project import (
    PROJECT_SCHEMA_VERSION,
    DocumentLoadError,
    MigrationError,
    Project,
    ScenarioDefinition,
    ScenarioSnapshot,
    document_from_dict,
    document_to_dict,
    load_document,
    load_project,
    loads_document,
    loads_project,
    migrate_document,
    project_from_dict,
    project_to_dict,
    register_migration,
    result_reference_from_dict,
    result_reference_to_dict,
    scenario_definition_from_dict,
    scenario_definition_to_dict,
    scenario_snapshot_from_dict,
    validate_project,
)
from gliderx.schemas import (
    SCHEMA_FILES,
    SCHEMA_VERSION,
    schema_document,
    schema_documents,
    schema_uri,
)
from gliderx.spec import (
    ExperimentSpec,
    SerializationError,
    SpecValidationError,
    UnsupportedSchemaVersionError,
)
from gliderx.spec import from_dict as spec_from_dict
from gliderx.spec import to_dict as spec_to_dict
from gliderx.spec.diagnostics import DiagnosticCode
from gliderx.spec.model import MAX_SEED
from tests.spec.helpers import make_model


def make_reference(
    *,
    replication_index: int = 0,
    seed: int = 42,
    result_digit: str = "d",
) -> ResultReference:
    return ResultReference(
        run_id="a" * 64,
        scenario_hash="b" * 64,
        model_hash="c" * 64,
        replication_index=replication_index,
        seed=seed,
        result_hash=result_digit * 64,
    )


def make_project() -> Project:
    return Project(
        id="clinic_project",
        name="Clinic project",
        description="Portable project fixture.",
        models=(make_model(),),
        scenarios=(
            ScenarioDefinition(
                name="baseline",
                model="clinic",
                inputs=(("capacity", 2),),
                horizon=100.0,
                replications=3,
                seed_policy=gx.SeedPolicy.derived(base_seed=7, namespace="study"),
                labels=(("site", "main"), ("stage", "baseline")),
            ),
        ),
        experiments=(
            ExperimentSpec(
                name="capacity_sweep",
                horizon=180.0,
                replications=30,
                seed=42,
            ),
        ),
        result_references=(make_reference(),),
    )


def make_project_document() -> dict[str, object]:
    return cast("dict[str, object]", json.loads(json.dumps(make_project().to_dict())))


def make_schema_registry() -> Registry[Any]:
    registry: Registry[Any] = Registry()
    for document in schema_documents().values():
        schema_id = document["$id"]
        assert isinstance(schema_id, str)
        registry = registry.with_resource(schema_id, Resource.from_contents(document))
    return registry


def validate_against_schema(kind: str, document: object) -> None:
    schema = schema_document(kind)
    validator = Draft202012Validator(schema, registry=make_schema_registry())
    errors = sorted(validator.iter_errors(document), key=lambda error: list(error.path))
    assert errors == []


def diagnostic_codes(exc: SpecValidationError) -> set[DiagnosticCode]:
    return {diagnostic.code for diagnostic in exc.diagnostics}


def test_project_json_yaml_roundtrip_and_standalone_documents(tmp_path: Path) -> None:
    project = make_project()
    document = project.to_dict()

    json_text = json.dumps(document, indent=2, sort_keys=True)
    yaml_text = yaml.safe_dump(document, sort_keys=False)
    from_json = loads_project(json_text)
    from_yaml = loads_project(yaml_text, format="yaml")
    assert from_json == from_yaml == project_from_dict(document) == project
    assert document_from_dict(document) == project
    assert document_to_dict(project) == document
    assert project.to_dict() == document
    assert project.get_model("clinic") == make_model()
    assert project.get_model("missing") is None
    assert project.get_scenario("baseline") == project.scenarios[0]
    assert project.get_scenario("missing") is None
    assert project.get_experiment("capacity_sweep") == project.experiments[0]
    assert project.get_experiment("missing") is None

    json_path = tmp_path / "project.json"
    yaml_path = tmp_path / "project.yaml"
    yml_path = tmp_path / "project.yml"
    json_path.write_text(json_text, encoding="utf-8")
    yaml_path.write_text(yaml_text, encoding="utf-8")
    yml_path.write_text(yaml_text, encoding="utf-8")
    assert load_project(json_path) == project
    assert load_project(yaml_path) == project
    assert load_project(yml_path) == project
    assert load_document(json_path) == project
    assert load_document(yaml_path, format="yaml") == project

    model_document = spec_to_dict(make_model())
    experiment_document = spec_to_dict(project.experiments[0])
    assert document_from_dict(model_document) == make_model()
    assert document_from_dict(experiment_document) == project.experiments[0]
    assert document_to_dict(make_model()) == model_document
    assert document_to_dict(project.experiments[0]) == experiment_document
    assert spec_from_dict(model_document) == make_model()

    definition = project.scenarios[0]
    definition_document = scenario_definition_to_dict(definition)
    assert scenario_definition_from_dict(definition_document) == definition
    assert loads_document(yaml.safe_dump(definition_document), format="yaml") == definition

    reference = project.result_references[0]
    reference_document = result_reference_to_dict(reference)
    assert reference.to_document() == reference_document
    assert set(reference.to_dict()) == {
        "run_id",
        "scenario_hash",
        "model_hash",
        "replication_index",
        "seed",
        "result_hash",
    }
    assert result_reference_from_dict(reference_document) == reference
    assert loads_document(json.dumps(reference_document)) == reference

    runtime_model = gx.Model("snapshot_model")
    source = runtime_model.add(gx.Input("source", on_activate=lambda ctx: None))
    sink = runtime_model.add(gx.Exit("sink"))
    runtime_model.connect(source, sink).connect(sink)
    snapshot_document = Scenario(runtime_model, name="baseline", horizon=30.0).to_dict()
    snapshot = scenario_snapshot_from_dict(snapshot_document)
    assert isinstance(snapshot, ScenarioSnapshot)
    assert snapshot.to_dict() == snapshot_document
    assert document_from_dict(snapshot_document) == snapshot
    assert loads_document(yaml.safe_dump(snapshot_document), format="yaml") == snapshot


def test_defaults_are_canonicalized_in_project_and_scenario_documents() -> None:
    minimal = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "kind": "project",
        "id": "minimal_project",
        "name": "Minimal",
        "models": [spec_to_dict(make_model())],
        "scenarios": [
            {
                "schema_version": "0.1",
                "kind": "scenario_definition",
                "name": "defaults",
                "model": "clinic",
            }
        ],
    }

    project = loads_project(json.dumps(minimal))

    assert project.description == ""
    assert project.experiments == ()
    assert project.result_references == ()
    scenario = project.scenarios[0]
    assert scenario.inputs == ()
    assert scenario.horizon is None
    assert scenario.replications == 1
    assert scenario.seed_policy == gx.SeedPolicy()
    assert scenario.labels == ()
    assert scenario.to_dict() == {
        "schema_version": "0.1",
        "kind": "scenario_definition",
        "name": "defaults",
        "model": "clinic",
        "inputs": {},
        "horizon": None,
        "replications": 1,
        "seed_policy": {"kind": "derived", "base_seed": 0, "namespace": ""},
        "labels": {},
    }
    assert project.to_dict()["description"] == ""


def test_sequential_seed_policy_roundtrips() -> None:
    scenario = ScenarioDefinition(
        name="numbered",
        model="clinic",
        inputs=(("capacity", 1),),
        replications=4,
        seed_policy=gx.SeedPolicy.sequential(base_seed=100, step=2),
    )
    document = scenario.to_dict()
    assert scenario_definition_from_dict(document) == scenario
    assert document["seed_policy"] == {
        "kind": "sequential",
        "base_seed": 100,
        "step": 2,
    }


def test_packaged_json_schemas_validate_serialized_documents() -> None:
    assert SCHEMA_VERSION == "0.1"
    assert set(schema_documents()) == set(SCHEMA_FILES)
    for kind in SCHEMA_FILES:
        document = schema_document(kind)
        assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert isinstance(document["$id"], str)
        assert document["$id"].startswith("https://qu4nt.github.io/glider-x/schemas/v0.1/")
        assert schema_uri(kind) == document["$id"]
        document["mutated"] = True
        assert "mutated" not in schema_document(kind)

    project = make_project()
    project_document = project.to_dict()
    validate_against_schema("project", project_document)
    validate_against_schema("model", spec_to_dict(make_model()))
    validate_against_schema("experiment", spec_to_dict(project.experiments[0]))
    validate_against_schema(
        "scenario_definition", scenario_definition_to_dict(project.scenarios[0])
    )
    validate_against_schema(
        "result_reference", result_reference_to_dict(project.result_references[0])
    )

    runtime_model = gx.Model("snapshot_model")
    source = runtime_model.add(gx.Input("source", on_activate=lambda ctx: None))
    sink = runtime_model.add(gx.Exit("sink"))
    runtime_model.connect(source, sink).connect(sink)
    validate_against_schema(
        "scenario",
        Scenario(runtime_model, name="baseline", horizon=30.0).to_dict(),
    )

    invalid_project = json.loads(json.dumps(project_document))
    invalid_project["extra"] = True
    invalid = list(
        Draft202012Validator(
            schema_document("project"), registry=make_schema_registry()
        ).iter_errors(invalid_project)
    )
    assert invalid


def test_unknown_fields_are_rejected_with_paths() -> None:
    project_document = make_project_document()
    project_document["extra"] = True
    with pytest.raises(SerializationError, match=r"project: unknown key\(s\): extra"):
        project_from_dict(project_document)

    project_document = make_project_document()
    scenarios = cast("list[dict[str, object]]", project_document["scenarios"])
    scenarios[0]["extra"] = True
    with pytest.raises(
        SerializationError,
        match=r"project\.scenarios\[0\]: unknown key\(s\): extra",
    ):
        project_from_dict(project_document)

    project_document = make_project_document()
    models = cast("list[dict[str, object]]", project_document["models"])
    models[0]["extra"] = True
    with pytest.raises(
        SerializationError,
        match=r"project\.models\[0\]: unknown key\(s\): extra",
    ):
        project_from_dict(project_document)

    project_document = make_project_document()
    del project_document["name"]
    with pytest.raises(SerializationError, match=r"missing key\(s\): name"):
        project_from_dict(project_document)

    project_document = make_project_document()
    project_document["name"] = 3
    with pytest.raises(SerializationError, match=r"project\.name: expected a string"):
        project_from_dict(project_document)

    project_document = make_project_document()
    scenarios = cast("list[dict[str, object]]", project_document["scenarios"])
    scenarios[0]["kind"] = "scenario"
    with pytest.raises(
        SerializationError,
        match=r"project\.scenarios\[0\]\.kind: expected 'scenario_definition'",
    ):
        project_from_dict(project_document)

    project_document = make_project_document()
    project_document["kind"] = "unknown"
    with pytest.raises(SerializationError, match=r"document\.kind: expected one of"):
        project_from_dict(project_document)

    project_document = make_project_document()
    del project_document["kind"]
    with pytest.raises(SerializationError, match=r"document: missing key\(s\): kind"):
        project_from_dict(project_document)

    project_document = make_project_document()
    del project_document["schema_version"]
    with pytest.raises(SerializationError, match=r"document: missing key\(s\): schema_version"):
        project_from_dict(project_document)

    with pytest.raises(SerializationError, match="expected a JSON object"):
        loads_document("[]")


def test_project_semantic_validation_reports_cross_reference_errors() -> None:
    project_document = make_project_document()
    models = cast("list[dict[str, object]]", project_document["models"])
    models.append(json.loads(json.dumps(models[0])))
    scenarios = cast("list[dict[str, object]]", project_document["scenarios"])
    second_scenario = json.loads(json.dumps(scenarios[0]))
    second_scenario["inputs"] = {"missing_parameter": 1, "capacity": True}
    scenarios.append(second_scenario)
    third_scenario = json.loads(json.dumps(scenarios[0]))
    third_scenario["model"] = "missing_model"
    third_scenario["inputs"] = {"capacity": 1}
    third_scenario["horizon"] = 0
    third_scenario["replications"] = 0
    third_scenario["labels"] = {"1bad": "value"}
    scenarios.append(third_scenario)
    experiments = cast("list[dict[str, object]]", project_document["experiments"])
    experiments.append(json.loads(json.dumps(experiments[0])))
    references = cast("list[dict[str, object]]", project_document["result_references"])
    references.append(json.loads(json.dumps(references[0])))

    with pytest.raises(SpecValidationError) as excinfo:
        project_from_dict(project_document)

    codes = diagnostic_codes(excinfo.value)
    assert {
        DiagnosticCode.DUPLICATE_MODEL,
        DiagnosticCode.DUPLICATE_SCENARIO,
        DiagnosticCode.DUPLICATE_EXPERIMENT,
        DiagnosticCode.DUPLICATE_RESULT_REFERENCE,
        DiagnosticCode.UNKNOWN_MODEL,
        DiagnosticCode.UNKNOWN_PARAMETER,
        DiagnosticCode.INVALID_PARAMETER_VALUE,
        DiagnosticCode.INVALID_HORIZON,
        DiagnosticCode.INVALID_REPLICATIONS,
        DiagnosticCode.INVALID_LABEL,
    } <= codes
    rendered = "\n".join(str(diagnostic) for diagnostic in excinfo.value.diagnostics)
    assert "scenarios[2].model" in rendered
    assert "experiments[1].name" in rendered

    empty = make_project_document()
    empty["models"] = []
    with pytest.raises(SpecValidationError) as empty_exc:
        project_from_dict(empty)
    assert DiagnosticCode.EMPTY_PROJECT in diagnostic_codes(empty_exc.value)

    overflow = make_project_document()
    overflow_scenarios = cast("list[dict[str, object]]", overflow["scenarios"])
    overflow_scenarios[0]["seed_policy"] = {
        "kind": "sequential",
        "base_seed": MAX_SEED,
        "step": 1,
    }
    overflow_scenarios[0]["replications"] = 2
    with pytest.raises(SpecValidationError) as overflow_exc:
        project_from_dict(overflow)
    assert DiagnosticCode.INVALID_SEED_POLICY in diagnostic_codes(overflow_exc.value)


def test_invalid_scenario_and_result_reference_fields() -> None:
    base = {
        "schema_version": "0.1",
        "kind": "scenario_definition",
        "name": "baseline",
        "model": "clinic",
    }

    cases: list[tuple[dict[str, object], str]] = [
        ({**base, "inputs": {"capacity": None}}, "non-null JSON scalar"),
        ({**base, "horizon": float("nan")}, "finite"),
        ({**base, "horizon": "soon"}, "number or null"),
        ({**base, "replications": True}, "expected an integer"),
        (
            {**base, "seed_policy": {"kind": "derived", "step": 2}},
            r"unknown key\(s\): step",
        ),
        (
            {**base, "seed_policy": {"kind": "sequential", "namespace": "x"}},
            r"unknown key\(s\): namespace",
        ),
        (
            {**base, "seed_policy": {"kind": "derived", "base_seed": -1}},
            "base_seed",
        ),
        ({**base, "seed_policy": {"kind": "unknown"}}, "expected 'derived' or 'sequential'"),
        ({**base, "labels": {"site": 1}}, "expected a string"),
    ]
    for document, match in cases:
        with pytest.raises(SerializationError, match=match):
            scenario_definition_from_dict(document)

    reference = make_reference().to_document()
    reference["result_hash"] = "not-hex"
    with pytest.raises(SerializationError, match="lowercase hexadecimal"):
        result_reference_from_dict(reference)

    reference = make_reference().to_document()
    del reference["seed"]
    with pytest.raises(SerializationError, match=r"missing key\(s\): seed"):
        result_reference_from_dict(reference)

    snapshot_document = {
        "schema_version": "0.1",
        "kind": "scenario",
        "name": "baseline",
        "model": {"name": "clinic", "hash": "not-hex"},
        "inputs": {},
        "horizon": None,
        "replications": 1,
        "seed_policy": {"kind": "derived", "base_seed": 0, "namespace": ""},
        "labels": {},
    }
    with pytest.raises(SpecValidationError) as snapshot_exc:
        scenario_snapshot_from_dict(snapshot_document)
    assert DiagnosticCode.INVALID_HASH in diagnostic_codes(snapshot_exc.value)


def test_json_and_yaml_syntax_errors_and_unsafe_yaml_tags(tmp_path: Path) -> None:
    with pytest.raises(DocumentLoadError, match="duplicate JSON object key 'kind'"):
        loads_document('{"schema_version":"0.1","kind":"project","kind":"project"}')
    with pytest.raises(DocumentLoadError, match="non-finite JSON number"):
        loads_document(
            '{"schema_version":"0.1","kind":"scenario_definition",'
            '"name":"x","model":"m","horizon":NaN}'
        )
    with pytest.raises(DocumentLoadError, match="invalid JSON") as json_exc:
        loads_document('{"schema_version":', source="broken.json")
    assert "broken.json:1:" in str(json_exc.value)

    duplicate_yaml = (
        'schema_version: "0.1"\nkind: scenario_definition\nname: first\nname: second\nmodel: m\n'
    )
    with pytest.raises(DocumentLoadError, match=r"duplicate mapping key 'name'") as yaml_exc:
        loads_document(duplicate_yaml, format="yaml", source="duplicate.yaml")
    assert "duplicate.yaml:4:" in str(yaml_exc.value)

    sentinel = tmp_path / "unsafe-tag-ran"
    unsafe_yaml = (
        'schema_version: "0.1"\n'
        "kind: scenario_definition\n"
        "name: unsafe\n"
        "model: clinic\n"
        "inputs:\n"
        f"  capacity: !!python/object/apply:os.system ['touch {sentinel}']\n"
    )
    with pytest.raises(DocumentLoadError, match="unsafe or unsupported YAML tag") as unsafe_exc:
        loads_document(unsafe_yaml, format="yaml", source="unsafe.yaml")
    assert "tag:yaml.org,2002:python/object/apply:os.system" in str(unsafe_exc.value)
    assert "unsafe.yaml:6:" in str(unsafe_exc.value)
    assert not sentinel.exists()

    custom_tag = unsafe_yaml.replace(
        "!!python/object/apply:os.system ['touch " + str(sentinel) + "']",
        "!custom value",
    )
    with pytest.raises(DocumentLoadError, match="unsafe or unsupported YAML tag '!custom'"):
        loads_document(custom_tag, format="yaml")

    binary_tag = 'schema_version: "0.1"\nkind: project\nid: !!binary "aaaa"\n'
    with pytest.raises(DocumentLoadError, match="unsafe or unsupported YAML tag"):
        loads_document(binary_tag, format="yaml")

    alias_yaml = (
        'schema_version: "0.1"\n'
        "kind: project\n"
        "id: alias_project\n"
        "name: Alias\n"
        "models: &models []\n"
        "scenarios: *models\n"
    )
    with pytest.raises(DocumentLoadError, match="YAML aliases are not allowed"):
        loads_document(alias_yaml, format="yaml")

    timestamp_yaml = (
        'schema_version: "0.1"\n'
        "kind: scenario_definition\n"
        "name: dated\n"
        "model: clinic\n"
        "labels:\n"
        "  date: 2026-12-28\n"
    )
    dated = loads_document(timestamp_yaml, format="yaml")
    assert isinstance(dated, ScenarioDefinition)
    assert dated.labels == (("date", "2026-12-28"),)

    with pytest.raises(SerializationError, match="expected a JSON object"):
        loads_document("- not\n- a mapping\n", format="yaml")


def test_migration_hook_migrates_top_level_and_nested_documents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(project_module, "MIGRATIONS", {})

    def upgrade_definition(document: Mapping[str, object]) -> Mapping[str, object]:
        migrated = dict(document)
        migrated["schema_version"] = "0.1"
        migrated["labels"] = {"migrated": "yes"}
        return migrated

    register_migration("scenario_definition", "0.0", upgrade_definition)
    legacy = {
        "schema_version": "0.0",
        "kind": "scenario_definition",
        "name": "legacy",
        "model": "clinic",
    }
    assert document_from_dict(legacy) == ScenarioDefinition(
        name="legacy",
        model="clinic",
        labels=(("migrated", "yes"),),
    )

    project_document = make_project_document()
    project_document["schema_version"] = "0.0"
    scenarios = cast("list[dict[str, object]]", project_document["scenarios"])
    scenarios[0]["schema_version"] = "0.0"
    scenarios[0].pop("labels")

    def upgrade_project(document: Mapping[str, object]) -> Mapping[str, object]:
        migrated = dict(document)
        migrated["schema_version"] = "0.1"
        return migrated

    migrations = {
        ("project", "0.0"): upgrade_project,
        ("scenario_definition", "0.0"): upgrade_definition,
    }
    migrated = project_from_dict(project_document, migrations=migrations)
    assert migrated.schema_version == "0.1"
    assert migrated.scenarios[0].labels == (("migrated", "yes"),)
    assert project_to_dict(migrated)["scenarios"][0]["schema_version"] == "0.1"
    assert scenario_definition_from_dict(legacy).schema_version == "0.1"
    assert migrated.scenarios[0].to_dict()["labels"] == {"migrated": "yes"}

    with pytest.raises(UnsupportedSchemaVersionError, match="no migration is registered"):
        document_from_dict(legacy, migrations={})
    with pytest.raises(UnsupportedSchemaVersionError, match="scenario_definition"):
        document_from_dict(legacy, migrations={})


def test_migration_hook_rejects_cycles_bad_results_and_registration_conflicts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = {
        "schema_version": "0.0",
        "kind": "scenario_definition",
        "name": "legacy",
        "model": "clinic",
    }
    initial = {
        "schema_version": "0.1",
        "kind": "scenario_definition",
        "type": "wrong",
    }

    with pytest.raises(MigrationError, match="must return a mapping"):
        document_from_dict(
            source,
            migrations={("scenario_definition", "0.0"): lambda document: None},
        )
    with pytest.raises(MigrationError, match="changed document kind"):
        document_from_dict(
            source,
            migrations={
                ("scenario_definition", "0.0"): lambda document: {
                    **document,
                    "kind": "project",
                    "schema_version": "0.1",
                }
            },
        )
    with pytest.raises(MigrationError, match="must set a new string schema_version"):
        document_from_dict(
            source,
            migrations={("scenario_definition", "0.0"): lambda document: dict(document)},
        )
    with pytest.raises(MigrationError, match="non-string keys"):
        document_from_dict(
            source,
            migrations={("scenario_definition", "0.0"): lambda document: {1: "bad"}},
        )

    cycle_table: dict[tuple[str, str], Any] = {
        ("scenario_definition", "0.0"): lambda document: {
            **document,
            "schema_version": "0.2",
        },
        ("scenario_definition", "0.2"): lambda document: {
            **document,
            "schema_version": "0.0",
        },
    }
    with pytest.raises(MigrationError, match="cycle"):
        migrate_document(cast("Mapping[str, object]", source), migrations=cycle_table)

    monkeypatch.setattr(project_module, "MIGRATIONS", {})
    register_migration("scenario_definition", "0.0", lambda document: initial)
    with pytest.raises(ValueError, match="already registered"):
        register_migration("scenario_definition", "0.0", lambda document: initial)
    with pytest.raises(ValueError, match="already current"):
        register_migration(
            "scenario_definition",
            "0.1",
            lambda document: {**dict(document), "schema_version": "0.2"},
        )
    with pytest.raises(ValueError, match="Unknown document kind"):
        register_migration(
            "unknown",
            "0.0",
            lambda document: {**dict(document), "schema_version": "0.1"},
        )
    monkeypatch.setattr(project_module, "MIGRATIONS", {})
    register_migration(
        "scenario_definition",
        "0.0",
        lambda document: initial,
        replace=True,
    )


def test_validation_helpers_remain_accessible() -> None:
    project = make_project()
    assert validate_project(project).is_valid
    assert project_module.validate_scenario_definition(project.scenarios[0]).is_valid
    with pytest.raises(ValueError, match="Unknown schema kind"):
        schema_document("unknown")
    assert SCHEMA_FILES["project"] == "project.schema.json"
