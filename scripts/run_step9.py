"""Final-plan Step 9: held-out 10K controlled experiments (resumable runner).

Generates the held-out synthetic-v2 traces, then replays every policy on the
same saved traces under each setting, one ``run-experiment`` subprocess per
(trace, setting, policy) job, several in parallel (each job re-solves its
hindsight reference, under 30 s at 10K; small jobs lose little on a restart). Existing outputs are
skipped, so an interrupted run resumes. Analysis is a separate step
(``scripts/summarize_step9.py``).

Held-out seeds 9101-9105 are disjoint from every seed used so far
(midterm 1-5, pilot 2001, Step 7 train/dev/test/shift 7101-7402, smoke 8801).
Traces use Step 7's generator settings, so the frozen P3 predictor sees the
same feature distribution it was trained on: 1-6 facts per summary, three
changes per memory, fan-out 3, shared-fact rate 0.25, three demand phases.

Settings (``--stage``):

* ``primary``: stable / bursty / shifting x 5 seeds; corrected v6 wall-ms cost
  profile; lambda = 2,000 ms; budget unlimited, 300, and 100 mean repairs per
  one-hour window (budget-aware oracle solved within a 0.1% MIP gap).
* ``nominal``: stable x 5 seeds; c_v = 1, c_r in {2, 5, 10}; lambda = 10;
  unlimited (nominal versus measured cost ablation).
* ``ablation``: stable x 3 seeds with 1 or 6 changes per memory (correction
  rate) and 1-2 or 5-6 facts per summary (summary complexity); measured
  profile, unlimited budget.

Usage (from the repository root, OUT outside Git; the learned extra and an
OpenMP runtime are needed for P3):

    PYTHONPATH=src python scripts/run_step9.py --out ../step9-artifacts --jobs 4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SEEDS = (9101, 9102, 9103, 9104, 9105)
ABLATION_SEEDS = SEEDS[:3]
POLICIES = ("verify-only", "eager-refresh", "repair-on-first-access", "periodic-refresh",
            "oldest-first", "p1", "p2", "periodic-refresh-stale", "p3", "p3-hedged")
PROFILE = "docs/step6/zaratan_24312071/cost_profile_wall_ms.json"
P3_MODEL = "docs/step7/frozen/manifest.json"
MEASURED_LAMBDA_MS = 2000
BUDGET_REPAIRS_PER_HOUR = (None, 300, 100)
ORACLE_GAP = 0.001  # exact budget oracle stopped within 0.1% (proven optimality is too slow at 10K)
BASE = ("--memories", "10000", "--phases", "3", "--fan-out", "3", "--shared-fact-rate", "0.25")


def trace_specs(stage: str):
    """(name, generate-evolving arguments) for a stage's traces."""
    if stage in ("primary", "nominal"):
        modes = ("stable", "bursty", "shifting") if stage == "primary" else ("stable",)
        for mode in modes:
            for seed in SEEDS:
                yield f"{mode}-10k-seed{seed}", (*BASE, "--seed", str(seed), "--demand-mode", mode,
                                                 "--changes-per-memory", "3", "--facts-per-summary", "1", "6")
    else:
        variants = {"changes1": ("--changes-per-memory", "1", "--facts-per-summary", "1", "6"),
                    "changes6": ("--changes-per-memory", "6", "--facts-per-summary", "1", "6"),
                    "facts1-2": ("--changes-per-memory", "3", "--facts-per-summary", "1", "2"),
                    "facts5-6": ("--changes-per-memory", "3", "--facts-per-summary", "5", "6")}
        for variant, extra in variants.items():
            for seed in ABLATION_SEEDS:
                yield f"stable-{variant}-10k-seed{seed}", (*BASE, "--seed", str(seed),
                                                           "--demand-mode", "stable", *extra)


def repair_estimate() -> float:
    profile = json.loads(Path(PROFILE).read_text())
    samples = profile["operations"]["repair"]["all"]
    return sum(samples) / len(samples)


def settings(stage: str):
    """(setting name, run-experiment arguments)."""
    if stage == "nominal":
        yield "nominal-cr2-5-10", ("--verify-cost", "1", "--repair-costs", "2", "5", "10",
                                   "--stale-penalty", "10")
        return
    measured = ("--cost-profile", PROFILE, "--stale-penalty", str(MEASURED_LAMBDA_MS))
    budgets = BUDGET_REPAIRS_PER_HOUR if stage == "primary" else (None,)
    for repairs in budgets:
        if repairs is None:
            yield "measured-unlimited", measured
        else:
            yield f"measured-B{repairs}", (*measured, "--budget", repr(repairs * repair_estimate()),
                                           "--budget-oracle-gap", str(ORACLE_GAP))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def done_marker(target: Path) -> Path:
    return target.with_name(target.name + ".done")


MIN_FREE_BYTES = 6 * 10**9  # wait for disk space before starting a job (a full disk froze the test Mac)


def run(command, log: Path, target: Path | None = None) -> int:
    while shutil.disk_usage(log.parent).free < MIN_FREE_BYTES:
        print(f"waiting: under {MIN_FREE_BYTES // 10**9} GB free", flush=True)
        time.sleep(60)
    start = time.monotonic()
    try:
        with log.open("w") as stream:
            code = subprocess.call(command, stdout=stream, stderr=subprocess.STDOUT)
            stream.write(f"\nexit={code} seconds={time.monotonic() - start:.1f}\n")
    except OSError as error:  # e.g. disk full: fail this job only; a rerun retries it
        print(f"job failed ({error}): {log.name}", flush=True)
        return 1
    if code == 0 and target is not None:
        done_marker(target).touch()  # run-experiment creates its output early; only this marks completion
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--stage", nargs="+", default=["primary", "nominal", "ablation"],
                        choices=["primary", "nominal", "ablation"])
    parser.add_argument("--settings", nargs="+", help="only run these setting names")
    parser.add_argument("--emit", type=Path, metavar="DIR",
                        help="write generate.txt and jobs.txt (one shell line per job, for a Slurm "
                             "array) into DIR instead of running anything; call again after "
                             "generation to record trace hashes")
    parser.add_argument("--skip-running", action="store_true",
                        help="leave unfinished outputs alone (another runner is writing them)")
    args = parser.parse_args()
    out = args.out.resolve()
    (out / "workloads").mkdir(parents=True, exist_ok=True)
    (out / "logs").mkdir(exist_ok=True)
    python = sys.executable

    manifest_path = out / "workloads" / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    traces = {}
    generate: list[str] = []
    for stage in args.stage:
        for name, gen_args in trace_specs(stage):
            path = out / "workloads" / f"{name}.json"
            if not path.exists() and args.emit:
                line = shlex.join([python, "-m", "verify_repair.cli", "generate-evolving", *gen_args,
                                   "--output", str(path)])
                if line not in generate:  # stages share traces (nominal reuses the stable ones)
                    generate.append(line)
                traces.setdefault(stage, []).append((name, path))
                continue
            if not path.exists():
                code = run([python, "-m", "verify_repair.cli", "generate-evolving", *gen_args,
                            "--output", str(path)], out / "logs" / f"generate-{name}.txt")
                if code:
                    raise SystemExit(f"generation failed: {name}")
            if name not in manifest:
                manifest[name] = {"arguments": list(gen_args), "sha256": sha256(path)}
            traces.setdefault(stage, []).append((name, path))
    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")

    jobs = []
    for stage in args.stage:
        for setting, run_args in settings(stage):
            if args.settings and setting not in args.settings:
                continue
            for name, path in traces[stage]:
                for policy in POLICIES:
                    target = out / "results" / stage / setting / f"{name}--{policy}.csv"
                    if done_marker(target).exists():
                        continue
                    if target.exists():
                        if args.skip_running:
                            continue
                        target.unlink()  # partial output from an interrupted run
                    target.parent.mkdir(parents=True, exist_ok=True)
                    command = [python, "-m", "verify_repair.cli", "run-experiment",
                               "--workload", str(path), "--policies", policy, *run_args,
                               "--output", str(target)]
                    if policy.startswith("p3"):
                        command += ["--p3-model", P3_MODEL]
                    jobs.append((command, out / "logs" / f"{stage}--{setting}--{name}--{policy}.txt", target))
    # Longest first (shifting traces have three times the queries).
    jobs.sort(key=lambda job: "shifting" not in str(job[1]))
    if args.emit:
        args.emit.mkdir(parents=True, exist_ok=True)
        (args.emit / "generate.txt").write_text("".join(line + "\n" for line in generate))
        lines = []
        for command, log, target in jobs:
            done = shlex.quote(str(done_marker(target)))
            lines.append(f"[ -e {done} ] || {{ rm -f {shlex.quote(str(target))}; {shlex.join(command)} "
                         f"> {shlex.quote(str(log))} 2>&1 && touch {done}; }}\n")
        (args.emit / "jobs.txt").write_text("".join(lines))
        print(f"emitted {len(generate)} generation and {len(lines)} job lines to {args.emit}", flush=True)
        write_run_info(out, args)
        return 0
    print(f"{len(jobs)} jobs, {args.jobs} parallel", flush=True)
    failures = 0
    with ThreadPoolExecutor(args.jobs) as pool:
        for done, code in enumerate(pool.map(lambda job: run(*job), jobs), 1):
            failures += bool(code)
            if done % 10 == 0 or done == len(jobs):
                print(f"{done}/{len(jobs)} done, {failures} failed", flush=True)
    write_run_info(out, args)
    return 1 if failures else 0


def write_run_info(out: Path, args) -> None:
    (out / "run_info.json").write_text(json.dumps({
        "git_head": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
        "python": sys.version, "stages": args.stage, "jobs": args.jobs,
        "cost_profile": PROFILE, "p3_model": P3_MODEL, "lambda_ms": MEASURED_LAMBDA_MS,
        "repair_estimate_ms": repair_estimate(), "budget_repairs_per_hour": BUDGET_REPAIRS_PER_HOUR, "oracle_gap": ORACLE_GAP,
        "dyld_library_path": os.environ.get("DYLD_LIBRARY_PATH"),
    }, indent=1) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
