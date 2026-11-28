"""Audit-smoke regressions: identical saved replay, accounting, and safe outputs."""
import csv
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from verify_repair.experiments import POLICY_NAMES

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/run_artifact_smoke.py"
spec = importlib.util.spec_from_file_location("run_artifact_smoke", SCRIPT)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


@pytest.fixture
def replay_only(monkeypatch):
    """Core checks need no plotting dependency; a separate check renders PNG."""
    monkeypatch.setattr(smoke, "_check_plotting", lambda: None)
    monkeypatch.setattr(smoke, "_plot_results", lambda rows, path: path.write_bytes(b"plot-test-placeholder"))


def test_saved_replay_is_identical_across_policies_and_repetitions(tmp_path, replay_only):
    first, second = tmp_path / "first", tmp_path / "second"
    manifests = [smoke.run_smoke(path) for path in (first, second)]
    for name in ("workload.json", "results.csv", "summary.csv", "settings.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes()
    for manifest in manifests:
        assert manifest["policies"] == list(POLICY_NAMES)
        assert manifest["result_rows"] == len(POLICY_NAMES) * 4
        assert manifest["query_count"] > 0 and manifest["change_count"] > 0
    with (first / "results.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert {row["policy"] for row in rows} == set(POLICY_NAMES)
    assert {row["workload_sha256"] for row in rows} == {manifests[0]["workload_sha256"]}
    assert {row["trace_hash"] for row in rows} == {manifests[0]["trace_hash"]}
    assert all(row["latency_p50_ms"] == "" for row in rows)
    for row in rows:
        assert float(row["total_cost"]) == (float(row["verify_cost_total"])
                                           + float(row["repair_cost_total"])
                                           + float(row["stale_cost"]))
        assert float(row["total_cost"]) >= float(row["budget_oracle_cost"])
        if row["group"] == "all":
            assert float(row["max_window_spend"]) <= 10
    for name, digest in manifests[0]["files"].items():
        assert hashlib.sha256((first / name).read_bytes()).hexdigest() == digest
    assert "environment.json" not in manifests[0]["files"]
    assert manifests[0]["environment_excluded_from_determinism"]


def test_existing_directory_is_preserved_and_checkout_outputs_rejected(tmp_path):
    output = tmp_path / "existing"
    output.mkdir()
    marker = output / "result.txt"
    marker.write_text("keep me")
    with pytest.raises(FileExistsError, match="already exists"):
        smoke.run_smoke(output)
    assert marker.read_text() == "keep me"
    with pytest.raises(ValueError, match="outside the checkout"):
        smoke.run_smoke(smoke.ROOT / "should-never-be-created")
    assert not (smoke.ROOT / "should-never-be-created").exists()
    alias = tmp_path / "checkout-alias"
    alias.symlink_to(smoke.ROOT, target_is_directory=True)
    with pytest.raises(ValueError, match="outside the checkout"):
        smoke.run_smoke(alias / "should-never-be-created")


def test_reserved_seed_and_missing_analysis_fail_before_creating_output(tmp_path, monkeypatch):
    output = tmp_path / "not-created"
    monkeypatch.setattr(smoke, "SMOKE_SEED", 7301)
    with pytest.raises(ValueError, match="overlaps"):
        smoke.run_smoke(output)
    assert not output.exists()
    monkeypatch.setattr(smoke, "SMOKE_SEED", 8801)
    def missing():
        raise RuntimeError("analysis extra required")
    monkeypatch.setattr(smoke, "_check_plotting", missing)
    with pytest.raises(RuntimeError, match="analysis extra"):
        smoke.run_smoke(output)
    assert not output.exists()


def test_optional_predictor_is_loaded_before_any_output(tmp_path, replay_only, monkeypatch):
    from verify_repair.learned_demand import XGBoostDemandPredictor
    requested = []
    def failed_load(path):
        requested.append(path)
        raise ValueError("learned-model checksum mismatch")
    monkeypatch.setattr(XGBoostDemandPredictor, "load", failed_load)
    output = tmp_path / "not-created"
    with pytest.raises(ValueError, match="checksum"):
        smoke.run_smoke(output, include_learned=True)
    assert requested == [smoke.ROOT / smoke.FROZEN_MODEL]
    assert not output.exists()


def test_source_identity_covers_untracked_runtime_inputs_and_is_location_independent(tmp_path):
    roots = [tmp_path / "one", tmp_path / "two"]
    for root in roots:
        (root / "src/verify_repair").mkdir(parents=True)
        (root / "src/verify_repair/new.py").write_text("answer = 42\n")
        (root / "pyproject.toml").write_text("[project]\nname = 'audit'\n")
        (root / "configs").mkdir()
        (root / "configs/toy.yaml").write_text("seed: 1\n")
    first = smoke.source_identity(roots[0])
    assert first == smoke.source_identity(roots[1])
    assert "src/verify_repair/new.py" in first["files"]
    (roots[1] / "src/verify_repair/new.py").write_text("answer = 43\n")
    assert smoke.source_identity(roots[1])["sha256"] != first["sha256"]
    assert all(not Path(path).is_absolute() for path in first["files"])


def test_stale_regular_install_fails_before_attributing_results_to_checkout(tmp_path, monkeypatch):
    import verify_repair
    installed = tmp_path / "site-packages/verify_repair"
    installed.mkdir(parents=True)
    (installed / "__init__.py").write_text("# stale installed package\n")
    monkeypatch.setattr(verify_repair, "__file__", str(installed / "__init__.py"))
    output = tmp_path / "not-created"
    with pytest.raises(RuntimeError, match="differs from this checkout"):
        smoke.run_smoke(output)
    assert not output.exists()


def test_identical_regular_install_is_supported(tmp_path, monkeypatch):
    import verify_repair
    source, installed = tmp_path / "checkout/src/verify_repair", tmp_path / "installed/verify_repair"
    for directory in (source, installed):
        directory.mkdir(parents=True)
        (directory / "__init__.py").write_text("# identical source\n")
        (directory / "module.py").write_text("answer = 42\n")
    monkeypatch.setattr(verify_repair, "__file__", str(installed / "__init__.py"))
    smoke.verify_runtime_source(tmp_path / "checkout")
    (installed / "module.py").write_text("answer = 43\n")
    with pytest.raises(RuntimeError, match="reinstall"):
        smoke.verify_runtime_source(tmp_path / "checkout")


def test_complete_smoke_renders_result_plot(tmp_path):
    pytest.importorskip("matplotlib", reason="real plot rendering requires the optional analysis extra")
    output = tmp_path / "complete"
    manifest = smoke.run_smoke(output)
    assert (output / "costs.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert (output / "costs.png").stat().st_size > 10000
    assert json.loads((output / "manifest.json").read_text()) == manifest
