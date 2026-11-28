# Step 7 validation — November 28, 2026

## Checks and results

All core commands used `.venv311/bin/python` (Python 3.11.16), with checkout
imports through pytest's configured `pythonpath` or `PYTHONPATH=src`.
Native training used XGBoost 3.2.0 and NumPy 2.4.6; SciPy was 1.17.1.

| Check | Result |
| --- | --- |
| Baseline complete core suite before implementation | 860 passed, 2 deselected |
| Existing P1/P2/CLI/scoring/cost focused regressions | 320 passed |
| Independent P1/P2/budget/oracle/cost regressions | 472 passed |
| Intermediate complete core suites, including an independent run | 935 passed, 2 deselected |
| Final new P3 feature/policy/integration/training regressions | 114 passed |
| Final P3 regressions plus existing CLI suite | 144 passed |
| Complete core suite, including final CSV format fix | 974 passed, 2 deselected; repeated runs in 55.91 s and 51.03 s |
| Native XGBoost study repeated from new output directories | 56 files byte-identical; all 320 decision rows identical except wall time |
| Saved/reloaded predictor versus native booster | 100 development predictions exactly equal |
| Frozen P3 and P3-Hedged toy CLI | Both complete; current evidence, zero stale uses |
| Frozen P3-Hedged toy replay repeated | Logs byte-identical |
| Native measured-cost budgeted experiment (P1/P2/P3/P3-Hedged) | 16 rows; shared workload/trace hashes, no overspend, nonnegative exact budget-oracle regret |
| BGE-M3 + FAISS integration, existing cached weights, offline flags | 1 passed on Python 3.13.3 (`.venv`) |
| Eager-refresh hybrid toy CLI, cached weights, offline flags | Complete; 6 repairs, zero stale uses |
| Diff whitespace check | `git diff --check` passed |

Core tests remain offline and do not import XGBoost or download model weights.
Live four-bit LLM integration was not run: this macOS workspace has no
supported CUDA GPU runtime. No generative LLM call was added to deterministic
maintenance. Fact-history immutability, temporal resolution, exact provenance,
deterministic replay, and future-demand isolation retain their regression
coverage.

## What the new regressions establish

- Features precede the current access and depend only on completed accesses,
  current source-change history, current complexity, and available estimates.
  Appending or changing future suffixes preserves earlier features/actions.
- Fresh, stale, and multiple-hit accesses count exactly once. Source changes
  and effective expiry reset post-change observations, deduplicate DAG paths,
  preserve uninterrupted stale age, and retain lifetime history.
- Failed VERIFY/REPAIR and failures after nested repair roll back both history
  tables and summary/provenance transitions and restore semantic indexes.
- P3 and its hedge preserve exact decimal/free-cost rules; deliberately bad
  high/low forecasts expose their distinct behavior. The hedge keeps P1's
  deadline. Zero/tight budgets, denial, retagging, queue reset, and reservations
  stay inside the existing engine.
- Splits are disjoint by seeds and source/event hashes, including relabeled
  duplicates. Midterm seeds 1–5 cannot enter training or final tests.
  Labels exclude the current access, respect event sequence and effective
  expiry, and exclude right-censored tails. Train/dev-only fitting rejects
  mismatched feature schema, decay configuration, horizon, and invalid values.
- Frozen native model checksums, feature order, CLI option validation, input
  preservation through hard links/symlinks, run hashes, and result grouping
  include the new model/trust settings. Timing remains opt-in.

## Independent implementation review

Separate code-review agents examined feature/policy logic, engine integration,
and split/training/freezing logic. Review findings were resolved and covered
by regressions: mixed P2/export half-lives, floating-point budget residues,
feature-group membership after schema changes, unrepresentable horizons,
training/runtime feature-configuration mismatch, and inference-call reporting
when timing is disabled. This is agent review, not owner acceptance or the
human teammate reproduction required by final-plan Step 8.

## Native budget smoke command

```bash
PYTHONPATH=src python -m verify_repair.cli run-experiment \
  --workload /tmp/step7-p3-dev-final-20261128/workloads/dev-stable-seed7201.json \
  --policies p1 p2 p3 p3-hedged \
  --p3-model docs/step7/frozen/manifest.json \
  --cost-profile docs/step6/zaratan_24312071/cost_profile_wall_ms.json \
  --budget 6642.90130714419 --output /tmp/step7-p3-budget-reproduction.csv
```

Use the documented OpenMP prefix when needed on this workspace. The saved
result is [`native_budget_smoke.csv`](native_budget_smoke.csv). Budget windows
are one hour, queue order is `predicted-savings`, the budget oracle is exact,
and schedule defaults are 100 events/one slot. This is a development smoke
check. Test/unseen-shift evaluation, audit, 10K/100K experiments, and any
research-performance conclusion remain later scoped steps. No commit or push
was performed.
