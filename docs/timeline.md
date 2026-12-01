# Timeline

Progress against Table I (Project Timeline and Deliverables) of the
[research proposal](../CMSC848N_Research_Proposal%20(1).pdf) and the updated
schedule in the midterm report (Table 2), as of **November 29, 2026**
(Week 13). The final paper and presentation are due in Week 15
(about December 7–11).

The step-by-step handoff plan to the final submission is in
[docs/final-plan/README.md](final-plan/README.md).

Status key: **Done** · **Partial** · **Not started**

## Summary

| Weeks | Milestone | Status |
| --- | --- | --- |
| 1–2 | Group formation and project selection | Done |
| 3–5 | Proposal, repository, ledger, summary store, hybrid search, Eager Refresh and Verify-Only | Done |
| 6–7 | Correction stream, staleness marking, remaining baselines | Done |
| 8–9 | 10K generator, P1, P2, oracle and regret, midterm report | Done |
| 10 | Repair budget, budget-aware oracle, evolving workloads, stale-use Periodic Refresh | Done (post-midterm Steps 1–4) |
| 11 | LLM VERIFY/REPAIR, measured costs, cost replay, semantic dirty-bit check | Done with v6 pilot (job 24312071); independent teammate review signed by Arik |
| 12 | P3 on held-out and shifted traces; artifact audit | Done: P3 development (Step 7), artifact audit (Step 8), held-out evaluation (Step 9) |
| 13–14 | LongMemEval subset, 100K cost replay, multi-seed evaluation, paper draft | Not started |
| 15 | Final paper and presentation | Not started |

## Completed work

### Weeks 1–7: Substrate and baselines — Done

- Append-only fact ledger (corrections, updates, retraction tombstones,
  expiring temporary exceptions) with current and historical lookups.
- Summaries with exact fact-version provenance, a reverse index, and transitive
  staleness through a dependency DAG; stale episodes with counters.
- FTS5 keyword retrieval, reciprocal rank fusion, optional BGE-M3 + FAISS.
- Deterministic VERIFY and REPAIR; replayable simulator with stable logs.
- Baselines: Verify-Only, Eager Refresh, Repair-on-First-Access, Periodic
  Refresh, Oldest-First.

Evidence: [IMPLEMENTATION_PLAN_PRE_LLM.md](../IMPLEMENTATION_PLAN_PRE_LLM.md)
milestones 0–10; commits `183f783`, `e779771`, `97c3851`, `b2c24ac`.

### Weeks 8–9: Midterm round — Done

- `synthetic-v1` workloads: one correction per memory, cold/warm/hot demand.
- P1 accumulated threshold and P2 predicted threshold.
- Hindsight oracle, regret, opt-in latency, `run-experiment` /
  `summarize-experiment`.
- 10K experiments (7 policies, ρ ∈ {2, 5, 10}, 5 seeds, balanced and
  cold-heavy mixes) and the midterm report: [docs/midterm/](midterm/).

### Week 10: Post-midterm Steps 1–4 — Done

| Step | What | Docs |
| --- | --- | --- |
| 1 | `synthetic-v2` evolving workloads: repeated changes of all four types, 1–6 facts per summary, stable/bursty/shifting demand, fan-out | [data/synthetic_v2/](../data/synthetic_v2/README.md) |
| 2 | Multi-episode scoring, stale-use penalty λ, `periodic-refresh-stale` | [docs/step2/](step2/README.md) |
| 3 | Shared repair budget per window with a savings-ordered deferred queue | [docs/step3/](step3/README.md) |
| 4 | Budget-aware hindsight oracle (exact integer program) and budget sweep | [docs/step4/](step4/README.md) |

Development results (1 seed, 100 memories): P1 stays within 1.31–1.58× of
the oracle on every trace; P2 beats P1 at c_r ∈ {2, 5} but is worse at
c_r = 10 on three of four traces; ordering deferred repairs by predicted
savings lowers cost by up to 21%.

### Week 11: Post-midterm Steps 5–6 — Done, independent review signed

- **Step 5.** Opt-in local LLM mode (`--mode llm`, Qwen 2.5 7B Instruct,
  4-bit NF4) for VERIFY, REPAIR, and a fixed answer reader shared by all
  policies; validators for citations and provenance; event-time answer
  scoring. Live Zaratan H100 run (job 24252063): live test and canonical
  Maryland → Boston check passed. See [docs/step5/](step5/README.md).
- **Step 6.** Component timing; 1K GPU pilots (historical v4 job 24252220,
  corrected v6 job 24312071); `cost-profile-v1`
  files; measured-cost replay (`--cost-profile`) with a knapsack budget
  oracle; semantic-index profile; evaluator-only dirty-bit check. See
  [docs/step6/](step6/README.md).
- Historical v4 pilot numbers (seed 2001, development only): REPAIR p50
  3.6 s, VERIFY p50 2.5 s; wall-time repair/verify ratio 1.9. Corrected v6
  pooled means are 3,321 ms/REPAIR and 886 ms/VERIFY, ratio 3.75.
- About half of stale flags are false alarms: structural precision 0.52
  (8,734 accesses); semantic precision 0.55 (300 sampled).
- **November 27 follow-up:**
  - In the v4 pilot, 51% of LLM VERIFY calls fail validation and fall back (the v4 prompt asks
    for query-scoped evidence; the validator requires every changed slot),
    which inflates the measured VERIFY cost. Query-scoped validation is now
    implemented with offline regressions; the v6 cost-run fallback rate is
    11/883 (1.25%) and pooled wall-time means are 886 ms/VERIFY and
    3,321 ms/REPAIR.
  - The prompt-only `reader-v5` change failed live stale answering (job
    24299576). Reader-v6 restores the successful v4 prompt and adds a
    deterministic source-identity support check. The focused live check was
    reported as passed and the v6 pilot completed (job 24312071). The
    transferred manifest reports exact match 0.972/0.969 for Verify-Only and
    Repair-on-First-Access (1,000 queries each), zero outdated-fact errors,
    and the same 14 dirty-bit review cases.

## Differences from the proposal

| Area | Proposal | Current implementation |
| --- | --- | --- |
| Periodic Refresh | Answers from stale summaries between refreshes | Both versions exist: `periodic-refresh` verifies; `periodic-refresh-stale` answers stale and is charged λ |
| Oldest-First | Spends the repair budget B | Uses its own repair slots per tick; works under `--budget` like every policy |
| P1 | Also a randomized version (about 1.58× competitive) | Deterministic version only |
| P2 | Repairs immediately if k̂·cv > cr, otherwise verifies | Hedged: uses the forecast only when confident, otherwise P1 |
| Synthetic generator | d = 1–20 facts per summary; GPT-4o-mini text | d = 1–6 in the saved and evaluation traces (generator default 3); template text (no hosted API) |
| Synthetic retrieval | Hybrid BGE-M3 search | Keyword search with unique entity names (isolates the policy) |
| LLM in the loop | At 10K | Opt-in, toy and small scale; larger runs will replay measured costs |
| Testing | pytest on every commit via GitHub Actions | Python 3.11 core/smoke workflows added; hosted execution awaits push; cached live models are manual opt-in |

## Next steps

### Week 13 (now)

- [x] **Step 5 Zaratan run:** live LLM outputs in `docs/step5/`.
- [x] **Step 6: measured costs:** cost profiles, replay, dirty bits
      (`docs/step6/`); independent review signed by Arik.
- [x] **Implement the LLM VERIFY fix** (query-scoped validator) and the
      reader source-identity support check (November 27).
- [x] **Rerun live validation and the 1K pilot** with `llm-prompts-v6`;
      cost profiles, manifest, job log, and dirty-bit sample are archived in
      `docs/step6/zaratan_24312071/`.
- [x] **Review v6 quality and REPAIR details** in the saved manifest and
      confirm the 14 dirty-bit case identities against the review table.
- [x] **Independent teammate review:** Arik Gershman reviewed the Step 5/6
      changes and saved v6 evidence, confirmed all 14 dirty-bit cases, and
      signed the event-time audit for job 24312071 on November 28.

### Week 14

- [x] **Step 7: P3 and hedged P3.** CPU XGBoost trained on separate seeds,
      causal feature/label export, P1 fallback/trust gates, fixed splits,
      development ablations, and frozen settings are in
      [docs/step7/](step7/README.md). Repeated studies matched on non-timing
      outputs; 974 core tests passed. P3's development budget failure and
      P2's lower costs are retained. Test/unseen-shift traces remain unscored
      for final-plan Step 9; no carry-over fix or held-out win is established.
- [x] Semantic dirty-bit check (flag precision) at toy/1K scale; signed Step 6 v6 review above.
- [x] **Step 8 artifact audit:** CI, pinned environments, replay/plot smoke,
      vulnerability/secret/license checks, and repository audit package are in
      [docs/step8/](step8/README.md). Teammate reproduction done November 29
      (Amelia; clean clone at `ada8af0`, all deterministic outputs
      byte-identical; [record](step8/teammate-reproduction.md)). The owner
      license decision remains open.
- [x] **Step 9: final 10K held-out experiments** (December 1): all ten
      policies, seeds 9101–9105, stable/bursty/shifting, unlimited and
      300/100 repairs-per-hour budgets, measured costs, paired 95% CIs,
      nominal-cost and correction/complexity ablations
      ([docs/step9/](step9/README.md)). P2 beats P1 on every seed with no
      budget; Repair-on-First-Access is best under bursty/shifting demand; P3
      loses under shift and hedging only recovers P1; tight budgets erase the
      differences between policies.
- [ ] **Step 10: LongMemEval subset.** The subset and scope are done
      ([step-10.md](step10/step-10.md)); the GPU run was not done, by team
      decision (k = 1, so no reuse economics).
- [ ] **Step 11: 100K measured-cost replay.** Not run, by team decision;
      the script is ready.
- [ ] **Step 12: paper draft.** Not planned (team decision, December 1).

### Week 15

- [ ] **Step 13:** final paper and presentation slides, final release
      package, submissions (target December 11;
      [final-report.md](final-report.md), [final-presentation.md](final-presentation.md)).

## Deliverable tiers

| Tier | Deliverable | Status |
| --- | --- | --- |
| 1 (Week 9) | Memory system with hybrid search and tests | Done |
| 1 | Synthetic generator with control over change types and query frequency | Done (synthetic-v2) |
| 1 | P1 and P2 versus baselines at 10K, with cost and p95 latency | Done (midterm) |
| 2 (Week 15) | All baselines and the hindsight oracle with regret | Done |
| 2 | Semantic dirty-bit check | Done at toy/1K scale; v6 evidence and signed review in Step 6 |
| 2 | P3 with input analysis | Done: Step 7 development and Step 9 held-out evaluation |
| 2 | Repair-budget experiments; stable vs. shifting workloads at 10K | Done (Step 9) |
| 2 | LongMemEval and RealTime QA answer quality | LongMemEval subset scoped, not run (k = 1); RealTime QA moved to stretch |
| 2 | 100K scaling; reproducible repository and final paper | Reproducibility package done and teammate-reproduced (Step 8); 100K (Step 11) and final paper not planned |
| 3 (stretch) | 1M cost-replay, hedged P3 under adversarial shift, public trace release | Not started |
