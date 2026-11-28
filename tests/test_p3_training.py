"""Offline regressions for P3 split isolation, labels, and dev-only fitting."""
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from types import SimpleNamespace

import pytest

from verify_repair import p3_training as training
from verify_repair.costs import build_profile
from verify_repair.learned_demand import FEATURE_NAMES, LearnedConfig
from verify_repair.models import ChangeType, stamp
from verify_repair.simulator.events import QueryEvent
from verify_repair.simulator.handbuilt import workload_from_spec


SEEDS = {"train": (7101,), "dev": (7201,), "test": (7301,), "unseen-shift": (7401,)}


def feature_rows(workload):
    owner = {fact: spec["summary_id"] for spec in workload.summaries
             for slot, fact in spec["slots"].items() if not slot.startswith("linked_")}
    return [{"event_id": event.event_id, "timestamp": stamp(event.timestamp),
             "sequence_number": event.sequence_number, "summary_id": owner[event.expected_fact_ids[0]],
             "stale_episode_id": "test", "is_stale": True,
             "features": {name: float(index) for index, name in enumerate(FEATURE_NAMES)}}
            for event in workload.events if isinstance(event, QueryEvent)]


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True))


def test_feature_groups_partition_the_complete_schema():
    groups = [feature for names in training.FEATURE_GROUPS.values() for feature in names]
    assert len(groups) == len(set(groups)) == len(FEATURE_NAMES)
    assert set(groups) == set(FEATURE_NAMES)
    assert "access_rate_per_second" in training.FEATURE_GROUPS["access_history"]
    assert "change_type_expiry" in training.FEATURE_GROUPS["change_history"]
    assert "summary_chars" in training.FEATURE_GROUPS["complexity"]


def test_splits_are_saved_before_training_disjoint_and_location_independent(tmp_path, monkeypatch):
    monkeypatch.setattr(training, "_fit_candidate", lambda *args: pytest.fail("must not fit during split creation"))
    first = training.create_split_manifest(tmp_path / "a", memories=3, seeds=SEEDS)
    second = training.create_split_manifest(tmp_path / "b", memories=3, seeds=SEEDS)
    assert first.read_bytes() == second.read_bytes()
    manifest = training.validate_split_manifest(first)
    assert {split: len(entries) for split, entries in manifest["splits"].items()} == {
        "train": 2, "dev": 2, "test": 2, "unseen-shift": 1}
    assert {entry["demand_mode"] for entry in manifest["splits"]["unseen-shift"]} == {"shifting"}
    assert not any(entry["seed"] in range(1, 6) for entries in manifest["splits"].values() for entry in entries)
    with pytest.raises(FileExistsError):
        training.create_split_manifest(tmp_path / "a", memories=3, seeds=SEEDS)


@pytest.mark.parametrize("seeds,match", [
    ({**SEEDS, "train": (1,)}, "reserved"),
    ({**SEEDS, "test": (7101,)}, "disjoint"),
    ({**SEEDS, "train": (True,)}, "integer"),
    ({**SEEDS, "dev": ()}, "integer"),
    ({**SEEDS, "test": (7301, 7301)}, "integer"),
])
def test_invalid_seed_splits_fail_before_generation(tmp_path, seeds, match):
    with pytest.raises(ValueError, match=match):
        training.create_split_manifest(tmp_path / "unused", memories=3, seeds=seeds)
    assert not (tmp_path / "unused").exists()


def test_manifest_rejects_changed_input_bytes_and_paths(tmp_path):
    path = training.create_split_manifest(tmp_path, memories=3, seeds=SEEDS)
    manifest = json.loads(path.read_text())
    workload_path = tmp_path / manifest["splits"]["train"][0]["path"]
    workload_path.write_bytes(workload_path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="SHA-256"):
        training.validate_split_manifest(path)
    manifest["splits"]["train"][0]["path"] = "../outside.json"
    write_json(path, manifest)
    with pytest.raises(ValueError, match="inside"):
        training.validate_split_manifest(path)


def test_manifest_rejects_relabelled_duplicate_trace_with_disjoint_seeds(tmp_path):
    path = training.create_split_manifest(tmp_path, memories=3, seeds=SEEDS)
    manifest = json.loads(path.read_text())
    source = manifest["splits"]["train"][0]
    destination = manifest["splits"]["dev"][0]
    payload = json.loads((tmp_path / source["path"]).read_text())
    payload["config"]["seed"] = destination["seed"]
    config = training.EvolvingConfig(**payload["config"])
    payload["dataset_id"] = config.dataset_id()
    target = tmp_path / destination["path"]
    write_json(target, payload)
    destination.update(sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                       trace_sha256=source["trace_sha256"], dataset_id=config.dataset_id())
    write_json(path, manifest)
    with pytest.raises(ValueError, match="disjoint"):
        training.validate_split_manifest(path)


def test_labels_exclude_current_and_horizon_endpoint_respect_sequence_and_censoring():
    workload = workload_from_spec(
        [(1, 1, 1, ChangeType.CORRECTION, "birch", None),
         (20, 1, 1, ChangeType.UPDATE, "cedar", None)],
        [(2, 1, 1), (2, 1, 1), (5, 1, 1), (10, 1, 1), (12, 1, 1), (20, 1, 1), (58, 1, 1)])
    rows = feature_rows(workload)
    original = deepcopy(rows)
    labeled = training.label_feature_rows(workload, rows, horizon_seconds=600)
    assert rows == original  # labeling never adds future values to engine features
    assert [row["label_additional_accesses"] for row in labeled] == [3, 2, 2, 1, 0, 0, None]
    assert labeled[4]["label_end_timestamp"] == stamp(workload.events[-3].timestamp)
    assert labeled[-1]["label_observed"] is False
    assert labeled[-1]["label_censor_reason"] == "trace_ends_before_forecast_window"


def test_long_horizon_is_observed_when_next_change_terminates_the_episode():
    workload = workload_from_spec(
        [(1, 1, 1, ChangeType.CORRECTION, "birch", None),
         (30, 1, 1, ChangeType.UPDATE, "cedar", None)],
        [(2, 1, 1), (10, 1, 1), (40, 1, 1)])
    labeled = training.label_feature_rows(workload, feature_rows(workload), horizon_seconds=7200)
    assert labeled[0]["label_observed"] is True
    assert labeled[0]["label_additional_accesses"] == 1
    assert labeled[1]["label_additional_accesses"] == 0
    assert labeled[2]["label_additional_accesses"] is None


@pytest.mark.parametrize("superseded", [False, True])
def test_effective_exception_expiry_is_a_label_boundary_only_when_not_superseded(superseded):
    changes = [(1, 1, 1, ChangeType.CORRECTION, "birch", None),
               (5, 1, 1, ChangeType.TEMPORARY_EXCEPTION, "cedar", 5)]
    if superseded:
        changes.append((7, 1, 1, ChangeType.UPDATE, "delta", None))
    workload = workload_from_spec(changes, [(6, 1, 1), (8, 1, 1), (11, 1, 1), (12, 1, 1)])
    labeled = training.label_feature_rows(workload, feature_rows(workload), horizon_seconds=3600)
    assert labeled[0]["label_additional_accesses"] == (0 if superseded else 1)
    assert labeled[1]["label_observed"] is (not superseded)
    if not superseded:
        assert labeled[1]["label_end_sequence_number"] == -1
        assert labeled[1]["label_additional_accesses"] == 0
    else:
        assert labeled[1]["label_additional_accesses"] is None


def test_shared_fact_changes_bound_all_dependent_summary_labels():
    workload = workload_from_spec(
        [(1, 1, 1, ChangeType.CORRECTION, "birch", None),
         (10, 1, 1, ChangeType.UPDATE, "cedar", None)],
        [(1, 1, 1), (1, 2, 1), (2, 2, 1), (11, 2, 1)], memories=2, links={2: (1, 1)})
    labeled = training.label_feature_rows(workload, feature_rows(workload), horizon_seconds=3600)
    assert labeled[1]["summary_id"] == "memory_000002"
    assert labeled[1]["label_additional_accesses"] == 1
    assert labeled[2]["label_additional_accesses"] == 0


def test_feature_export_completeness_and_identity_fail_loudly():
    workload = workload_from_spec([], [(2, 1, 1), (3, 1, 1)])
    rows = feature_rows(workload)
    with pytest.raises(ValueError, match="one successful"):
        training.label_feature_rows(workload, rows[:1], horizon_seconds=60)
    with pytest.raises(ValueError, match="duplicate"):
        training.label_feature_rows(workload, rows + rows[:1], horizon_seconds=60)
    bad = deepcopy(rows)
    bad[0]["sequence_number"] += 100
    with pytest.raises(ValueError, match="saved query"):
        training.label_feature_rows(workload, bad, horizon_seconds=60)


@pytest.mark.parametrize("horizon", [0, True, 1e-20, 1e300])
def test_unrepresentable_forecast_horizons_fail_without_negative_labels(horizon):
    workload = workload_from_spec([], [(2, 1, 1)])
    with pytest.raises(ValueError, match="horizon"):
        training.label_feature_rows(workload, feature_rows(workload), horizon_seconds=horizon)


def test_real_offline_export_uses_prior_history_and_profile_estimates_without_label_leakage():
    workload = workload_from_spec([(1, 1, 1, ChangeType.CORRECTION, "birch", None)],
                                  [(2, 1, 1), (3, 1, 1), (4, 1, 1)])
    profile = build_profile("fake-measured", "fake_ms", [
        {"operation": "verify", "value": 2.0}, {"operation": "repair", "value": 7.0}], {})
    rows, result = training.export_feature_rows(workload, config=LearnedConfig(horizon_seconds=300),
                                                cost_profile=profile)
    assert [row["features"]["total_accesses"] for row in rows] == [0, 1, 2]
    assert [row["label_additional_accesses"] for row in rows] == [2, 1, 0]
    assert all(row["features"]["verify_cost"] == 2 for row in rows)
    assert all(row["features"]["repair_cost"] == 7 for row in rows)
    assert all(not any(key.startswith("label_") for key in row) for row in result.logs)


def tagged_row(manifest, dataset_split, *, label=2, **updates):
    entry = manifest["splits"][dataset_split][0]
    return {"event_id": "saved-example", "split": dataset_split, "seed": entry["seed"],
            "workload_sha256": entry["sha256"], "is_stale": True, "label_observed": True,
            "label_horizon_seconds": 3600, "label_additional_accesses": label,
            "feature_schema": training.FEATURE_SCHEMA, "feature_config": asdict(LearnedConfig()),
            "features": {name: float(index) for index, name in enumerate(FEATURE_NAMES)}, **updates}


def test_training_selects_only_on_dev_saves_exact_data_and_is_reproducible_without_xgboost(tmp_path, monkeypatch):
    path = training.create_split_manifest(tmp_path / "workloads", memories=3, seeds=SEEDS)
    manifest = training.validate_split_manifest(path)
    train_rows = [tagged_row(manifest, "train", label=2),
                  tagged_row(manifest, "train", label=100, label_observed=False),
                  tagged_row(manifest, "train", label=100, is_stale=False)]
    dev_rows = [tagged_row(manifest, "dev", label=1)]
    calls = []

    class FakeModel:
        def save_model(self, filename):
            from pathlib import Path
            Path(filename).write_text('{"native": "fake-offline-test"}\n')

        def get_score(self, importance_type):
            assert importance_type == "gain"
            return {FEATURE_NAMES[0]: 3.0}

    def fake_fit(train, labels, dev, features, settings, seed):
        calls.append((labels, len(dev), seed))
        return FakeModel(), [1.0 if settings["max_depth"] == 4 else 10.0]

    monkeypatch.setattr(training, "_fit_candidate", fake_fit)
    monkeypatch.setattr(training, "_runtime", lambda: (None, SimpleNamespace(__version__="fake")))
    first = training.train_predictor(train_rows, dev_rows, tmp_path / "model-a", split_manifest=path)
    second = training.train_predictor(train_rows, dev_rows, tmp_path / "model-b", split_manifest=path)
    assert first.read_bytes() == second.read_bytes()
    model_manifest = json.loads(first.read_text())
    metadata = model_manifest["training"]
    assert metadata["selected_parameters"] == {"max_depth": 4, "rounds": 32}
    assert metadata["training_rows"] == metadata["dev_rows"] == 1
    assert all(labels == [2] and length == 1 and seed == 7701 for labels, length, seed in calls)
    assert metadata["held_out_used"] is False
    assert set(metadata["datasets"]) == {"train", "dev"}
    assert set(metadata["feature_row_sha256"]) == {"train", "dev"}
    assert metadata["fixed_parameters"]["nthread"] == 1
    assert model_manifest["config"] == asdict(LearnedConfig())
    assert metadata["split_manifest_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert (first.parent / "feature_importance.csv").read_text().count("\n") == len(FEATURE_NAMES) + 1


@pytest.mark.parametrize("alteration,match", [
    ({"split": "test"}, "declared"), ({"seed": 999}, "declared"),
    ({"label_horizon_seconds": 7200}, "horizon"),
    ({"feature_config": asdict(LearnedConfig(half_life_seconds=60))}, "schema/config"),
    ({"features": {**{name: 0.0 for name in FEATURE_NAMES}, "future_accesses": 10.0}}, "schema"),
    ({"label_additional_accesses": -1}, "nonnegative"),
    ({"label_observed": False}, "no uncensored"),
    ({"label_observed": "false"}, "booleans"),
    ({"is_stale": 1}, "booleans"),
    ({"features": {**{name: 0.0 for name in FEATURE_NAMES}, "decayed_accesses": -1}}, "ranges"),
])
def test_training_rejects_heldout_or_invalid_rows_before_model_import(tmp_path, monkeypatch, alteration, match):
    path = training.create_split_manifest(tmp_path / "workloads", memories=3, seeds=SEEDS)
    manifest = training.validate_split_manifest(path)
    monkeypatch.setattr(training, "_runtime", lambda: pytest.fail("invalid data must fail before optional imports"))
    with pytest.raises(ValueError, match=match):
        training.train_predictor([tagged_row(manifest, "train", **alteration)],
                                  [tagged_row(manifest, "dev")], tmp_path / "model", split_manifest=path)


@pytest.mark.parametrize("timing", [False, True])
def test_development_inference_counts_are_independent_of_timing_and_only_dev_runs(tmp_path, monkeypatch, timing):
    manifest_path = training.create_split_manifest(tmp_path / "workloads", memories=3, seeds=SEEDS)
    predictor = SimpleNamespace(config=LearnedConfig(), model_id="fake-predictor")
    monkeypatch.setattr(training.XGBoostDemandPredictor, "load", lambda path: predictor)
    used_seeds = []

    def fake_run(workload, policy, **kwargs):
        used_seeds.append(workload.config.seed)
        learned = getattr(policy, "learned_predictor", None) is not None
        logs = [{"event_type": "query", "summary_id": "m", "stale_before": True, "maintenance_trigger": None},
                {"event_type": "query", "summary_id": "m", "stale_before": False, "maintenance_trigger": None},
                {"event_type": "query", "summary_id": "m", "stale_before": True, "maintenance_trigger": "scheduled_tick"}]
        if timing and learned:
            logs[0]["timing_ms"] = {"demand_inference": 0.7, "demand_features": 0.2}
            logs[1]["timing_ms"] = {"demand_features": 0.4}
        return SimpleNamespace(logs=logs, budget=None, queries=2, verifications=1, repairs=0,
                               cumulative_verify_cost=1, cumulative_repair_cost=0)

    monkeypatch.setattr(training, "_decision_run", fake_run)
    rows, margin = training.development_decision_costs(manifest_path, {"full": tmp_path / "fake.json"},
                                                       measure_inference=timing)
    assert set(used_seeds) == {7201}
    assert margin == 1.0
    for row in rows:
        learned = row["policy"].startswith("p3")
        assert row["inference_calls"] == int(learned)
        assert row["inference_timed_calls"] == int(timing and learned)
        assert row["feature_timed_calls"] == (2 if timing and learned else 0)
        assert row["inference_mean_ms"] == (0.7 if timing and learned else None)
        assert row["feature_mean_ms"] == (pytest.approx(0.3) if timing and learned else None)
