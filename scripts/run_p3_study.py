#!/usr/bin/env python3
"""Generate disjoint splits, train P3, and freeze development-only settings."""
import argparse
import json
from pathlib import Path

from verify_repair.costs import read_cost_profile
from verify_repair.p3_training import run_study


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="new directory outside Git")
    parser.add_argument("--memories", type=int, default=60, help="memories per trace (default: 60)")
    parser.add_argument("--training-seed", type=int, default=7701)
    parser.add_argument("--cost-profile", type=Path, default=Path(__file__).resolve().parents[1]
                        / "docs/step6/zaratan_24312071/cost_profile_wall_ms.json")
    parser.add_argument("--nominal-only", action="store_true", help="omit measured-cost replay")
    parser.add_argument("--measure-inference", action="store_true", help="record local wall-time inference overhead")
    args = parser.parse_args()
    profile = None if args.nominal_only else read_cost_profile(args.cost_profile)
    summary = run_study(args.output_dir, memories=args.memories, cost_profile=profile,
                        training_seed=args.training_seed, measure_inference=args.measure_inference)
    print(json.dumps(summary, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
