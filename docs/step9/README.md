# Step 9: held-out 10K controlled experiments

Final-plan Step 9 compares all ten policies on held-out synthetic-v2 traces
under measured costs, three demand regimes, and three budgets. It also runs
targeted ablations and a nominal-cost comparison.

**What these results are.** They come from **measured-cost replay**: each
VERIFY and REPAIR is charged a cost drawn from LLM wall times measured on a
Zaratan H100 (Step 6 profile `llm-wall_ms-pilot2001`). The runs make no LLM
calls. Costs are in milliseconds. Every policy replays the same saved traces
and the same keyed cost draws. "Cost / reference" is total cost divided by
the hindsight oracle's cost; 1.00 is perfect.

## Setup

| Item | Value |
| --- | --- |
| Held-out seeds | 9101–9105, disjoint from every earlier seed (midterm 1–5, pilot 2001, Step 7 splits 7101–7402, smoke 8801) |
| Workload | synthetic-v2, 10,000 memories, 3 demand phases, 3 changes per memory, 1–6 facts per summary, fan-out 3, shared-fact rate 0.25 (the generator settings P3 was trained on) |
| Demand regimes | stable, bursty, shifting |
| Costs | v6 wall-ms profile, drawn per summary fact count; policies see the pooled means (VERIFY 886 ms, REPAIR 3,321 ms, ρ ≈ 3.75) |
| Stale-use penalty λ | 2,000 ms |
| Budgets | unlimited; 300 and 100 mean repairs per one-hour window (B = 996,435 ms and 332,145 ms) |
| Reference | unbudgeted hindsight oracle; with a budget, the budget-aware oracle solved within a 0.1% MIP gap (achieved gaps ≤ 0.00085; labeled `exact-milp-gap0.001`) |
| Policies | all ten; P3 uses the frozen Step 7 model |
| Runs | 620 (trace, setting, policy) jobs |

Trace checksums are in [`workloads_manifest.json`](workloads_manifest.json).
The traces were generated on both a Mac and a Linux cluster, and all 27 were
byte-identical.

Because the budgeted reference is feasible but may sit up to 0.1% above the
true optimum, budgeted cost / reference ratios may be understated by up to
0.1%.

## Files

| File | Contents |
| --- | --- |
| [`all_results.csv`](all_results.csv) | every per-seed row (stage, setting, regime, trace, policy, demand group) |
| [`summary.csv`](summary.csv) | mean and 95% t half-width across seeds |
| [`paired.csv`](paired.csv) | per-seed paired differences and ratios against P1 (and P3 vs P2, P3-Hedged vs P2 and P3), with 95% intervals and win counts |
| [`fig_cost_vs_reference.png`](fig_cost_vs_reference.png) | cost / reference per regime and budget |
| [`fig_paired_vs_p1.png`](fig_paired_vs_p1.png) | paired cost ratio against P1 |
| [`run_info.json`](run_info.json) | revision, settings, and the repair estimate used for B |

## Results: no budget (5 seeds, mean cost / oracle)

95% half-widths are at most 0.04 for every cell.

| Policy | Stable | Bursty | Shifting |
| --- | --- | --- | --- |
| Verify-Only | 2.06 | 2.54 | 3.61 |
| Eager Refresh | 3.19 | 3.94 | 1.88 |
| Repair-on-First-Access | 1.66 | **1.27** | **1.35** |
| Periodic Refresh | 3.19 | 3.93 | 1.88 |
| Oldest-First | 2.10 | 2.60 | 3.37 |
| Periodic-Refresh-Stale | 3.51 | 4.33 | 2.06 |
| P1 (threshold) | 1.58 | 1.75 | 1.68 |
| P2 (decayed popularity) | **1.46** | 1.60 | 1.40 |
| P3 (learned) | 1.82 | 1.58 | 2.51 |
| P3-Hedged | 1.58 | 1.70 | 1.67 |

Paired against P1 (total-cost ratio, seeds where the policy was cheaper):

| Contrast | Stable | Bursty | Shifting |
| --- | --- | --- | --- |
| P2 / P1 | 0.921 ± 0.003 (5/5) | 0.913 ± 0.003 (5/5) | 0.834 ± 0.003 (5/5) |
| P3 / P1 | 1.151 ± 0.012 (0/5) | 0.904 ± 0.005 (5/5) | 1.497 ± 0.004 (0/5) |
| P3-Hedged / P1 | 0.997 ± 0.000 (5/5) | 0.975 ± 0.001 (5/5) | 0.994 ± 0.001 (5/5) |
| Repair-on-First-Access / P1 | 1.050 ± 0.005 (0/5) | 0.725 ± 0.003 (5/5) | 0.804 ± 0.006 (5/5) |

**Findings.**

1. **No policy wins everywhere.**
   - P2 is best under stable demand.
   - Repair-on-First-Access is best under bursty and shifting demand. Bursts
     and shifts create many re-accesses soon after a change, so an early
     repair pays off.
   - Even the best policy pays 27–46% more than hindsight.
2. **Simple prediction helps.** P2 beats P1 on every seed in every regime,
   by 8–17%.
3. **The learned predictor is fragile.**
   - P3 beats P1 under bursty demand (10% cheaper, 5/5 seeds).
   - It loses badly under stable (+15%) and shifting (+50%) demand. Under
     shifting demand it repairs too little (9,472 repairs vs P1's 15,284) and
     verifies far more (146,875 vs 63,121): its forecasts lag behind the
     demand shift.
   - Hedging (never waiting past P1's deadline) removes the loss but leaves
     only a 0.3–2.5% gain over P1.
   - P3-Hedged is never better than P2 (6.8–19% more expensive).
4. **Eager and periodic refresh waste repairs on cold memories.** Under
   stable demand, Eager Refresh costs 20× the oracle on the cold group, while
   P1 and P2 cost 1.03× there.

Per-group results (cold/warm/hot) are in `summary.csv`. On hot memories under
shifting demand, P2 (1.22) is close to Repair-on-First-Access (1.15); P1
(1.74) is not.

## Results: with a repair budget

| Regime | Oracle, unlimited | Oracle, B = 300/h | Oracle, B = 100/h |
| --- | --- | --- | --- |
| stable | 10.6 h | 10.6 h | 13.3 h |
| bursty | 8.6 h | 8.6 h | 11.5 h |
| shifting | 18.0 h | 23.9 h | 40.2 h |

- **B = 300/h** binds for the oracle only under shifting demand. It still
  binds for every repair-heavy policy: their busiest window spends the full
  budget.
- **B = 100/h** binds everywhere.

Mean cost / budget-aware reference:

| Policy | Stable B300 | Bursty B300 | Shifting B300 | Stable B100 | Bursty B100 | Shifting B100 |
| --- | --- | --- | --- | --- | --- | --- |
| Verify-Only | 2.06 | 2.54 | 2.72 | 1.65 | 1.88 | 1.62 |
| Eager Refresh | 1.60 | 2.27 | 1.87 | 1.47 | 1.76 | 1.44 |
| Repair-on-First-Access | 1.59 | 2.14 | 1.87 | 1.46 | 1.74 | 1.43 |
| Oldest-First | 2.10 | 2.59 | 2.53 | 1.68 | 1.93 | 1.56 |
| Periodic-Refresh-Stale | 3.02 | 4.42 | 4.36 | 3.41 | 4.12 | 3.51 |
| P1 | 1.65 | 2.13 | 1.89 | 1.47 | 1.75 | 1.43 |
| P2 | 1.57 | 2.13 | 1.86 | 1.47 | 1.74 | 1.43 |
| P3 | 1.82 | 1.99 | 2.03 | 1.53 | 1.75 | 1.44 |
| P3-Hedged | 1.65 | 2.12 | 1.89 | 1.47 | 1.75 | 1.43 |

Periodic Refresh matches Eager Refresh to within 0.01 in every budgeted cell.

**Findings.**

1. **A tight budget erases the differences between policies.**
   - At B = 100/h, every policy that repairs lands within 1% of P1. The
     budget, not the policy, decides which repairs happen.
   - Verify-Only still costs 8–13% more than P1.
2. **A budget rescues eager policies.**
   - Eager Refresh goes from 3.19× the oracle (unlimited) to 1.60×
     (B = 300/h) under stable demand, against the same reference.
   - The reason is the queue: deferred repairs are drained by predicted
     savings, so repairs of cold memories wait and are never run. At the end
     of the stable B300 run, 7,698 of Eager Refresh's requests are still
     queued.
3. **Under a budget, answering stale is the worst choice.**
   Periodic-Refresh-Stale gets worse (3.0–4.4×), because fewer repairs
   leave more stale answers to pay λ.
4. **P3's bursty-demand advantage persists at B = 300/h** (0.932 ± 0.016 of
   P1, 5/5 seeds) and disappears at B = 100/h.
5. **No budget overspend.** Every run's maximum window spend stays at or
   below B. The tests enforce this, and the outputs confirm it.

## Ablations (no budget, stable, 3 seeds, cost / oracle)

| Variant | Verify-Only | Eager | Repair-on-First-Access | P1 | P2 | P3 | P3-Hedged |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 change per memory | 2.57 | 2.45 | 1.52 | 1.63 | **1.48** | 2.04 | 1.62 |
| 3 changes (main) | 2.06 | 3.19 | 1.66 | 1.58 | **1.46** | 1.82 | 1.58 |
| 6 changes per memory | 1.67 | 4.30 | 1.84 | 1.51 | **1.45** | 1.62 | 1.51 |
| 1–2 facts per summary | 2.93 | 2.63 | **1.31** | 1.85 | 1.58 | 2.41 | 1.84 |
| 5–6 facts per summary | 1.65 | 3.57 | 1.88 | 1.48 | **1.42** | 1.54 | 1.48 |

- **Correction rate.** More frequent changes make repairs expire sooner, so
  Eager Refresh worsens (2.45 → 4.30) and Verify-Only improves (2.57 → 1.67).
  P2 is best at every rate.
- **Summary complexity, i.e. measured ρ.** Repair cost grows with the number
  of source facts (ρ ≈ 1.3–2.3 for 1–2 facts, ≈ 5.3–6.4 for 5–6 facts; see
  Step 6).
  - When ρ is small, repairing on first access is nearly free and is best
    (1.31).
  - When ρ is large, it is among the worst repairing policies (1.88), and P2
    is best.
  - Policies use the pooled ρ ≈ 3.75. Giving P1/P2 a per-fact-count cost
    estimate is a natural next step and was not run.

## Nominal versus measured costs (stable, 5 seeds, c_v = 1, λ = 10)

| c_r | Verify-Only | Eager | Repair-on-First-Access | P1 | P2 | P3 | P3-Hedged |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2 | 2.89 | 2.30 | **1.20** | 1.40 | 1.34 | 1.27 | 1.40 |
| 5 | 1.67 | 3.33 | 1.73 | 1.44 | **1.34** | 1.66 | 1.44 |
| 10 | **1.25** | 4.96 | 2.58 | 1.33 | 1.49 | **1.25** | 1.33 |

- **The ranking depends on the cost ratio.** Repair-on-First-Access wins at
  2, P2 at 5, and Verify-Only and P3 at 10. Under nominal costs P2 *loses*
  to P1 at c_r = 10 (1.49 vs 1.33).
- **Measured costs (ρ ≈ 3.75) agree with the nominal c_r = 5 setting at the
  top:** P2 is best, and P1 and P3-Hedged tie for second.
- Nominal and measured results use different units and penalties. Do not
  compare their absolute values.

## Failures, negative results, and limits

- **P3 under demand shift** is the main negative result: it is 50% worse than
  P1 and up to 1.8× worse than P2. The frozen predictor was trained on the
  same generator settings, so the demand shift most likely explains the loss
  rather than a feature mismatch. This was not tested per memory.
- **P3-Hedged never meaningfully beat P2.** With no budget it costs 7–19%
  more; with a budget the two are within 0.3% of each other.
- **Every policy, including the best one, leaves 27–46% over hindsight** with
  no budget. Better reuse prediction has room to help.
- **Budget starvation:** at B = 100/h, 3,000–9,000 repair requests are still
  queued at the end of each run for most policies.
- **Forecast failures** were analyzed at the level of totals (repair and
  verify counts and the cold/warm/hot groups), not per memory.
- **A bug found during this step:** scheduled policies re-logged every queued
  deferral at every tick under a budget, which exhausted memory at 10K
  (fixed in `2a7ab5f`; costs were never affected).
- **Scope:** results are synthetic and cost replay only, with no LLM in the
  loop at 10K. Staleness detection is exact; Step 6.5 measured that only
  about 52% of stale flags matter to the question asked. Retrieval is
  keyword-exact.

## Reproduce

From the repository root, with the `learned` profile installed
(`requirements/learned.txt`):

```bash
# Local, resumable, several jobs in parallel:
PYTHONPATH=src python scripts/run_step9.py --out ../step9-artifacts --jobs 4

# Or emit one shell line per job for a Slurm array:
python scripts/run_step9.py --out $OUT --emit $CMD   # writes generate.txt and jobs.txt
# Run generate.txt first, call --emit again to record trace hashes, then run jobs.txt.

PYTHONPATH=src python scripts/summarize_step9.py --out ../step9-artifacts --dest docs/step9
```

The reported run used revision `11f1147` on the UMIACS Nexus `scavenger`
partition:

- generation: 27 one-CPU tasks;
- replay: 155 four-CPU tasks of four jobs each, on 25 nodes;
- Linux x86_64, Python 3.11.18, pinned `learned` profile;
- the longest task took 13 minutes, and the whole grid about 17 minutes;
- peak memory per task was 8.7 GB, under 2.2 GB per job.

113 results that also finished on a Mac (arm64) had identical costs.
Raw outputs are kept outside Git.
