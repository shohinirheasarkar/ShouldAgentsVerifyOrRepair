"""Summarize the Step 9 held-out runs into tables and figures.

Reads ``OUT/results/<stage>/<setting>/<trace>.csv`` files written by
``scripts/run_step9.py`` (only those with a ``.done`` completion marker) and
writes, into ``--dest`` (default ``docs/step9``):

* ``all_results.csv``: every per-seed row, with stage, setting, regime, and
  trace columns added;
* ``summary.csv``: mean and 95% t half-width across seeds per (stage,
  setting, regime, cost ratio, policy, group);
* ``paired.csv``: per-seed paired differences of total cost against a
  baseline policy (P1 by default, plus selected learned-policy contrasts),
  with 95% t intervals and win counts;
* ``fig_cost_vs_reference.png``: cost relative to the hindsight reference per
  regime and budget (measured costs);
* ``fig_paired_vs_p1.png``: paired differences against P1 (measured costs).

The reference is the budget-matched oracle when the run had a budget and the
unbudgeted hindsight oracle otherwise. Measured costs are milliseconds of
replayed LLM wall time; they are cost replay, not LLM-in-the-loop timings.

Usage:  PYTHONPATH=src python scripts/summarize_step9.py --out ../step9-artifacts
"""
from __future__ import annotations

import argparse
import csv
import re
from collections import defaultdict
from pathlib import Path

from verify_repair.experiments import confidence_interval

POLICY_ORDER = ("verify-only", "eager-refresh", "repair-on-first-access", "periodic-refresh",
                "oldest-first", "periodic-refresh-stale", "p1", "p2", "p3", "p3-hedged")
LABELS = {"verify-only": "Verify-Only", "eager-refresh": "Eager Refresh",
          "repair-on-first-access": "Repair-on-First-Access", "periodic-refresh": "Periodic Refresh",
          "oldest-first": "Oldest-First", "periodic-refresh-stale": "Periodic-Refresh-Stale",
          "p1": "P1", "p2": "P2", "p3": "P3", "p3-hedged": "P3-Hedged"}
CONTRASTS = [(policy, "p1") for policy in POLICY_ORDER if policy != "p1"] + [
    ("p3-hedged", "p2"), ("p3", "p2"), ("p3-hedged", "p3")]
METRICS = ("total_cost", "reference_cost", "cost_vs_reference", "regret_vs_reference",
           "verify_cost_total", "repair_cost_total", "stale_cost", "verifications", "repairs",
           "deferrals", "executed_from_queue", "still_queued", "peak_queue", "max_window_spend",
           "peak_backlog", "mean_backlog", "stale_exposure_hours", "mean_time_to_repair_s",
           "stale_source_uses", "budget_oracle_gap")
KEY = ("stage", "setting", "regime", "repair_cost", "policy", "group")


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def load(out: Path) -> list[dict]:
    rows = []
    for path in sorted((out / "results").glob("*/*/*.csv")):
        if not path.with_name(path.name + ".done").exists():
            continue
        stage, setting = path.parent.parent.name, path.parent.name
        trace = path.stem.split("--")[0]  # <trace>--<policy>.csv
        regime = re.sub(r"-10k-seed\d+$", "", trace)
        seed = int(re.search(r"seed(\d+)$", trace).group(1))
        with path.open(newline="") as stream:
            for row in csv.DictReader(stream):
                budgeted = bool(row.get("budget_oracle_cost"))
                reference = number(row["budget_oracle_cost"] if budgeted else row["oracle_cost"])
                total = number(row["total_cost"])
                row.update(stage=stage, setting=setting, regime=regime, trace=trace, trace_seed=seed,
                           reference_cost=reference,
                           cost_vs_reference=total / reference if reference else None,
                           regret_vs_reference=total - reference if reference is not None else None)
                rows.append(row)
    return rows


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in KEY)].append(row)
    out = []
    for key, members in sorted(groups.items()):
        entry = dict(zip(KEY, key), seeds=len(members))
        for metric in METRICS:
            values = [number(r.get(metric)) for r in members]
            values = [v for v in values if v is not None]
            if values:
                mean, half = confidence_interval(values)
                entry[f"{metric}_mean"], entry[f"{metric}_ci95"] = mean, half
        out.append(entry)
    return out


def paired(rows):
    by = defaultdict(dict)
    for row in rows:
        by[(row["stage"], row["setting"], row["regime"], row["repair_cost"], row["group"])][
            (row["policy"], row["trace_seed"])] = number(row["total_cost"])
    out = []
    for (stage, setting, regime, repair_cost, group), costs in sorted(by.items()):
        for policy, baseline in CONTRASTS:
            seeds = sorted(s for p, s in costs if p == policy and (baseline, s) in costs)
            if not seeds:
                continue
            diffs = [costs[(policy, s)] - costs[(baseline, s)] for s in seeds]
            ratios = [costs[(policy, s)] / costs[(baseline, s)] for s in seeds if costs[(baseline, s)]]
            mean, half = confidence_interval(diffs)
            rmean, rhalf = confidence_interval(ratios) if ratios else (None, None)
            out.append({"stage": stage, "setting": setting, "regime": regime, "repair_cost": repair_cost,
                        "group": group, "policy": policy, "baseline": baseline, "seeds": len(seeds),
                        "mean_difference": mean, "difference_ci95": half,
                        "ci_low": mean - half if half is not None else None,
                        "ci_high": mean + half if half is not None else None,
                        "mean_ratio": rmean, "ratio_ci95": rhalf,
                        "policy_cheaper_seeds": sum(d < 0 for d in diffs)})
    return out


def write(path: Path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def plots(summary, pairs, dest: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {"verify-only": "#2a78d6", "eager-refresh": "#eb6834", "repair-on-first-access": "#1baf7a",
              "periodic-refresh": "#eda100", "oldest-first": "#e87ba4", "periodic-refresh-stale": "#9c9a92",
              "p1": "#008300", "p2": "#6250d6", "p3": "#c0392b", "p3-hedged": "#7f4f24"}
    settings = ("measured-unlimited", "measured-B300", "measured-B100")
    regimes = ("stable", "bursty", "shifting")
    fig, axes = plt.subplots(len(regimes), len(settings), figsize=(12, 9), sharex=True)
    for i, regime in enumerate(regimes):
        for j, setting in enumerate(settings):
            ax = axes[i][j]
            rows = {r["policy"]: r for r in summary if r["stage"] == "primary" and r["setting"] == setting
                    and r["regime"] == regime and r["group"] == "all" and "cost_vs_reference_mean" in r}
            names = [p for p in POLICY_ORDER if p in rows]
            ys = range(len(names))
            ax.barh(list(ys), [rows[p]["cost_vs_reference_mean"] for p in names],
                    xerr=[rows[p].get("cost_vs_reference_ci95") or 0 for p in names],
                    color=[colors[p] for p in names], capsize=2)
            ax.set_yticks(list(ys), [LABELS[p] for p in names] if j == 0 else [""] * len(names), fontsize=8)
            ax.invert_yaxis()
            ax.axvline(1.0, color="#1f1f1e", linewidth=0.8)
            ax.set_title(f"{regime}, {setting.replace('measured-', '')}", fontsize=9)
            ax.spines[["top", "right"]].set_visible(False)
    for ax in axes[-1]:
        ax.set_xlabel("cost / hindsight reference")
    fig.suptitle("Step 9 held-out 10K: cost relative to the hindsight reference "
                 "(measured-cost replay, 5 seeds, 95% CI)", fontsize=10)
    fig.tight_layout()
    fig.savefig(dest / "fig_cost_vs_reference.png", dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(1, len(settings), figsize=(12, 4.5), sharey=True)
    contrasts = [p for p in POLICY_ORDER if p not in ("p1", "periodic-refresh-stale")]
    for j, setting in enumerate(settings):
        ax = axes[j]
        for k, regime in enumerate(regimes):
            rows = {r["policy"]: r for r in pairs if r["stage"] == "primary" and r["setting"] == setting
                    and r["regime"] == regime and r["group"] == "all" and r["baseline"] == "p1"}
            for n, policy in enumerate(contrasts):
                if policy in rows and rows[policy]["mean_ratio"] is not None:
                    r = rows[policy]
                    ax.errorbar(r["mean_ratio"], n + (k - 1) * 0.25, xerr=r["ratio_ci95"] or 0, fmt="o",
                                color=("#2a78d6", "#eb6834", "#6250d6")[k], markersize=4, capsize=2,
                                label=regime if n == 0 else None)
        ax.axvline(1.0, color="#1f1f1e", linewidth=0.8)
        ax.set_yticks(range(len(contrasts)), [LABELS[p] for p in contrasts], fontsize=8)
        ax.invert_yaxis()
        ax.set_title(setting.replace("measured-", ""), fontsize=9)
        ax.set_xscale("log")
        ax.set_xlabel("total cost / P1 (paired by seed)")
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(dest / "fig_paired_vs_p1.png", dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dest", type=Path, default=Path("docs/step9"))
    parser.add_argument("--no-plots", action="store_true")
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    rows = load(args.out)
    if not rows:
        raise SystemExit("no completed result files")
    summary, pairs = summarize(rows), paired(rows)
    write(args.dest / "all_results.csv", rows)
    write(args.dest / "summary.csv", summary)
    write(args.dest / "paired.csv", pairs)
    if not args.no_plots:
        plots(summary, pairs, args.dest)
    print(f"rows={len(rows)} summary={len(summary)} paired={len(pairs)} dest={args.dest}")


if __name__ == "__main__":
    main()
