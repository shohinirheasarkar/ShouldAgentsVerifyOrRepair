"""Offline P3 integration: causal observations, rollback, budgets, and replay.

Fake numeric predictors exercise the production engine without importing a
training library, accessing the network, or fitting on evaluation traces.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from verify_repair.cli import main
from verify_repair.db import connect, transaction
from verify_repair.demand import DemandPrediction
from verify_repair.experiments import (
    LEARNED_POLICY_NAMES, POLICY_NAMES, make_policy, run_experiment, summarize_rows,
)
from verify_repair.learned_demand import FEATURE_NAMES, LearnedConfig
from verify_repair.memory.ledger import FactLedger
from verify_repair.memory.summaries import SummaryStore
from verify_repair.models import ChangeType, FactVersionRef, RepairBuildError
from verify_repair.policies.accumulated_threshold import AccumulatedThreshold
from verify_repair.policies.learned_threshold import LearnedThreshold
from verify_repair.policies.predicted_threshold import PredictedThreshold
from verify_repair.retrieval.keyword import KeywordRetriever
from verify_repair.simulator.budget import RepairBudget
from verify_repair.simulator.engine import Simulator
from verify_repair.simulator.events import CorrectionEvent, QueryEvent
from verify_repair.simulator.evolving import evolving_run_config, load_evolving
from verify_repair.simulator.handbuilt import workload_from_spec
from verify_repair.simulator.synthetic import START

T = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakePredictor:
    """Record only features supplied by the engine, and return a fixed forecast."""

    def __init__(self, expected=0.0, confident=True, model_id="fake-model", config=None):
        self.config = config or LearnedConfig()
        self.model_id = model_id
        self.manifest_path = Path("fake.json").resolve()
        self.model_path = Path("fake.ubj").resolve()
        self.expected = expected
        self.confident = confident
        self.seen = []

    def snapshot(self):
        return {"model_id": self.model_id, "config": asdict(self.config)}

    def predict(self, features):
        assert set(features) == set(FEATURE_NAMES)
        self.seen.append(deepcopy(features))
        return DemandPrediction(self.expected, self.confident)


@contextmanager
def memory():
    db = connect(":memory:")
    ledger, store = FactLedger(db), SummaryStore(db)
    for sid in ("Alice", "Bob", "Carol", "Dora"):
        ledger.append_initial_fact(sid, sid, "location", "Maryland", T, f"initial-{sid}")
        store.create_summary(sid, f"{sid} lives in Maryland", f"{sid} lives in {{location}}",
                             {"location": FactVersionRef(sid, 1)}, T)
    try:
        yield db, ledger, store, KeywordRetriever(db)
    finally:
        db.close()


def query(index, sid="Alice", seconds=None):
    return QueryEvent(f"q{index}", T + timedelta(seconds=index if seconds is None else seconds),
                      index, f"q{index}", sid, 1, (sid,))


def correction(index, sid="Alice", **kwargs):
    return CorrectionEvent(f"c{index}", T + timedelta(seconds=index), index, sid,
                           kwargs.pop("change_type", ChangeType.CORRECTION),
                           kwargs.pop("value", "Boston"), **kwargs)


def simulator(state, predictor=None, *, hedged=False, **kwargs):
    _, ledger, store, retriever = state
    return Simulator(ledger, store, retriever,
                     LearnedThreshold(predictor or FakePredictor(), hedged=hedged), **kwargs)


def actions(result, sid="Alice"):
    return [row["action"] for row in result.logs
            if row["event_type"] == "query" and row["summary_id"] == sid]


@pytest.mark.parametrize("hedged", [False, True])
def test_future_suffix_cannot_change_prefix_features_or_decisions(hedged):
    prefix = [query(1), query(2), correction(3), query(4), query(5), query(6)]
    suffixes = [[], [correction(7, value="Virginia"), *[query(i) for i in range(8, 30)]],
                [query(7, "Bob"), correction(8, "Bob"), query(9, "Bob")]]
    runs = []
    for suffix in suffixes:
        rows, predictor = [], FakePredictor(expected=1)
        with memory() as state:
            result = simulator(state, predictor, hedged=hedged, feature_observer=rows.append).run(prefix + suffix)
            # Trace/config identifiers describe the whole run; compare event-time
            # behavior and feature rows rather than those whole-trace identities.
            strip = {"run_id", "trace_hash", "config_hash", "config_snapshot"}
            runs.append((rows[:5], [{k: v for k, v in row.items() if k not in strip}
                                   for row in result.logs[:len(prefix)]], predictor.seen[:3]))
    assert runs[0] == runs[1] == runs[2]
    assert [row["features"]["total_accesses"] for row in runs[0][0]] == [0, 1, 2, 3, 4]
    assert all(set(row) == {"event_id", "sequence_number", "timestamp", "summary_id",
                            "stale_episode_id", "is_stale", "features"} for row in runs[0][0])


def test_fresh_stale_and_multi_hit_accesses_are_observed_once_and_prior_only():
    rows, predictor = [], FakePredictor(expected=0)
    with memory() as state:
        sim = simulator(state, predictor, feature_observer=rows.append)
        sim.run([query(1), correction(2), query(3), query(4, "nothingmatches"),
                 replace(query(5), query_text="Maryland", top_k=4, expected_fact_ids=())])
        assert [sim.learned_features.access_history.get(sid).total_accesses
                for sid in ("Alice", "Bob", "Carol", "Dora")] == [3, 1, 1, 1]
        alice = [row for row in rows if row["summary_id"] == "Alice"]
        assert [row["features"]["total_accesses"] for row in alice] == [0, 1, 2]
        assert [row["features"]["accesses_since_change"] for row in alice] == [0, 0, 1]
        assert [row["is_stale"] for row in alice] == [False, True, True]
        assert len(predictor.seen) == 2  # fresh accesses export features without inference
        assert alice[1]["features"]["seconds_since_change"] == 1
        assert alice[1]["features"]["change_type_correction"] == 1
        assert alice[1]["features"]["verify_cost"] == 1
        assert alice[1]["features"]["repair_cost"] == 5
        assert alice[1]["features"]["budget_enabled"] == 0


@pytest.mark.parametrize("policy", [AccumulatedThreshold(), PredictedThreshold()])
def test_feature_export_can_accompany_existing_policies_without_double_counting(policy):
    rows = []
    with memory() as state:
        _, ledger, store, retriever = state
        sim = Simulator(ledger, store, retriever, policy, feature_observer=rows.append,
                        learned_feature_config=LearnedConfig())
        sim.run([query(1), correction(2), query(3)])
        assert sim.learned_features.access_history.get("Alice").total_accesses == 2
        assert [row["features"]["total_accesses"] for row in rows] == [0, 1]
        assert rows[-1]["features"]["accesses_since_change"] == 0


def test_p2_feature_export_rejects_different_half_life_before_observations():
    with memory() as state:
        db, ledger, store, retriever = state
        with pytest.raises(ValueError, match="same half-life"):
            Simulator(ledger, store, retriever, PredictedThreshold(),
                      feature_observer=lambda row: None,
                      learned_feature_config=LearnedConfig(half_life_seconds=60))
        assert db.execute("SELECT count(*) FROM summary_access_history").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM summary_learned_history").fetchone()[0] == 0


def test_repeated_changes_and_effective_expiry_update_transitive_history_once():
    rows = []
    with memory() as state:
        db, _, store, _ = state
        for parent, child in (("Alice", "Bob"), ("Alice", "Carol"), ("Bob", "Dora"), ("Carol", "Dora")):
            store.add_summary_dependency(parent, child)
        initial = list(map(tuple, db.execute("SELECT * FROM fact_versions ORDER BY fact_id")))
        sim = simulator(state, feature_observer=rows.append)
        sim.run([query(1), query(2, "Dora"), correction(3), query(4, "Dora")])
        before = store.get_summary("Dora")
        sim.run([correction(5, change_type=ChangeType.UPDATE, value="Virginia"),
                 correction(6, change_type=ChangeType.TEMPORARY_EXCEPTION,
                            valid_to=T + timedelta(seconds=8), value="Oregon"),
                 query(7, "Dora"), query(9, "Dora")])
        dora = [row for row in rows if row["summary_id"] == "Dora"]
        assert [row["features"]["changes_seen"] for row in dora] == [0, 1, 3, 4]
        assert [row["features"]["total_accesses"] for row in dora] == [0, 1, 2, 3]
        assert [row["features"]["accesses_since_change"] for row in dora] == [0, 0, 0, 0]
        assert dora[-1]["features"]["change_type_expiry"] == 1
        assert dora[-1]["features"]["seconds_since_change"] == 1
        assert dora[-1]["features"]["parent_count"] == 2
        assert store.get_summary("Dora").stale_since == before.stale_since
        assert store.get_summary("Dora").stale_episode_id != before.stale_episode_id
        assert initial == list(map(tuple, db.execute("SELECT * FROM fact_versions WHERE version=1 ORDER BY fact_id")))


def test_repair_preserves_learned_history_and_leaves_descendants_stale():
    rows = []
    with memory() as state:
        _, _, store, _ = state
        store.add_summary_dependency("Alice", "Dora")
        sim = simulator(state, FakePredictor(100), feature_observer=rows.append)
        result = sim.run([query(1), correction(2), query(3), query(4), correction(5), query(6)])
        assert actions(result) == ["NO_OP", "REPAIR", "NO_OP", "REPAIR"]
        assert [row["features"]["total_accesses"] for row in rows] == [0, 1, 2, 3]
        assert [row["features"]["accesses_since_change"] for row in rows] == [0, 0, 1, 0]
        assert [row["features"]["changes_seen"] for row in rows] == [0, 1, 1, 2]
        assert store.get_summary("Alice").queries_this_episode == 0
        assert store.get_source_facts("Alice")["location"].version == 3
        assert store.get_summary("Dora").is_stale
        assert sim.learned_features.access_history.get("Dora").total_accesses == 0


@pytest.mark.parametrize("operation", ["verify", "repair"])
@pytest.mark.parametrize("outer_failure", [False, True])
def test_failed_maintenance_rolls_back_both_histories_and_semantic_index(monkeypatch, operation, outer_failure):
    rows = []
    with memory() as state:
        sim = simulator(state, FakePredictor(100 if operation == "repair" else 0), feature_observer=rows.append)
        sim.run([query(1), correction(2)])
        before = sim.summaries.get_summary("Alice")
        history = sim.learned_features.access_history.get("Alice")
        db = state[0]
        learned = list(map(tuple, db.execute("SELECT * FROM summary_learned_history ORDER BY summary_id")))
        semantic = {"Alice": before.text}
        sim.maintenance.semantic_index_update = lambda sid, text: semantic.update({sid: text})
        rebuild = lambda: semantic.update(Alice=sim.summaries.get_summary("Alice").text)
        sim.maintenance.semantic_index_rebuild = sim._rebuild_semantic = rebuild
        if outer_failure:
            @contextmanager
            def fail_after_success(db):
                with transaction(db):
                    yield
                    raise RepairBuildError("outer failure")
            monkeypatch.setattr("verify_repair.simulator.engine.transaction", fail_after_success)
        else:
            original = getattr(sim.maintenance, operation)
            def fail_after_success(*args, **kwargs):
                original(*args, **kwargs)
                raise RepairBuildError("operation failure")
            monkeypatch.setattr(sim.maintenance, operation, fail_after_success)
        with pytest.raises(RepairBuildError, match="failure"):
            sim.run([query(3)])
        assert sim.summaries.get_summary("Alice") == before
        assert sim.learned_features.access_history.get("Alice") == history
        assert list(map(tuple, db.execute("SELECT * FROM summary_learned_history ORDER BY summary_id"))) == learned
        assert sim.summaries.get_source_facts("Alice")["location"].version == 1
        assert sim.retriever.search("Boston", 1) == []
        assert semantic["Alice"] == before.text
        assert len(rows) == 1  # failed accesses cannot become exported training rows


@pytest.mark.parametrize("hedged", [False, True])
def test_bad_low_forecast_distinguishes_trusting_p3_from_p1_hedge(hedged):
    with memory() as state:
        result = simulator(state, FakePredictor(0), hedged=hedged).run(
            [correction(1), *[query(i) for i in range(2, 9)]])
        expected = ["VERIFY"] * 4 + ["REPAIR", "NO_OP", "NO_OP"] if hedged else ["VERIFY"] * 7
        assert actions(result) == expected


def competing_workload():
    return workload_from_spec(
        changes=[(10, 1, 1, ChangeType.CORRECTION, "birch", None),
                 (20, 2, 1, ChangeType.CORRECTION, "cedar", None),
                 (30, 2, 2, ChangeType.UPDATE, "delta", None)],
        queries=[(15, 1, 1), (25, 2, 1), (35, 2, 1), (70, 2, 1)], memories=2, hours=2.0)


@pytest.mark.parametrize("hedged", [False, True])
@pytest.mark.parametrize("units", [0, 3])
def test_budget_denial_queue_retag_reset_and_no_overspend(hedged, units):
    workload, repeated = competing_workload(), []
    for _ in range(2):
        db, ledger, store, retriever, events = load_evolving(workload)
        rows = []
        try:
            sim = Simulator(ledger, store, retriever, LearnedThreshold(FakePredictor(100), hedged=hedged),
                            replace(evolving_run_config(workload), repair_cost_units=3),
                            budget=RepairBudget(units, origin=START), feature_observer=rows.append)
            result = sim.run(events)
            spent = {}
            for row in result.logs:
                assert row["budget_remaining"] >= 0
                if row["action"] == "REPAIR":
                    spent[row["budget_window"]] = spent.get(row["budget_window"], 0) + row["repair_cost_units"]
            assert all(value <= units for value in spent.values())
            assert result.budget["requeued"] == 1
            assert all(row["features"]["budget_enabled"] == 1 for row in rows)
            assert all(row["features"]["budget_capacity"] == units for row in rows)
            if units == 0:
                assert result.repairs == 0 and result.verifications == 4
                assert result.budget["still_queued"] == 2
            else:
                queued = [row for row in result.logs if row["maintenance_trigger"] == "deferred_queue"]
                assert len(queued) == 1
                assert queued[0]["stale_episode_id"] == "memory_000002:change_000000005"
                assert spent == {0: 3, 1: 3}
                assert result.budget["still_queued"] == 0
            repeated.append((result, rows))
        finally:
            db.close()
    assert repeated[0] == repeated[1]


def test_inference_timing_is_opt_in_and_deterministic_replay_has_no_timing():
    results = []
    for timed in (False, False, True):
        with memory() as state:
            result = simulator(state, FakePredictor(100), measure_latency=timed).run(
                [query(1), correction(2), query(3), query(4)])
            results.append(result)
    assert results[0] == results[1]
    assert all("timing_ms" not in row for row in results[0].logs)
    assert "demand_inference" not in results[2].logs[0]["timing_ms"]
    assert results[2].logs[2]["timing_ms"]["demand_inference"] >= 0
    assert "demand_inference" not in results[2].logs[-1]["timing_ms"]
    assert all(row["timing_ms"]["demand_features"] >= 0
               for row in results[2].logs if row["event_type"] == "query")


def test_predictor_and_trust_settings_are_hashed_and_snapshots_do_not_alias():
    hashes, traces = [], []
    for model_id, margin in (("one", 1), ("two", 1), ("one", 2)):
        with memory() as state:
            _, ledger, store, retriever = state
            result = Simulator(ledger, store, retriever,
                               LearnedThreshold(FakePredictor(model_id=model_id), hedged=True, trust_margin=margin)
                               ).run([correction(1), query(2)])
            hashes.append(result.logs[0]["config_hash"])
            traces.append(result.logs[0]["trace_hash"])
            result.logs[0]["config_snapshot"]["learned_prediction"]["predictor"]["config"]["min_accesses"] = 999
            assert result.logs[1]["config_snapshot"]["learned_prediction"]["predictor"]["config"]["min_accesses"] == 3
    assert len(set(hashes)) == 3
    assert len(set(traces)) == 1


@pytest.mark.parametrize("args,message", [
    (["--policy", "p3"], "require --p3-model"),
    (["--policy", "p3-hedged"], "require --p3-model"),
    (["--policy", "p1", "--p3-model", "unused.json"], "requires p3 or p3-hedged"),
    (["--policy", "p3", "--p3-trust-margin", "2"], "requires p3-hedged"),
])
def test_cli_rejects_missing_or_unused_p3_options_before_opening_sqlite(tmp_path, monkeypatch, capsys, args, message):
    monkeypatch.setattr("verify_repair.cli.load_toy", lambda *a, **kw: pytest.fail("must validate before opening SQLite"))
    log = tmp_path / "should-not-exist.jsonl"
    with pytest.raises(SystemExit) as error:
        main(["run-toy", *args, "--jsonl", str(log)])
    assert error.value.code == 2
    assert message in capsys.readouterr().err
    assert not log.exists()


@pytest.mark.parametrize("margin", ["0", "-1", "nan", "inf"])
def test_cli_rejects_invalid_hedge_margin_before_opening_sqlite(tmp_path, monkeypatch, capsys, margin):
    monkeypatch.setattr("verify_repair.learned_demand.XGBoostDemandPredictor.load", lambda path: FakePredictor())
    monkeypatch.setattr("verify_repair.cli.load_toy", lambda *a, **kw: pytest.fail("must validate before opening SQLite"))
    log = tmp_path / "should-not-exist.jsonl"
    with pytest.raises(SystemExit) as error:
        main(["run-toy", "--policy", "p3-hedged", "--p3-model", "fake.json",
              f"--p3-trust-margin={margin}", "--jsonl", str(log)])
    assert error.value.code == 2
    assert "trust_margin must be finite and positive" in capsys.readouterr().err
    assert not log.exists()


@pytest.mark.parametrize("policy", LEARNED_POLICY_NAMES)
def test_saved_workload_cli_runs_each_p3_policy_deterministically_with_model_identity(tmp_path, monkeypatch, capsys, policy):
    predictor = FakePredictor(100)
    predictor.manifest_path, predictor.model_path = tmp_path / "fake.json", tmp_path / "fake.ubj"
    predictor.manifest_path.write_text("fake manifest")
    predictor.model_path.write_bytes(b"fake model")
    monkeypatch.setattr("verify_repair.learned_demand.XGBoostDemandPredictor.load", lambda path: predictor)
    path, log = tmp_path / "inputs.json", tmp_path / "run.jsonl"
    competing_workload().write(path)
    before, logs = path.read_bytes(), []
    for _ in range(2):
        main(["run-synthetic", "--workload", str(path), "--policy", policy,
              "--p3-model", "fake.json", "--jsonl", str(log)])
        assert f"policy={policy}" in capsys.readouterr().out
        logs.append(log.read_bytes())
    assert logs[0] == logs[1]
    rows = [json.loads(line) for line in logs[0].splitlines()]
    assert rows[0]["config_snapshot"]["learned_prediction"]["predictor"]["model_id"] == "fake-model"
    assert path.read_bytes() == before


@pytest.mark.parametrize("source", ["manifest_path", "model_path"])
@pytest.mark.parametrize("alias", ["direct", "hardlink", "symlink"])
def test_cli_logs_cannot_overwrite_predictor_inputs_or_aliases(tmp_path, monkeypatch, capsys, source, alias):
    predictor = FakePredictor(100)
    predictor.manifest_path, predictor.model_path = tmp_path / "fake.json", tmp_path / "fake.ubj"
    predictor.manifest_path.write_text("fake manifest")
    predictor.model_path.write_bytes(b"fake model")
    monkeypatch.setattr("verify_repair.learned_demand.XGBoostDemandPredictor.load", lambda path: predictor)
    monkeypatch.setattr("verify_repair.cli.load_toy", lambda *a, **kw: pytest.fail("must reject before opening SQLite"))
    original = getattr(predictor, source)
    log = original if alias == "direct" else tmp_path / "alias.jsonl"
    if alias == "hardlink":
        log.hardlink_to(original)
    elif alias == "symlink":
        log.symlink_to(original)
    before = original.read_bytes()
    with pytest.raises(SystemExit) as error:
        main(["run-toy", "--policy", "p3", "--p3-model", str(predictor.manifest_path),
              "--jsonl", str(log)])
    assert error.value.code == 2
    assert "must differ from the predictor inputs" in capsys.readouterr().err
    assert original.read_bytes() == before


def test_experiments_keep_predictors_and_trust_settings_separate_and_defaults_unchanged(tmp_path):
    path = tmp_path / "workload.json"
    competing_workload().write(path)
    before = path.read_bytes()
    rows = []
    for model_id, margin in (("one", 1), ("two", 1), ("one", 2)):
        rows.extend(row for row in run_experiment([path], ["p3", "p3-hedged"], [(1, 3)],
                    learned_predictor=FakePredictor(100, model_id=model_id), p3_trust_margin=margin)
                    if row["group"] == "all" and row["policy"] == "p3-hedged")
    assert {(row["predictor_id"], row["p3_trust_margin"]) for row in rows} == {("one", 1), ("two", 1), ("one", 2)}
    assert len(summarize_rows(rows)) == 3  # same seed, three incompatible settings
    defaults = list(run_experiment([path], None, [(1, 3)]))
    assert {row["policy"] for row in defaults} == set(POLICY_NAMES)
    assert not set(LEARNED_POLICY_NAMES) & set(POLICY_NAMES)
    assert all(row["predictor_id"] is None and row["p3_trust_margin"] is None for row in defaults)
    assert path.read_bytes() == before
    for name in LEARNED_POLICY_NAMES:
        with pytest.raises(ValueError, match="saved predictor"):
            make_policy(name)
