#!/usr/bin/env python3
"""Generate a tiny development trace, replay all baselines, and plot its costs.

Run from the checkout with ``PYTHONPATH=src python scripts/run_artifact_smoke.py
--output-dir /tmp/artifact-smoke-new`` after installing ``.[analysis]``.
``--include-learned`` additionally uses the existing frozen Step 7 predictor;
it never trains a model or scores the reserved test/unseen-shift splits.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys

from verify_repair.demand import PredictionConfig
from verify_repair.budget_oracle import EXACT
from verify_repair.experiments import (
    LEARNED_POLICY_NAMES, POLICY_NAMES, RESULT_FIELDS, read_rows, run_experiment,
    summarize_rows, summary_fields, write_rows,
)
from verify_repair.llm.prompts import PROMPT_VERSION, prompt_bundle_sha256
from verify_repair.simulator.evolving import EvolvingConfig, generate_evolving
from verify_repair.simulator.events import CorrectionEvent, QueryEvent

ROOT = Path(__file__).resolve().parents[1]
SMOKE_SEED = 8801
FROZEN_MODEL = Path("docs/step7/frozen/manifest.json")
SPLIT_MANIFEST = Path("docs/step7/workloads/split_manifest.json")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _encoded(value) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _write_json(path: Path, value) -> None:
    with path.open("xb") as stream:
        stream.write(_encoded(value))


def source_identity(root: Path = ROOT) -> dict:
    """Hash runtime source/config inputs, including uncommitted/untracked code.

    This identity is independent of checkout location and Git availability.
    The Git revision alone cannot identify the integrated working tree.
    """
    paths = {root / "pyproject.toml", root / FROZEN_MODEL,
             root / "docs/step7/frozen/model.json", root / SPLIT_MANIFEST}
    for directory in ("src", "scripts"):
        paths.update((root / directory).rglob("*.py"))
    for directory in ("configs", "data/toy", "requirements"):
        paths.update(path for path in (root / directory).rglob("*") if path.is_file())
    hashes = {path.relative_to(root).as_posix(): _sha256(path)
              for path in sorted(paths) if path.is_file()}
    return {"format": "artifact-source-v1", "files": hashes,
            "sha256": hashlib.sha256(_encoded(hashes)).hexdigest()}


def _git_output(*arguments: str) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "-C", str(ROOT), *arguments], stderr=subprocess.DEVNULL,
            text=True).strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None


def environment_metadata() -> dict:
    """Capture local versions/hardware separately from deterministic results.

    Distribution names/versions avoid credentials sometimes present in pip
    direct-URL records. No environment variable values or hostname are saved.
    """
    return {
        "python": sys.version,
        "python_implementation": platform.python_implementation(),
        "os": platform.system(), "os_release": platform.release(),
        "machine": platform.machine(), "processor": platform.processor(),
        "logical_cpu_count": os.cpu_count(), "sqlite": sqlite3.sqlite_version,
        "gpu_used": False, "maintenance_mode": "deterministic",
        "git_head": _git_output("rev-parse", "HEAD"),
        "git_tracked_dirty": bool(_git_output("diff", "HEAD", "--stat")),
        "packages": dict(sorted((dist.metadata["Name"], dist.version)
                                for dist in importlib.metadata.distributions()
                                if dist.metadata["Name"])),
    }


def smoke_settings(include_learned: bool = False) -> dict:
    """Return the complete fixed audit settings; the seed is development-only."""
    config = EvolvingConfig(
        num_memories=12, seed=SMOKE_SEED, cold_queries=(0, 2),
        warm_queries=(3, 5), hot_queries=(11, 13), horizon_hours=2.0,
        changes_per_memory=2.0, change_mix=(0.25, 0.25, 0.25, 0.25),
        exception_hours=0.2, facts_per_summary=(1, 4),
        fan_out=2, shared_fact_rate=0.25,
    )
    return {
        "format": "artifact-smoke-settings-v1",
        "purpose": "artifact-audit development smoke; no held-out evaluation",
        "workload": asdict(config),
        "policies": [*POLICY_NAMES, *(LEARNED_POLICY_NAMES if include_learned else ())],
        "replay": {
            "verify_cost": 1.0, "repair_cost": 5.0,
            "cost_unit": "nominal accounting units", "stale_penalty": 10.0,
            "budget_units": 10.0, "budget_window_seconds": 3600.0,
            "queue_order": "predicted-savings", "budget_oracle_method": EXACT,
            "refresh_interval_events": 10, "repair_slots_per_tick": 1,
            "measure_latency": False, "retrieval": "keyword",
            "prediction": asdict(PredictionConfig()),
            "mode": "deterministic", "cost_profile": None,
        },
        "learned_predictor": FROZEN_MODEL.as_posix() if include_learned else None,
        "llm": {"enabled": False, "prompt_version": PROMPT_VERSION,
                "prompt_bundle_sha256": prompt_bundle_sha256()},
    }


def _plot_results(rows: list[dict], output: Path) -> None:
    """Plot nominal maintenance and stale-use cost for one development seed."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    selected = [row for row in rows if row["group"] == "all"]
    labels = [row["policy"] for row in selected]
    positions = range(len(selected))
    verify = [row["verify_cost_total"] for row in selected]
    repair = [row["repair_cost_total"] for row in selected]
    stale = [row["stale_cost"] for row in selected]
    with plt.rc_context({"font.family": "DejaVu Sans", "font.size": 9}):
        fig, ax = plt.subplots(figsize=(8, max(4, len(labels) * 0.4 + 1.2)))
        ax.barh(positions, verify, label="VERIFY", color="#2a78d6")
        ax.barh(positions, repair, left=verify, label="REPAIR", color="#eb6834")
        ax.barh(positions, stale, left=[v + r for v, r in zip(verify, repair)],
                label="Stale-use penalty", color="#a18ac6")
        ax.scatter([row["budget_oracle_cost"] for row in selected], list(positions),
                   marker="D", color="#222222", s=20, zorder=3,
                   label="Budget-matched hindsight reference")
        ax.set_yticks(list(positions), labels)
        ax.invert_yaxis()
        ax.set_xlabel("Total cost (nominal accounting units)")
        ax.set_title("Artifact smoke: 12 memories, one development seed (8801)")
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="x", alpha=0.2)
        ax.set_axisbelow(True)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2,
                  frameon=False, fontsize=8)
        fig.text(0.5, 0.015,
                 "B=10/hour; costs 1/5; λ=10. Stale-use reference relaxes expiry episodes. "
                 "No accuracy or held-out result.", ha="center", fontsize=7)
        fig.tight_layout(rect=(0, 0.055, 1, 1))
        fig.savefig(output, dpi=160, metadata={"Software": "verify-repair artifact smoke"})
        plt.close(fig)


def _check_plotting() -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot  # noqa: F401 — validate rendering dependencies before writing
    except ImportError as exc:
        raise RuntimeError("artifact smoke plotting requires the analysis extra (.[analysis])") from exc


def verify_runtime_source(root: Path = ROOT) -> None:
    """Reject stale regular installs before attributing results to this source.

    A regular install is supported only when every installed package source
    file matches the checkout. ``PYTHONPATH=src`` also satisfies this check.
    """
    import verify_repair
    expected_root = (root / "src/verify_repair").resolve()
    runtime_root = Path(verify_repair.__file__).resolve().parent
    if runtime_root == expected_root:
        return
    def hashes(directory):
        return {path.relative_to(directory).as_posix(): _sha256(path)
                for path in directory.rglob("*.py")}
    if hashes(runtime_root) != hashes(expected_root):
        raise RuntimeError("imported verify_repair package differs from this checkout; "
                           "reinstall this checkout or run with PYTHONPATH=src")


def run_smoke(output_dir: Path, *, include_learned: bool = False) -> dict:
    """Run the complete smoke into a new external directory; never overwrite."""
    output_dir = Path(output_dir).resolve()
    if output_dir.is_relative_to(ROOT):
        raise ValueError("smoke output directory must be outside the checkout")
    if output_dir.exists():
        raise FileExistsError(f"smoke output directory already exists: {output_dir}")
    verify_runtime_source()
    # Fail before writing anything if this fixed development seed ever collides
    # with a later frozen split inventory.
    split = json.loads((ROOT / SPLIT_MANIFEST).read_text(encoding="utf-8"))
    reserved = {entry["seed"] for entries in split["splits"].values() for entry in entries}
    reserved.update(split["reserved_development_seeds"])
    if SMOKE_SEED in reserved:
        raise ValueError("artifact smoke seed overlaps the frozen Step 7 split inventory")
    _check_plotting()
    predictor = None
    if include_learned:
        from verify_repair.learned_demand import XGBoostDemandPredictor
        predictor = XGBoostDemandPredictor.load(ROOT / FROZEN_MODEL)
    settings = smoke_settings(include_learned)
    if predictor is not None:
        settings["learned_predictor_id"] = predictor.model_id
        settings["learned_config"] = asdict(predictor.config)
    identity = source_identity()
    output_dir.mkdir(parents=True, exist_ok=False)
    _write_json(output_dir / "settings.json", settings)
    _write_json(output_dir / "source_identity.json", identity)
    _write_json(output_dir / "environment.json", environment_metadata())
    workload_path = output_dir / "workload.json"
    workload = generate_evolving(EvolvingConfig(**settings["workload"]))
    workload.write(workload_path)
    workload_hash = _sha256(workload_path)
    replay = settings["replay"]
    rows = list(run_experiment(
        [workload_path], settings["policies"], [(replay["verify_cost"], replay["repair_cost"])],
        refresh_interval_events=replay["refresh_interval_events"],
        repair_slots_per_tick=replay["repair_slots_per_tick"],
        measure_latency=replay["measure_latency"], stale_penalty=replay["stale_penalty"],
        budget_units=replay["budget_units"], budget_window_seconds=replay["budget_window_seconds"],
        queue_order=replay["queue_order"], budget_oracle_method=replay["budget_oracle_method"],
        learned_predictor=predictor,
    ))
    if _sha256(workload_path) != workload_hash:
        raise RuntimeError("replay modified the saved workload")
    if ({row["workload_sha256"] for row in rows} != {workload_hash}
            or len({row["trace_hash"] for row in rows}) != 1):
        raise RuntimeError("policy replays did not use identical saved inputs")
    write_rows(output_dir / "results.csv", rows, RESULT_FIELDS)
    summary = summarize_rows(read_rows([output_dir / "results.csv"]))
    write_rows(output_dir / "summary.csv", summary, summary_fields())
    _plot_results(rows, output_dir / "costs.png")
    files = {path.name: _sha256(path) for path in sorted(output_dir.iterdir())
             if path.name != "environment.json"}
    manifest = {
        "format": "artifact-smoke-v1", "settings_sha256": files["settings.json"],
        "source_sha256": identity["sha256"], "files": files,
        "environment": "environment.json", "environment_excluded_from_determinism": True,
        "workload_sha256": workload_hash, "trace_hash": rows[0]["trace_hash"],
        "policies": settings["policies"], "result_rows": len(rows),
        "query_count": sum(isinstance(event, QueryEvent) for event in workload.events),
        "change_count": sum(isinstance(event, CorrectionEvent) for event in workload.events),
        "purpose": settings["purpose"],
    }
    _write_json(output_dir / "manifest.json", manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="new directory outside this checkout")
    parser.add_argument("--include-learned", action="store_true",
                        help="also replay frozen P3/P3-hedged (requires the learned extra)")
    args = parser.parse_args()
    try:
        manifest = run_smoke(args.output_dir, include_learned=args.include_learned)
    except (ValueError, FileExistsError, RuntimeError) as exc:
        parser.exit(1, f"artifact smoke: {exc}\n")
    print(json.dumps(manifest, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
