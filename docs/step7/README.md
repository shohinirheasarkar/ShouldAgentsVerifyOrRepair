# Step 7 — Causal learned demand and hedged P3

This implements final-plan Step 7. The model predicts **additional retrieved
summary accesses in the next hour, stopping at the next relevant source
change**, from state available before the current access. The current access
is excluded from the label. Effective temporary-exception expiry is a source
change. Future counts and workload groups remain evaluator-only.

## Runtime contract

`learned_demand.py` defines the versioned `p3-features-v1` numeric schema,
transactional feature history, and the optional CPU XGBoost adapter. Features
cover completed access count, decayed frequency, recency, access count since
the latest change, change count/type/age, summary and dependency complexity,
fixed cost estimates, and the budget currently available. IDs, demand groups,
trace length, future events, and future realized cost draws are excluded.
Missing recency/change age uses the fixed value −1. No fitted preprocessing
is needed for these numeric tree inputs.

The engine builds features before observing the current access. It commits
exactly one observation with successful maintenance, including accesses to
fresh summaries; failures roll back both history tables and summary changes
and recover semantic indexes. Changes reset the episode access count once per
affected summary, including transitive dependencies. Repair preserves access
and change history. P1's verification counter and the uninterrupted
`stale_since` semantics are unchanged.

Both policies are storage-free and use the existing shared-budget engine:

| Policy | Decision on a stale access |
| --- | --- |
| `p3` | Repair when `(1 + predicted additional accesses) * c_v >= c_r`; otherwise verify. Trust every available finite forecast, including cold starts. |
| `p3-hedged` | Follow P1 at its exact switching deadline. Before then, allow prediction-driven repair only with sufficient lifetime and post-change observations, recent access, and forecast cost at least `trust_margin * c_r`. |

Missing forecasts use P1. Invalid features/model output fail loudly. Free-cost
and exact decimal boundaries follow P1. The default confidence gates require
three completed lifetime accesses, two since the most recent change, and a
last access within the one-hour half-life. These are explicit heuristics,
not calibrated probabilities. A low forecast may delay fully trusting P3
beyond P1. A wrong high forecast can cause unnecessary repair even with the
hedge. No general competitive bound is claimed, particularly under shared
budgets, recurrent changes, finite forecast horizons, or measured-cost replay.

Denied repairs are verified and queued by the existing engine. Queue order
retains Step 3's past-only decayed-demand estimator and deterministic ties.
The learned policies do not bypass reservations, resets, invalidation, or
refund handling. Policies see fixed cost-profile estimates and available
past spending; future keyed cost draws remain hidden.

## Use the frozen predictor

Install the optional CPU dependency with the same interpreter used for the
CLI. The deterministic maintenance path and core tests do not load XGBoost
or a generative model. The `learned` extra pins the frozen model's XGBoost
3.2.0 runtime. On macOS, XGBoost additionally needs an OpenMP runtime
(`brew install libomp` on a normal Homebrew setup).

```bash
python -m pip install '.[dev,learned]'
PYTHONPATH=src python -m verify_repair.cli run-toy --policy p3 \
  --p3-model docs/step7/frozen/manifest.json
PYTHONPATH=src python -m verify_repair.cli run-synthetic \
  --workload /tmp/workload-v2.json --policy p3-hedged \
  --p3-model docs/step7/frozen/manifest.json --budget 10
PYTHONPATH=src python -m verify_repair.cli run-experiment \
  --workload /tmp/workload-v2.json --policies p1 p2 p3 p3-hedged \
  --p3-model docs/step7/frozen/manifest.json \
  --cost-profile docs/step6/zaratan_24312071/cost_profile_wall_ms.json \
  --output /tmp/p3-comparison.csv
```

The model manifest fixes schema/order, horizon, half-life, trust settings,
training seed, selected model settings, and dataset hashes. Loading verifies
the native model checksum and feature order. Model identity and actual trust
margin participate in run hashes and experiment grouping. `--p3-trust-margin`
is an explicit development override for `p3-hedged`. Existing default
experiments still run the original eight policies; opt into P3 explicitly.
Timing stays off for deterministic replay. With `--measure-latency` on
`run-experiment`, query timing includes feature extraction and inference;
component logs distinguish `demand_features` and `demand_inference`.

## Training and evaluation protocol

The reproducible study script creates and hashes train/dev/test/unseen-shift
saved workloads **before fitting**. Midterm seeds 1–5 are reserved for
development and cannot enter training. Train, dev, test, and unseen-shift
seed sets are disjoint. Stable/bursty traces train and tune the predictor;
three-phase shifting traces are reserved as unseen shift. Test and shift
traces are generated and validated but not scored during Step 7 development.

Feature export replays the production engine, then an offline labeler joins
later successful accesses and relevant source-change boundaries. Rows whose
target horizon extends past the trace end without an observed intervening
change are censored and excluded from fitting. Training uses stale-access
rows only. Hyperparameters and hedge settings are selected on development
traces only. Ablations retrain without each feature group; decision replay
compares P1 (no prediction), P3 (no hedge), and hedge trust sensitivity.
Feature-group ablations remove predictor inputs while keeping the hedge gates
and engine fixed.

## Saved development handoff (November 28, 2026)

The study saved 16 traces with 60 memories each, 1–6 facts per memory,
repeated changes, and bounded shared-fact fan-out. Training uses seeds
7101–7103 (stable/bursty); development uses 7201–7202 (stable/bursty).
Seeds 7301–7302 (stable/bursty) and 7401–7402 (three-phase shifting) are
reserved for later tests. The saved split inventory is
[`workloads/split_manifest.json`](workloads/split_manifest.json). Only the
inventory is kept in Git; its referenced traces are in the external study
directories and can be regenerated with the command below.

There are 2,962 eligible training rows and 1,860 eligible development rows;
265 exported train/dev rows are right-censored. The full predictor selected
depth 4 and 64 boosting rounds from depths {2,4} and rounds {32,64} using
development RMSE (2.07688 additional accesses). Training seed is 7701;
XGBoost 3.2.0 runs on CPU with one thread. The selected hedge margin is 1.0,
chosen by summed development decision cost under the corrected v6 wall-time
profile across unlimited and two-mean-repairs-per-hour budgets.

[`frozen/manifest.json`](frozen/manifest.json) and
[`frozen/model.json`](frozen/model.json) are the runnable frozen predictor.
The manifest's SHA-256/model ID is
`54a22cf35522726f8add2e1d83646cebc5c52523a3aaa847675359128f9ca1c9`.
[`models/`](models/) retains all five fitted variants, their training metadata,
feature importances, and exact feature-row hashes.
[`development_decision_costs.csv`](development_decision_costs.csv) contains
320 paired development rows; [`development_summary.csv`](development_summary.csv)
sums each compatible setting across the four dev traces. Nominal ratios
2/5/10 and measured replay are kept separate.

For the measured profile, summed **replayed maintenance seconds** are:

| Policy | Unlimited | Two mean repairs/hour |
| --- | ---: | ---: |
| P1 | 1,405.67 | 1,513.70 |
| P2 | 1,287.90 | 1,439.26 |
| P3 | 1,328.23 | 1,544.84 |
| P3-Hedged (margin 1.0) | 1,371.80 | 1,498.33 |

P3 loses to P1 under the tight measured budget; P2 is cheaper than both
learned variants on these development seeds. Margins 1.5 and 2.0 coincide
with P1 in the measured comparisons. Removing access history also coincides
with P1; removing change history or complexity has mixed small effects.
These results do not establish held-out superiority or cure P2's carry-over
problem. Cost/budget inputs are constant in the VERIFY-only training export;
removing them has no effect in this study. DAG parent/child counts are also
zero in these generated traces (shared-fact fan-out uses source slots).
Their availability is tested, but these ablations cannot establish their
predictive value. The final held-out study remains Step 9.

With timing enabled, the measured unbudgeted development runs observed
mean CPU inference overhead of 0.056 ms for P3 (1,167 forecasts) and
0.057 ms for the selected hedge (1,004 forecasts). Mean feature extraction
was approximately 0.017 ms per retrieved-summary access. These are local
wall-clock observations from this run, subject to machine load, separate
from the GPU cost samples being replayed. Per-run distributions and counts
are in the development CSV.

Reproduce into a **new external directory**:

```bash
PYTHONPATH=src python scripts/run_p3_study.py \
  --output-dir /tmp/step7-p3-reproduction --memories 60 \
  --cost-profile docs/step6/zaratan_24312071/cost_profile_wall_ms.json \
  --measure-inference
```

The original complete outputs are at
`/tmp/step7-p3-dev-final-20261128`; the independent repeat is at
`/tmp/step7-p3-dev-repeat-20261128`. On this macOS workspace the runs used
`.venv311/bin/python` and an existing OpenMP library. One working command
prefix is
`DYLD_LIBRARY_PATH=/Library/Frameworks/R.framework/Versions/4.5-arm64/Resources/lib`.
No system library installation or model download was needed.
CSV copies in Git use LF line endings; their records match the original
raw study files, which retain their original line endings. New study exports
also use LF consistently with the existing experiment writer.

[`reproducibility.json`](reproducibility.json) records the comparison:
56 of 57 files are byte-identical, including all saved workloads, exported
features, model files, and manifests. The remaining CSV matches on all 320
rows after excluding its five wall-time columns. The frozen CLI replay also
produces byte-identical logs, and 100 loaded adapter predictions exactly
match the native booster. See [`validation.md`](validation.md) for checks,
limits, and independent review findings.

Large generated traces, feature rows, and raw logs belong outside Git. The
small frozen model, split hashes, analysis tables, and validation evidence
are retained here. These are controlled development checks, not held-out
results, measured LLM inference costs, owner acceptance, or a substitute for
final-plan Steps 8–11.
