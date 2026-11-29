# Artifact audit — integrated verify/repair implementation

Prepared November 28, 2026 for final-plan Step 8. The implementation and
validation evidence are in [docs/step8/](step8/README.md). At the owner's
request, this repository package is the audit delivery location. Teammate
reproduction is recorded in [step8/teammate-reproduction.md](step8/teammate-reproduction.md). No commit, push, held-out
evaluation, or external course-platform submission is implied.

## Research question and contribution

Can a memory-maintenance policy decide when to verify current evidence or
persistently repair a stale summary under limited repair resources and
uncertain future reuse? VERIFY changes the evidence for the current answer;
REPAIR changes the stored derived memory and exact provenance. The source
fact ledger remains immutable and authoritative.

The artifact isolates that decision using replayable temporal workloads,
ten policies, a shared repair budget and deferred queue, evaluator-only
references, and optional local LLM operations with one fixed answer reader.
It makes no novelty claim against an external benchmark in this audit. The
[proposal](proposal.md), [related-work notes](related-works.md), and
[final report checklist](final-report.md) track the broader research argument.

## Experimental rigor and technical correctness

Every policy replays the same saved input. Future demand and source-change
episode metadata are evaluator-only. P1/P2 see fixed cost estimates; P3's
features precede the current observation. The frozen Step 7 model was fitted
and tuned on separate training/development seeds; its test and unseen-shift
traces remain unscored. This audit's small smoke uses a separate development
seed and nominal costs. Its table and plot verify the integrated pipeline;
they do not establish policy superiority, answer quality, or GPU latency.

The suite covers immutable fact history, historical resolution, exact
provenance, transitive staleness, non-mutating VERIFY, persistent/atomic
REPAIR, rollback/index recovery, deterministic replay, budget accounting,
exact oracles against exhaustive small cases, and causal feature/split
isolation. Fake-client prompt-injection checks exercise application
boundaries, rather than proving that a real model resists every attack.

Development failures and limitations remain visible in
[Step 7](step7/README.md): fully trusting P3 loses to P1 under the tight
measured budget, and P2 is cheaper than the learned variants on those seeds.
The hedge has no general competitive guarantee. The LLM validators enforce
structural/value/citation contracts, not a complete semantic proof of prose.
Measured-cost replay is distinct from an LLM-in-the-loop experiment.

## Reproduction and review package

| Evidence | Location |
| --- | --- |
| Exact installation and end-to-end reproduction commands | [Step 8 instructions](step8/README.md) |
| Pinned environment profiles and supported platforms | [requirements](../requirements/README.md) |
| Python 3.11 CI and explicitly dispatched live integrations | [workflow](../.github/workflows/tests.yml) |
| Small workload → replay → CSV → plot runner | [smoke script](../scripts/run_artifact_smoke.py) |
| Code revision, source hashes, actual checks and independent review | [validation](step8/validation.md) |
| Vulnerability, secret/log, license and malicious-evidence checks | [security report](step8/security.md) |
| Frozen predictor and disjoint split provenance | [Step 7 handoff](step7/README.md) |
| Historical measured model/runtime evidence | [corrected v6 pilot](step6/zaratan_24312071/pilot_manifest.json) |
| Smoke tables and figures | [validation table](step8/validation.md#complete-smoke-evidence), [eight-policy CSV](step8/smoke/eight/results.csv), [ten-policy CSV](step8/smoke/ten/results.csv), [plot](step8/smoke/ten/costs.png) |

## Rubric coverage

| Criterion | Weight | Audit evidence / remaining research work |
| --- | ---: | --- |
| Research question and contribution | 20 | Question and artifact behavior above; final novelty argument remains part of the final report |
| Experimental rigor | 35 | Shared traces, budget-matched references, disjoint frozen splits, and development ablations; primary held-out evaluation remains Step 9 |
| Technical correctness and analysis | 25 | Offline invariants, exhaustive-reference checks, repeated integrated validation, independent agent review, and recorded failures/limits |
| Reproducibility and reporting | 20 | Pinned profiles, complete smoke command, source/model identities, tables/figure and review evidence; human reproduction and final paper remain open |

## Remaining human handoff

- [x] Teammate reproduction (November 29, 2026): Amelia reproduced both
  smoke studies from a clean clone of `main` at `ada8af0` on a separate Mac;
  998 tests passed and every deterministic artifact matched byte for byte.
  Record: [step8/teammate-reproduction.md](step8/teammate-reproduction.md).
- [ ] Owners select a repository license and resolve any release conditions
  documented in the license review.
- [ ] Record the final integrated commit after owner review. The current base
  commit alone does not contain the uncommitted Step 7/8 work; source hashes
  identify what was actually tested.
- [x] Store the audit and linked evidence in the repository, as requested by
  the owner. Delivery entry point: `docs/artifact-audit.md`; evidence:
  `docs/step8/`. This records repository delivery, not an external receipt.

Step 9's held-out study, external benchmark evaluation, 100K scaling, and
the final paper/presentation remain separate handoffs.
