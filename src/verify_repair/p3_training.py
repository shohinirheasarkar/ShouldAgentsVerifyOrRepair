"""Reproducible Step 7 splits, offline labels, training, and development study.

The simulator exports causal features only. This evaluator-side module attaches
future-access labels after replay, fits optional XGBoost models on train traces,
and selects settings using development traces. Test and unseen-shift traces are
saved and hash-checked before fitting, but never replayed by this workflow.
Run ``scripts/run_p3_study.py --help`` for the small development study.
"""
from __future__ import annotations

import csv
import hashlib
import json
import platform
import shutil
import sys
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import timedelta
from math import isfinite, sqrt
from pathlib import Path
from statistics import mean

from verify_repair.learned_demand import (
    FEATURE_NAMES, FEATURE_SCHEMA, MODEL_FORMAT, LearnedConfig, XGBoostDemandPredictor,
    _validate_features,
)
from verify_repair.models import parse, stamp
from verify_repair.policies.accumulated_threshold import AccumulatedThreshold
from verify_repair.policies.learned_threshold import LearnedThreshold
from verify_repair.policies.predicted_threshold import PredictedThreshold
from verify_repair.policies.verify_only import VerifyOnly
from verify_repair.simulator.budget import RepairBudget
from verify_repair.simulator.engine import Simulator
from verify_repair.simulator.events import QueryEvent
from verify_repair.simulator.evolving import (
    EXPIRY, LINK_PREFIX, EvolvingConfig, evolving_run_config, generate_evolving,
    horizon_end, load_evolving, read_evolving,
)
from verify_repair.simulator.synthetic import START

SPLIT_FORMAT = "p3-splits-v1"
DEFAULT_SPLITS = {"train": (7101, 7102, 7103), "dev": (7201, 7202),
                  "test": (7301, 7302), "unseen-shift": (7401, 7402)}
RESERVED_MIDTERM_SEEDS = (1, 2, 3, 4, 5)
FEATURE_GROUPS = {
    "access_history": ("total_accesses", "decayed_accesses", "access_rate_per_second",
                       "recency_seconds", "accesses_since_change"),
    "change_history": ("changes_seen", "seconds_since_change", "change_type_correction",
                       "change_type_update", "change_type_retraction",
                       "change_type_temporary_exception", "change_type_expiry"),
    "complexity": ("fact_count", "parent_count", "child_count", "summary_chars"),
    "cost_budget": ("verify_cost", "repair_cost", "budget_enabled", "budget_remaining",
                    "budget_capacity", "budget_window_seconds"),
}
DEFAULT_CANDIDATES = tuple({"max_depth": depth, "rounds": rounds}
                           for depth in (2, 4) for rounds in (32, 64))
LABEL_DEFINITION = ("Additional successful retrieved-summary accesses strictly after the current "
                    "event, before the forecast horizon or next relevant source change (including "
                    "effective expiry), whichever comes first. Exclude right-censored rows.")


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _write_json(path: Path, value: dict) -> str:
    encoded = (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(encoded)
    return _digest(encoded)


def write_jsonl(path: Path, rows: list[dict]) -> str:
    """Write a new deterministic row artifact, never overwriting an input."""
    encoded = "".join(json.dumps(row, sort_keys=True, allow_nan=False) + "\n" for row in rows).encode()
    with Path(path).open("xb") as stream:
        stream.write(encoded)
    return _digest(encoded)


def _trace_digest(workload) -> str:
    # Exclude evaluator labels and configuration IDs: changing a seed label
    # alone cannot conceal a duplicate initial state / event history.
    payload = workload.to_dict()
    return _digest(json.dumps({key: payload[key] for key in ("facts", "summaries", "events")},
                              sort_keys=True, separators=(",", ":")).encode())


def _validate_seed_splits(splits: dict) -> None:
    if set(splits) != set(DEFAULT_SPLITS):
        raise ValueError("split manifest requires train, dev, test, and unseen-shift")
    seen = set()
    for split, seeds in splits.items():
        if not seeds or any(type(seed) is not int for seed in seeds) or len(set(seeds)) != len(seeds):
            raise ValueError("each split needs unique integer seeds")
        if seen.intersection(seeds):
            raise ValueError("seeds must be disjoint across splits")
        if split != "dev" and set(seeds).intersection(RESERVED_MIDTERM_SEEDS):
            raise ValueError("midterm seeds 1-5 are reserved for development, never fitting or final tests")
        seen.update(seeds)


def create_split_manifest(directory: str | Path, *, memories: int = 60,
                          seeds: dict | None = None) -> Path:
    """Save every split and its checksums before any feature export or fitting.

    Stable and bursty traces share seeds within each split; a seed never crosses
    a split boundary. Shifting demand is reserved entirely for unseen-shift.
    Generation and validation use the existing synthetic-v2 format unchanged.
    """
    seeds = dict(DEFAULT_SPLITS if seeds is None else seeds)
    _validate_seed_splits(seeds)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "split_manifest.json"
    if path.exists():
        raise FileExistsError(path)
    entries = {}
    for split, split_seeds in seeds.items():
        entries[split] = []
        modes = ("shifting",) if split == "unseen-shift" else ("stable", "bursty")
        for seed in split_seeds:
            for mode in modes:
                config = EvolvingConfig(num_memories=memories, seed=seed, demand_mode=mode,
                                        num_phases=3, changes_per_memory=3,
                                        facts_per_summary=(1, 6), fan_out=3, shared_fact_rate=0.25)
                workload = generate_evolving(config)
                filename = f"{split}-{mode}-seed{seed}.json"
                digest = workload.write(directory / filename)
                entries[split].append({"path": filename, "seed": seed, "demand_mode": mode,
                                       "dataset_id": config.dataset_id(), "sha256": digest,
                                       "trace_sha256": _trace_digest(workload)})
    _write_json(path, {"format": SPLIT_FORMAT, "splits": entries,
                       "reserved_development_seeds": list(RESERVED_MIDTERM_SEEDS),
                       "purpose": "Step 7 development; test and unseen-shift saved, not evaluated",
                       "preprocessing": "fixed numeric schema; no fitted scaler or encoder",
                       "unseen_shift": "three demand phases; no shifting traces in train/dev/test"})
    validate_split_manifest(path)
    return path


def validate_split_manifest(path: str | Path) -> dict:
    """Reject corrupt artifacts, changed configuration, and split overlap."""
    path = Path(path)
    raw = json.loads(path.read_text())
    if raw.get("format") != SPLIT_FORMAT or set(raw.get("splits", {})) != set(DEFAULT_SPLITS):
        raise ValueError("unsupported or incomplete P3 split manifest")
    if raw.get("reserved_development_seeds") != list(RESERVED_MIDTERM_SEEDS):
        raise ValueError("midterm development seed reservation changed")
    split_seeds, seen_seeds, seen_hashes, seen_paths = {}, set(), set(), set()
    for split, entries in raw["splits"].items():
        if not isinstance(entries, list) or not entries:
            raise ValueError("every split must contain saved traces")
        seeds, hashes = set(), set()
        for entry in entries:
            filename = entry["path"]
            file_path = (path.parent / filename).resolve()
            if not file_path.is_relative_to(path.parent.resolve()) or file_path in seen_paths:
                raise ValueError("split workload paths must be unique and inside the manifest directory")
            seen_paths.add(file_path)
            if _digest(file_path.read_bytes()) != entry["sha256"]:
                raise ValueError("saved workload SHA-256 mismatch")
            workload = read_evolving(file_path)
            if (entry["seed"] != workload.config.seed or entry["demand_mode"] != workload.config.demand_mode
                    or entry["dataset_id"] != workload.config.dataset_id()):
                raise ValueError("saved workload configuration differs from split manifest")
            if _trace_digest(workload) != entry["trace_sha256"]:
                raise ValueError("saved trace SHA-256 mismatch")
            allowed = {"shifting"} if split == "unseen-shift" else {"stable", "bursty"}
            if entry["demand_mode"] not in allowed:
                raise ValueError("shifting demand is reserved for unseen-shift")
            seeds.add(entry["seed"])
            hashes.add(entry["trace_sha256"])
        if seen_seeds.intersection(seeds) or seen_hashes.intersection(hashes):
            raise ValueError("train/dev/test/unseen-shift seeds and trace hashes must be disjoint")
        split_seeds[split] = sorted(seeds)
        seen_seeds.update(seeds)
        seen_hashes.update(hashes)
    _validate_seed_splits(split_seeds)
    return raw


def _forecast_delta(horizon_seconds: float):
    if (isinstance(horizon_seconds, bool) or not isinstance(horizon_seconds, (float, int))
            or not isfinite(horizon_seconds) or horizon_seconds <= 0):
        raise ValueError("forecast horizon must be finite and positive")
    try:
        delta = timedelta(seconds=horizon_seconds)
        START + delta
    except (OverflowError, ValueError) as exc:
        raise ValueError("forecast horizon exceeds supported timestamp range") from exc
    if delta <= timedelta(0):
        raise ValueError("forecast horizon must be at least one microsecond")
    return delta


def label_feature_rows(workload, rows: list[dict], *, horizon_seconds: float) -> list[dict]:
    """Attach evaluator-only future labels, preserving causal feature values.

    Half-open endpoints use the simulator's timestamp/sequence order. A change
    at the query's timestamp but later sequence can terminate a zero-duration
    episode; expiries order at sequence -1. No finite-trace tail is mislabeled
    as zero future demand.
    """
    delta = _forecast_delta(horizon_seconds)
    try:
        horizon_end(workload.config) + delta
    except OverflowError as exc:
        raise ValueError("forecast horizon exceeds supported timestamp range") from exc
    workload.validate()
    queries = {event.event_id: event for event in workload.events if isinstance(event, QueryEvent)}
    events = {event.event_id: event for event in workload.events}
    owner = {fact: spec["summary_id"] for spec in workload.summaries
             for slot, fact in spec["slots"].items() if not slot.startswith(LINK_PREFIX)}
    accesses, boundaries = defaultdict(list), defaultdict(list)
    for event in queries.values():
        accesses[owner[event.expected_fact_ids[0]]].append((event.timestamp, event.sequence_number))
    for episode in workload.episodes:
        event_id = episode.episode_id.removeprefix(episode.summary_id + ":")
        sequence = -1 if episode.cause == EXPIRY else events[event_id].sequence_number
        boundaries[episode.summary_id].append((parse(episode.start_time), sequence))
    for keys in (*accesses.values(), *boundaries.values()):
        keys.sort()
    end = horizon_end(workload.config)
    labeled, seen = [], set()
    for row in rows:
        event = queries.get(row["event_id"])
        if event is None or (parse(row["timestamp"]), row["sequence_number"]) != (
                event.timestamp, event.sequence_number):
            raise ValueError("feature row does not match its saved query event")
        summary_id = row["summary_id"]
        if summary_id != owner[event.expected_fact_ids[0]]:
            raise ValueError("feature row does not match the synthetic query target")
        identity = (row["event_id"], summary_id)
        if identity in seen:
            raise ValueError("duplicate feature row for one access")
        seen.add(identity)
        current = (event.timestamp, event.sequence_number)
        changes = boundaries[summary_id]
        position = bisect_right(changes, current)
        next_change = changes[position] if position < len(changes) else None
        horizon = event.timestamp + delta
        # A horizon endpoint excludes all events at that timestamp.
        cutoff = min((horizon, float("-inf")), next_change) if next_change else (horizon, float("-inf"))
        observed = cutoff[0] <= end
        future = accesses[summary_id]
        count = bisect_right(future, current)
        # bisect_left excludes a query exactly at the cutoff (or following a
        # same-time source change); preserve queries before a later sequence.
        count = bisect_left(future, cutoff) - count if observed else None
        labeled.append({**row, "label_additional_accesses": count, "label_observed": observed,
                        "label_horizon_seconds": horizon_seconds, "label_end_timestamp": stamp(cutoff[0]),
                        "label_end_sequence_number": None if cutoff[1] == float("-inf") else cutoff[1],
                        "label_censor_reason": None if observed else "trace_ends_before_forecast_window"})
    if len(seen) != len(queries):
        raise ValueError("feature export must contain one successful target access per synthetic query")
    return labeled


def export_feature_rows(workload, *, config: LearnedConfig = LearnedConfig(), cost_profile=None):
    """Replay VERIFY-only with the real causal observer, then label offline."""
    _forecast_delta(config.horizon_seconds)
    db, ledger, summaries, retriever, events = load_evolving(workload)
    run_config = evolving_run_config(workload)
    if cost_profile is not None:
        c_v, c_r = cost_profile.estimates()
        run_config = replace(run_config, verify_cost_units=c_v, repair_cost_units=c_r)
    rows = []
    try:
        result = Simulator(ledger, summaries, retriever, VerifyOnly(), run_config,
                           feature_observer=rows.append, learned_feature_config=config,
                           cost_profile=cost_profile).run(events)
    finally:
        db.close()
    rows = [{**row, "feature_schema": FEATURE_SCHEMA, "feature_config": asdict(config)} for row in rows]
    return label_feature_rows(workload, rows, horizon_seconds=config.horizon_seconds), result


def _runtime():
    try:
        import numpy as np
        import xgboost as xgb
    except Exception as exc:
        raise RuntimeError("P3 training requires the optional learned extra and a working "
                           "XGBoost native runtime (OpenMP on macOS)") from exc
    return np, xgb


def _fit_candidate(train, labels, development, features, settings, seed):
    np, xgb = _runtime()
    training = xgb.DMatrix(np.asarray(train, dtype=np.float32), label=labels, feature_names=list(features))
    dev = xgb.DMatrix(np.asarray(development, dtype=np.float32), feature_names=list(features))
    params = {"objective": "reg:squarederror", "tree_method": "hist", "device": "cpu",
              "nthread": 1, "seed": seed, "eta": 0.1, "subsample": 1.0,
              "colsample_bytree": 1.0, "max_depth": settings["max_depth"]}
    booster = xgb.train(params, training, num_boost_round=settings["rounds"])
    return booster, [max(0.0, float(value)) for value in booster.predict(dev)]


def _eligible_rows(rows: list[dict], split: str, manifest: dict, config: LearnedConfig) -> list[dict]:
    identities = {(entry["sha256"], entry["seed"]) for entry in manifest["splits"][split]}
    eligible = []
    for row in rows:
        if row.get("split") != split or (row.get("workload_sha256"), row.get("seed")) not in identities:
            raise ValueError("training rows must belong to their declared train/dev saved split")
        if row.get("label_horizon_seconds") != config.horizon_seconds:
            raise ValueError("training labels use a different forecast horizon")
        if row.get("feature_schema") != FEATURE_SCHEMA or row.get("feature_config") != asdict(config):
            raise ValueError("training feature schema/config differs from inference settings")
        if type(row.get("label_observed")) is not bool or type(row.get("is_stale")) is not bool:
            raise ValueError("label_observed and is_stale must be booleans")
        try:
            _validate_features(row["features"])
        except (TypeError, ValueError) as exc:
            raise ValueError("training features must match the finite numeric feature schema and ranges") from exc
        if row.get("label_observed") and row.get("is_stale"):
            label = row.get("label_additional_accesses")
            if type(label) is not int or label < 0:
                raise ValueError("observed labels must be nonnegative integer access counts")
            eligible.append(row)
    if not eligible:
        raise ValueError(f"{split} has no uncensored stale-access training examples")
    return eligible


def train_predictor(train_rows: list[dict], dev_rows: list[dict], directory: str | Path, *,
                    split_manifest: str | Path, config: LearnedConfig = LearnedConfig(),
                    feature_names=FEATURE_NAMES, training_seed: int = 7701,
                    candidates=DEFAULT_CANDIDATES) -> Path:
    """Tune one XGBoost predictor by development RMSE; never refit on dev/test."""
    manifest = validate_split_manifest(split_manifest)
    features = tuple(feature_names)
    if not features or len(set(features)) != len(features) or not set(features) <= set(FEATURE_NAMES):
        raise ValueError("model features must be a nonempty unique subset of the fixed schema")
    if type(training_seed) is not int:
        raise ValueError("training_seed must be an integer")
    candidates = tuple(candidates)
    if not candidates or any(set(c) != {"max_depth", "rounds"} or any(
            type(value) is not int or value <= 0 for value in c.values()) for c in candidates):
        raise ValueError("candidates require positive integer max_depth and rounds")
    train = _eligible_rows(train_rows, "train", manifest, config)
    dev = _eligible_rows(dev_rows, "dev", manifest, config)
    matrix = lambda rows: [[row["features"][name] for name in features] for row in rows]
    labels = [row["label_additional_accesses"] for row in train]
    dev_labels = [row["label_additional_accesses"] for row in dev]
    selected, trials = None, []
    for candidate in candidates:
        model, predictions = _fit_candidate(matrix(train), labels, matrix(dev), features,
                                            candidate, training_seed)
        if len(predictions) != len(dev_labels) or any(not isfinite(value) for value in predictions):
            raise ValueError("model returned invalid development predictions")
        rmse = sqrt(mean((max(0, prediction) - target) ** 2
                         for prediction, target in zip(predictions, dev_labels)))
        trials.append({**candidate, "dev_rmse": rmse})
        key = (rmse, candidate["max_depth"], candidate["rounds"])
        if selected is None or key < selected[0]:
            selected = (key, model, dict(candidate))
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    _, model, settings = selected
    model_path = directory / "model.json"
    model.save_model(str(model_path))
    _, xgb = _runtime()
    metadata = {"training_seed": training_seed, "preprocessing": "none; fixed numeric schema",
                "objective": "reg:squarederror", "selection_metric": "development RMSE",
                "fit_split": "train", "tuning_split": "dev", "held_out_used": False,
                "label_definition": LABEL_DEFINITION, "training_rows": len(train), "dev_rows": len(dev),
                "feature_row_sha256": {"train": _digest(json.dumps(train, sort_keys=True).encode()),
                                       "dev": _digest(json.dumps(dev, sort_keys=True).encode())},
                "split_manifest_sha256": _digest(Path(split_manifest).read_bytes()),
                "datasets": {key: manifest["splits"][key] for key in ("train", "dev")},
                "candidates": trials, "selected_parameters": settings,
                "fixed_parameters": {"objective": "reg:squarederror", "tree_method": "hist", "device": "cpu",
                                     "nthread": 1, "seed": training_seed, "eta": 0.1,
                                     "subsample": 1.0, "colsample_bytree": 1.0},
                "runtime": {"python": sys.version.split()[0], "xgboost": xgb.__version__,
                            "platform": platform.platform(), "device": "cpu", "nthread": 1}}
    path = directory / "manifest.json"
    _write_json(path, {"format": MODEL_FORMAT, "feature_schema": FEATURE_SCHEMA,
                       "feature_names": list(features), "config": asdict(config),
                       "model_file": model_path.name, "model_sha256": _digest(model_path.read_bytes()),
                       "training": metadata})
    importance = model.get_score(importance_type="gain")
    _write_csv(directory / "feature_importance.csv", [
        {"feature": name, "gain": float(importance.get(name, 0.0))} for name in features])
    return path


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise ValueError("cannot write an empty analysis table")
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _decision_run(workload, policy, *, cost_profile, estimates, budget_units, measure_inference):
    db, ledger, summaries, retriever, events = load_evolving(workload)
    config = evolving_run_config(workload)
    c_v, c_r = estimates
    config = replace(config, verify_cost_units=c_v, repair_cost_units=c_r)
    budget = None if budget_units is None else RepairBudget(budget_units, origin=START)
    try:
        return Simulator(ledger, summaries, retriever, policy, config, budget=budget,
                         cost_profile=cost_profile, measure_latency=measure_inference).run(events)
    finally:
        db.close()


def development_decision_costs(split_manifest: str | Path, models: dict[str, Path], *,
                               cost_profile=None, measure_inference: bool = False) -> tuple[list[dict], float]:
    """Run dev-only feature/no-prediction/no-hedge/trust ablations with shared inputs.

    Select trust margin on summed measured development cost (nominal when no
    profile is supplied), across both unbudgeted and two-repairs/hour budgets.
    Each feature ablation then uses that same selected margin.
    """
    split_manifest = Path(split_manifest)
    manifest = validate_split_manifest(split_manifest)
    predictors = {name: XGBoostDemandPredictor.load(path) for name, path in models.items()}
    if "full" not in predictors:
        raise ValueError("development study requires the full feature model")
    conditions = [(f"nominal-ratio-{ratio}", None, (1.0, float(ratio))) for ratio in (2, 5, 10)]
    if cost_profile is not None:
        conditions.append(("measured-replay", cost_profile, cost_profile.estimates()))
    rows = []

    def evaluate(ablation, policy_factory, *, margin=None):
        for entry in manifest["splits"]["dev"]:
            workload = read_evolving(split_manifest.parent / entry["path"])
            for condition, profile, estimates in conditions:
                for budget_name, capacity in (("unbudgeted", None), ("two-repairs-per-hour", 2 * estimates[1])):
                    policy = policy_factory()
                    result = _decision_run(workload, policy, cost_profile=profile, estimates=estimates, budget_units=capacity,
                                           measure_inference=measure_inference)
                    inference = sorted(row.get("timing_ms", {}).get("demand_inference") for row in result.logs
                                       if row.get("timing_ms", {}).get("demand_inference") is not None)
                    feature_times = sorted(row.get("timing_ms", {}).get("demand_features") for row in result.logs
                                           if row.get("timing_ms", {}).get("demand_features") is not None)
                    inference_calls = sum(row.get("event_type") == "query" and row.get("summary_id") is not None
                                          and row.get("stale_before") is True and row.get("maintenance_trigger") is None
                                          for row in result.logs) if getattr(policy, "learned_predictor", None) else 0
                    percentile = lambda fraction: inference[min(int((len(inference) - 1) * fraction),
                                                                len(inference) - 1)] if inference else None
                    rows.append({"ablation": ablation, "policy": policy.name, "trust_margin": margin,
                                 "cost_condition": condition, "cost_profile_id": profile.profile_id if profile else "",
                                 "cost_unit": profile.unit if profile else "nominal_units", "verify_estimate": estimates[0],
                                 "repair_estimate": estimates[1], "budget_condition": budget_name, "budget_units": capacity,
                                 "budget_window_seconds": 3600 if capacity is not None else None,
                                 "seed": entry["seed"], "demand_mode": entry["demand_mode"],
                                 "workload_sha256": entry["sha256"], "model_id": getattr(policy, "learned_predictor", None).model_id
                                 if getattr(policy, "learned_predictor", None) else "",
                                 "queries": result.queries, "verifications": result.verifications, "repairs": result.repairs,
                                 "verify_cost": result.cumulative_verify_cost, "repair_cost": result.cumulative_repair_cost,
                                 "total_cost": result.cumulative_verify_cost + result.cumulative_repair_cost,
                                 "deferrals": (result.budget or {}).get("deferrals", 0),
                                 "still_queued": (result.budget or {}).get("still_queued", 0),
                                 "inference_calls": inference_calls, "inference_timed_calls": len(inference),
                                 "inference_mean_ms": mean(inference) if inference else None,
                                 "inference_p50_ms": percentile(0.5), "inference_p95_ms": percentile(0.95),
                                 "feature_timed_calls": len(feature_times),
                                 "feature_mean_ms": mean(feature_times) if feature_times else None,
                                 "feature_p95_ms": feature_times[int((len(feature_times) - 1) * 0.95)] if feature_times else None})

    evaluate("no-prediction", AccumulatedThreshold)
    evaluate("p2-reference", PredictedThreshold)
    evaluate("no-hedge", lambda: LearnedThreshold(predictors["full"]))
    for margin in (1.0, 1.5, 2.0):
        evaluate("trust-sensitivity", lambda margin=margin: LearnedThreshold(
            predictors["full"], hedged=True, trust_margin=margin), margin=margin)
    selection_condition = "measured-replay" if cost_profile is not None else "nominal-ratio-5"
    totals = {margin: sum(row["total_cost"] for row in rows if row["ablation"] == "trust-sensitivity"
                         and row["cost_condition"] == selection_condition and row["trust_margin"] == margin)
              for margin in (1.0, 1.5, 2.0)}
    selected_margin = min(totals, key=lambda margin: (totals[margin], margin))
    for name, predictor in predictors.items():
        if name != "full":
            evaluate(name, lambda predictor=predictor: LearnedThreshold(
                predictor, hedged=True, trust_margin=selected_margin), margin=selected_margin)
    return rows, selected_margin


def run_study(directory: str | Path, *, memories: int = 60, cost_profile=None,
              measure_inference: bool = False, training_seed: int = 7701) -> dict:
    """Create a complete small Step 7 development artifact; reserve final tests."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    split_manifest = create_split_manifest(directory / "workloads", memories=memories)
    splits = validate_split_manifest(split_manifest)
    config = LearnedConfig()
    all_rows, exports = {}, []
    (directory / "rows").mkdir()
    (directory / "logs").mkdir()
    for split in ("train", "dev"):
        all_rows[split] = []
        for entry in splits["splits"][split]:
            workload = read_evolving(split_manifest.parent / entry["path"])
            rows, result = export_feature_rows(workload, config=config, cost_profile=cost_profile)
            rows = [{**row, "split": split, "seed": entry["seed"], "workload_sha256": entry["sha256"],
                     "demand_mode": entry["demand_mode"]} for row in rows]
            stem = Path(entry["path"]).stem
            rows_path, log_path = directory / "rows" / f"{stem}.jsonl", directory / "logs" / f"{stem}.jsonl"
            exports.append({"split": split, "workload_sha256": entry["sha256"], "rows": len(rows),
                            "censored_rows": sum(not row["label_observed"] for row in rows),
                            "training_eligible_rows": sum(row["label_observed"] and row["is_stale"] for row in rows),
                            "rows_path": str(rows_path.relative_to(directory)), "rows_sha256": write_jsonl(rows_path, rows),
                            "log_path": str(log_path.relative_to(directory)), "log_sha256": write_jsonl(log_path, result.logs)})
            all_rows[split].extend(rows)
    _write_json(directory / "feature_exports.json", {"feature_schema": FEATURE_SCHEMA,
                "feature_names": list(FEATURE_NAMES), "config": asdict(config), "label_definition": LABEL_DEFINITION,
                "export_policy": "verify-only", "exports": exports,
                "cost_profile": cost_profile.snapshot() if cost_profile is not None else None})
    model_root = directory / "models"
    model_root.mkdir()
    feature_sets = {"full": FEATURE_NAMES, **{f"without-{group}": tuple(
        feature for feature in FEATURE_NAMES if feature not in names) for group, names in FEATURE_GROUPS.items()}}
    models = {name: train_predictor(all_rows["train"], all_rows["dev"], model_root / name,
              split_manifest=split_manifest, config=config, feature_names=features, training_seed=training_seed)
              for name, features in feature_sets.items()}
    decisions, margin = development_decision_costs(split_manifest, models, cost_profile=cost_profile,
                                                 measure_inference=measure_inference)
    _write_csv(directory / "development_decision_costs.csv", decisions)
    frozen = directory / "frozen"
    frozen.mkdir()
    model_manifest = json.loads(models["full"].read_text())
    shutil.copyfile(models["full"].parent / "model.json", frozen / "model.json")
    model_manifest["config"]["trust_margin"] = margin
    model_manifest["selected_settings"] = {"policies": ["p3", "p3-hedged"], "trust_margin": margin,
            "margin_candidates": [1.0, 1.5, 2.0], "selection_split": "dev",
            "selection_metric": "summed measured-replay decision cost" if cost_profile else "summed nominal decision cost",
            "budget_conditions": ["unbudgeted", "two-repairs-per-hour"], "held_out_used": False}
    frozen_manifest = frozen / "manifest.json"
    _write_json(frozen_manifest, model_manifest)
    frozen_predictor = XGBoostDemandPredictor.load(frozen_manifest)
    summary = {"format": "p3-study-v1", "split_manifest": "workloads/split_manifest.json",
               "split_manifest_sha256": _digest(split_manifest.read_bytes()), "model_manifest": "frozen/manifest.json",
               "model_id": frozen_predictor.model_id, "training_seed": training_seed, "memories_per_trace": memories,
               "selected_trust_margin": margin, "test_evaluated": False, "unseen_shift_evaluated": False,
               "preprocessing": "none; fixed numeric feature schema", "feature_groups": FEATURE_GROUPS,
               "development_rows": len(decisions), "inference_timing_enabled": measure_inference,
               "cost_profile": cost_profile.snapshot() if cost_profile is not None else None,
               "limitation": "Small development cost-replay study; no held-out accuracy, bound, or research conclusion."}
    _write_json(directory / "study.json", summary)
    return summary
