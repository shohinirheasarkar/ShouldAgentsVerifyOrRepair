"""Offline P3 feature causality, history rollback, and saved-model validation."""
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from math import log
from pathlib import Path
import os
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from verify_repair.db import connect, transaction
from verify_repair.demand import DemandPrediction
from verify_repair.learned_demand import (
    CHANGE_TYPES, FEATURE_NAMES, FEATURE_SCHEMA, MODEL_FORMAT, LearnedConfig,
    LearnedFeatureStore, XGBoostDemandPredictor,
)
from verify_repair.memory.summaries import SummaryStore
from verify_repair.memory.ledger import FactLedger
from verify_repair.models import FactVersionRef, SummaryNotFound
from verify_repair.simulator.budget import BudgetState, RepairBudget

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def store():
    db = connect()
    ledger, summaries = FactLedger(db), SummaryStore(db)
    for sid in ("Alice", "Bob"):
        ledger.append_initial_fact(sid, sid, "location", "Maryland", T, f"initial-{sid}")
        summaries.create_summary(sid, f"{sid} lives in Maryland", f"{sid} lives in {{location}}",
                                 {"location": FactVersionRef(sid, 1)}, T)
    summaries.add_summary_dependency("Alice", "Bob")
    try:
        yield LearnedFeatureStore(db, LearnedConfig(half_life_seconds=60))
    finally:
        db.close()


def feature_row(store, at=T, sid="Alice", budget=None):
    return store.features(sid, at, 1, 5, budget)


def test_features_are_prior_only_numeric_and_do_not_modify_source_or_summary(store):
    db = store.db
    before = {table: list(map(tuple, db.execute(f"SELECT * FROM {table}")))
              for table in ("fact_versions", "summaries", "summary_fact_sources")}
    cold = feature_row(store)
    assert tuple(cold) == FEATURE_NAMES
    assert cold["total_accesses"] == cold["changes_seen"] == 0
    assert cold["recency_seconds"] == cold["seconds_since_change"] == -1
    assert cold["fact_count"] == cold["child_count"] == 1
    assert cold["parent_count"] == 0
    assert cold["summary_chars"] == len("Alice lives in Maryland")
    store.observe_access("Alice", T)
    store.observe_access("Alice", T)
    prior = feature_row(store, T + timedelta(seconds=60))
    assert prior["total_accesses"] == prior["accesses_since_change"] == 2
    assert prior["decayed_accesses"] == 1
    assert prior["access_rate_per_second"] == pytest.approx(log(2) / 60)
    assert prior["recency_seconds"] == 60
    assert feature_row(store, T + timedelta(seconds=60)) == prior
    assert feature_row(store, sid="Bob")["parent_count"] == 1
    for table, rows in before.items():
        assert list(map(tuple, db.execute(f"SELECT * FROM {table}"))) == rows


@pytest.mark.parametrize("kind", CHANGE_TYPES)
def test_change_history_resets_only_episode_observations_and_deduplicates_fanout(store, kind):
    store.observe_access("Alice", T)
    store.observe_change(["Alice", "Alice"], T + timedelta(seconds=1), kind)
    row = feature_row(store, T + timedelta(seconds=2))
    assert row["total_accesses"] == 1
    assert row["accesses_since_change"] == 0
    assert row["changes_seen"] == row["seconds_since_change"] == 1
    assert sum(row[f"change_type_{name.lower()}"] for name in CHANGE_TYPES) == 1
    assert row[f"change_type_{kind.lower()}"] == 1
    store.observe_access("Alice", T + timedelta(seconds=3))
    store.observe_change(["Alice"], T + timedelta(seconds=4), "EXPIRY")
    row = feature_row(store, T + timedelta(seconds=5))
    assert row["changes_seen"] == row["total_accesses"] == 2
    assert row["accesses_since_change"] == 0


def test_budget_estimates_and_history_update_can_share_p2_observation(store):
    budget = BudgetState(RepairBudget(10, 60), 5, T)
    budget.roll(T)
    budget.reserve()
    row = feature_row(store, budget=budget)
    assert [row[name] for name in ("budget_enabled", "budget_remaining", "budget_capacity", "budget_window_seconds")] == [1, 5, 10, 60]
    with transaction(store.db):
        store.access_history.observe("Alice", T)
        store.observe_access("Alice", T, observe_history=False)
    assert feature_row(store)["total_accesses"] == feature_row(store)["accesses_since_change"] == 1


def test_exact_fit_float_budget_residue_is_zero_available_capacity(store):
    budget = BudgetState(RepairBudget(.3, 60), .1, T)
    budget.roll(T)
    for _ in range(3):
        budget.reserve()
    assert budget.remaining < 0
    assert feature_row(store, budget=budget)["budget_remaining"] == 0
    budget.remaining = -1
    with pytest.raises(ValueError, match="out of range"):
        feature_row(store, budget=budget)


def test_failed_observation_and_change_rollback_together(store):
    original = feature_row(store)
    with pytest.raises(RuntimeError):
        with transaction(store.db):
            store.observe_access("Alice", T)
            store.observe_change(["Alice"], T, "CORRECTION")
            raise RuntimeError("failed maintenance")
    assert feature_row(store) == original
    assert store.db.execute("SELECT count(*) FROM summary_learned_history").fetchone()[0] == 0


def test_feature_validation_and_backwards_timestamps(store):
    with pytest.raises(SummaryNotFound):
        feature_row(store, sid="missing")
    with pytest.raises(ValueError, match="timezone-aware"):
        feature_row(store, at=T.replace(tzinfo=None))
    for cost in (-1, True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            store.features("Alice", T, cost, 5)
    store.observe_change(["Alice"], T + timedelta(seconds=2), "UPDATE")
    with pytest.raises(ValueError, match="backwards"):
        feature_row(store, at=T)
    with pytest.raises(ValueError, match="backwards"):
        store.observe_access("Alice", T)
    with pytest.raises(ValueError, match="different half-life"):
        store.access_history.observe("Bob", T)
        LearnedFeatureStore(store.db, LearnedConfig(half_life_seconds=61))
    with pytest.raises(ValueError, match="unsupported"):
        store.observe_change(["Alice"], T, "INITIAL")


@pytest.mark.parametrize("name,value", [("horizon_seconds", 0), ("half_life_seconds", True),
    ("trust_margin", float("nan")), ("min_accesses", -1), ("min_episode_accesses", 1.5)])
def test_invalid_learned_settings(name, value):
    with pytest.raises(ValueError):
        replace(LearnedConfig(), **{name: value})


def saved_model(tmp_path, monkeypatch, *, names=None, prediction=4.0):
    names = names or list(FEATURE_NAMES)
    (tmp_path / "model.json").write_bytes(b"fake native booster")
    manifest = {"format": MODEL_FORMAT, "feature_schema": FEATURE_SCHEMA,
                "feature_names": names, "config": asdict(LearnedConfig()),
                "model_file": "model.json", "model_sha256": hashlib.sha256(b"fake native booster").hexdigest(),
                "training": {"seed": 71}}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))

    class Booster:
        feature_names = names
        def __init__(self, **kwargs):
            pass
        def load_model(self, path):
            pass
        def num_features(self):
            return len(names)
        def inplace_predict(self, matrix):
            self.last_matrix = matrix
            return np.asarray([prediction])
    monkeypatch.setitem(sys.modules, "xgboost", SimpleNamespace(Booster=Booster))
    return path, manifest


def test_model_hash_subset_order_confidence_and_snapshots(tmp_path, monkeypatch, store):
    names = ["repair_cost", "total_accesses"]
    path, _ = saved_model(tmp_path, monkeypatch, names=names)
    model = XGBoostDemandPredictor.load(path)
    assert model.model_id == hashlib.sha256(path.read_bytes()).hexdigest()
    assert model.manifest_path == path.resolve()
    assert model.model_path == (tmp_path / "model.json").resolve()
    row = feature_row(store)
    assert model.predict(row) == DemandPrediction(4, False)
    row.update(total_accesses=3, accesses_since_change=2, recency_seconds=0)
    assert model.predict(row) == DemandPrediction(4, True)
    assert model._booster.last_matrix.tolist() == [[5, 3]]
    row["recency_seconds"] = 3600.00001
    assert not model.predict(row).confident
    snapshot = model.snapshot()
    snapshot["feature_names"].append("bad")
    snapshot["config"]["min_accesses"] = 999
    assert model.snapshot()["feature_names"] == names
    assert model.config.min_accesses == 3
    (tmp_path / "model.json").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksum"):
        XGBoostDemandPredictor.load(path)


@pytest.mark.parametrize("field,value", [("format", "wrong"), ("feature_schema", "wrong"),
    ("feature_names", ["future_accesses"]), ("feature_names", ["total_accesses", "total_accesses"]),
    ("feature_names", []), ("model_file", "../model.json"), ("config", {})])
def test_malformed_model_metadata_rejected_before_runtime(tmp_path, monkeypatch, field, value):
    path, manifest = saved_model(tmp_path, monkeypatch)
    manifest[field] = value
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        XGBoostDemandPredictor.load(path)


def test_model_rejects_future_features_nonfinite_values_and_clips_negative_predictions(tmp_path, monkeypatch, store):
    path, _ = saved_model(tmp_path, monkeypatch, prediction=-5)
    model = XGBoostDemandPredictor.load(path)
    row = feature_row(store)
    assert model.predict(row) == DemandPrediction(0, False)
    for bad in ({**row, "future_accesses": 100}, {**row, "verify_cost": float("nan")},
                {**row, "repair_cost": True}, {**row, "recency_seconds": -.5},
                {name: value for name, value in row.items() if name != "fact_count"}):
        with pytest.raises(ValueError):
            model.predict(bad)
    path, _ = saved_model(tmp_path, monkeypatch, prediction=float("nan"))
    with pytest.raises(ValueError, match="nonfinite"):
        XGBoostDemandPredictor.load(path).predict(row)


def test_policy_and_feature_modules_do_not_import_optional_model_libraries():
    script = """
import sys
import verify_repair.learned_demand
import verify_repair.policies.learned_threshold
assert 'xgboost' not in sys.modules
assert 'numpy' not in sys.modules
"""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
