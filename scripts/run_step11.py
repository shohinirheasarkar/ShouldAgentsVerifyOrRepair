"""Final-plan Step 11: 100K measured-cost replay and a 10K-versus-100K scaling profile.

Generates a 100,000-memory synthetic-v2 trace with the Step 9 generator
settings (held-out seed 9101, stable demand), then replays the selected
policies on it and on the matching 10K trace under the same settings:
the corrected v6 wall-ms cost profile, lambda = 2,000 ms, and

* no budget, and
* a budget of 100 mean repairs per hour per 10,000 memories (100 at 10K,
  1,000 at 100K), with the budget-aware oracle solved within a 0.1% MIP gap.

Each (size, setting, policy) replay runs as its own process under ``/usr/bin/time -l`` (macOS) or
``-v`` (Linux), so peak resident memory and wall time are measured per
replay. Runs execute one at a time, so timings are not distorted by
other jobs. ``scaling.json`` records trace size and events, wall seconds,
events per second, peak RSS, and output sizes. Results are cost replay, not
100K LLM-in-the-loop measurements.

Usage (from the repository root; OUT outside Git, several GB):

    PYTHONPATH=src python scripts/run_step11.py --out ../step11-artifacts
"""
from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

POLICIES = ("verify-only", "eager-refresh", "repair-on-first-access", "periodic-refresh",
            "oldest-first", "p1", "p2", "periodic-refresh-stale", "p3", "p3-hedged")
PROFILE = "docs/step6/zaratan_24312071/cost_profile_wall_ms.json"
P3_MODEL = "docs/step7/frozen/manifest.json"
SEED = 9101
GENERATOR = ("--seed", str(SEED), "--demand-mode", "stable", "--phases", "3", "--changes-per-memory", "3",
             "--facts-per-summary", "1", "6", "--fan-out", "3", "--shared-fact-rate", "0.25")


def repair_estimate() -> float:
    samples = json.loads(Path(PROFILE).read_text())["operations"]["repair"]["all"]
    return sum(samples) / len(samples)


def timed(command: list[str], log: Path) -> dict:
    flag = "-l" if platform.system() == "Darwin" else "-v"
    start = time.monotonic()
    with log.open("w") as stream:
        code = subprocess.call(["/usr/bin/time", flag, *command], stdout=stream, stderr=subprocess.STDOUT)
    seconds = time.monotonic() - start
    text = log.read_text()
    if platform.system() == "Darwin":
        match = re.search(r"(\d+)\s+maximum resident set size", text)
        peak_mb = int(match.group(1)) / 2**20 if match else None
    else:
        match = re.search(r"Maximum resident set size \(kbytes\): (\d+)", text)
        peak_mb = int(match.group(1)) / 1024 if match else None
    return {"exit": code, "wall_seconds": round(seconds, 1), "peak_rss_mb": round(peak_mb, 1) if peak_mb else None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sizes", type=int, nargs="+", default=[10000, 100000])
    parser.add_argument("--settings", nargs="+", default=["unlimited", "budgeted"])
    parser.add_argument("--policies", nargs="+", default=list(POLICIES), choices=POLICIES)
    args = parser.parse_args()
    out = args.out.resolve()
    for sub in ("workloads", "results", "logs"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    python = sys.executable
    record_path = out / "scaling.json"
    record = json.loads(record_path.read_text()) if record_path.exists() else {"runs": {}}
    record.update(git_head=subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
                  python=sys.version, platform=platform.platform(), machine=platform.machine(),
                  cost_profile=PROFILE, p3_model=P3_MODEL, policies=list(POLICIES))

    for size in args.sizes:
        label = f"{size // 1000}k"
        trace = out / "workloads" / f"stable-{label}-seed{SEED}.json"
        if not trace.exists():
            gen = timed([python, "-m", "verify_repair.cli", "generate-evolving", "--memories", str(size),
                         *GENERATOR, "--output", str(trace)], out / "logs" / f"generate-{label}.txt")
            if gen["exit"]:
                raise SystemExit(f"generation failed for {label}")
            summary = (out / "logs" / f"generate-{label}.txt").read_text().splitlines()[0]
            record["runs"][f"generate-{label}"] = {**gen, "summary": re.sub(r" output=.*", "", summary)}
        record["runs"].setdefault(f"trace-{label}", {"bytes": trace.stat().st_size})
        for setting in args.settings:
            for policy in args.policies:
                name = f"{label}-{setting}-{policy}"
                target = out / "results" / f"{name}.csv"
                if name in record["runs"] and record["runs"][name]["exit"] == 0:
                    continue
                target.unlink(missing_ok=True)
                command = [python, "-m", "verify_repair.cli", "run-experiment", "--workload", str(trace),
                           "--policies", policy, "--cost-profile", PROFILE, "--stale-penalty", "2000",
                           "--output", str(target)]
                if policy.startswith("p3"):
                    command += ["--p3-model", P3_MODEL]
                if setting == "budgeted":
                    repairs = 100 * size / 10000
                    command += ["--budget", repr(repairs * repair_estimate()), "--budget-oracle-gap", "0.001"]
                print(f"running {name}", flush=True)
                result = timed(command, out / "logs" / f"{name}.txt")
                result.update(size=size, setting=setting, policy=policy,
                              budget_repairs_per_hour=100 * size / 10000 if setting == "budgeted" else None,
                              output_bytes=target.stat().st_size if target.exists() else None)
                record["runs"][name] = result
                record_path.write_text(json.dumps(record, indent=1) + "\n")
                print(name, result, flush=True)
    record_path.write_text(json.dumps(record, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
