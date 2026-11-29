# Step 8 validation — November 28, 2026

## Revision and scope

The base Git commit is `1a053033b6098d0899ad956b7b695e4593099cf1` on
`step7-p3`. Step 7 was already uncommitted when this audit started. Step 8
preserved that work and adds CI, environment snapshots, audit/smoke scripts,
regressions, and documentation. No production policy, ledger, engine, prompt,
frozen model, or split was changed by Step 8. No commit or push was made.

The base commit alone is insufficient to reproduce the integrated source.
The runtime source inventory is
[`smoke/ten/source_identity.json`](smoke/ten/source_identity.json), whose
aggregate identity is
`a781a236c8abe91f7b79927d1cf91bae65e7339a186260eb195c5170f974e391`.
It includes uncommitted/untracked Python source, scripts, configs, toy data,
dependency profiles, and frozen model/split inputs using relative paths.
The smoke checks that a regular installed package matches the checkout's
source before attributing results to it. Reinstall or use `PYTHONPATH=src`
after any package edit.

## Commands and actual results

Core tests use pytest's configured checkout imports. The clean pinned
environment was built with regular `--no-deps --no-build-isolation` package
installation, pinned build/analysis/learned dependencies, and a clean
`pip check`. The host is macOS 26.5.2 arm64. CPU P3 uses XGBoost 3.2.0 and
the existing OpenMP library documented in the environment instructions.

| Check | Result |
| --- | --- |
| Starting full core suite, `.venv311/bin/python`, Python 3.11.16 | 974 passed, 2 deselected in 50.78 s |
| Final full core suite, `.venv311/bin/python -m pytest -q`, Python 3.11.16 | 997 passed, 1 skipped, 2 deselected in 54.33 s; real PNG test skipped because this old environment lacks Matplotlib |
| Final full core suite, `/private/tmp/step8-clean-py311/bin/python -m pytest -q`, Python 3.11.14, pinned analysis/learned environment | 998 passed, 2 deselected in 63.63 s; real PNG rendering passed |
| Independent focused suite in isolated clone | 24 passed across `test_artifact_smoke.py` and `test_artifact_security.py` |
| Installed CLI help and toy P2; canonical fake-client replay | Passed; canonical VERIFY/REPAIR answers and persisted-state checks passed for all four policies |
| `RUN_SEMANTIC=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -m pytest -o addopts='' -m semantic -q`, Python 3.13.3 | 1 passed, 975 deselected at the time of this check; cached weights only |
| Offline hybrid eager-refresh toy replay with `.venv/bin/python` | 5 queries, 6 repairs, 0 stale-source uses |
| Fresh pinned environment install / `pip check` | Passed |
| Linux x86_64 / Python 3.11 pinned core/analysis/learned wheel-metadata resolution | Passed; hosted Linux execution has not occurred |
| `actionlint -shellcheck= .github/workflows/tests.yml .github/workflows/live-models.yml` | Passed; actionlint 1.7.12; ShellCheck unavailable |
| Dependency advisory, source/log pattern, and license checks | See [security report](security.md); new pinned audit targets report no known PyPI advisories, with explicit CUDA-wheel coverage limits |
| Final whitespace checks | `git diff --check` and explicit checks of new text files passed |

The live four-bit LLM test was not run: this host has no supported CUDA GPU.
The newly resolved model environment profiles were not freshly installed or
live-tested. The cached semantic integration used the existing Python 3.13
environment, whose advisory findings remain reported; functional success
does not remove those findings. Core tests need no network or model weights.
No generative LLM call was added to deterministic maintenance. The retained
regressions cover ledger immutability, provenance, replay determinism,
rollback, shared input/cost draws, and future-demand isolation.

## Complete smoke evidence

The fixed smoke is development seed 8801, 12 memories over two hours,
1–4 facts per summary, repeated mixed source changes and bounded fan-out.
It contains 69 queries and 23 source-change events. Costs are nominal:
`c_v=1`, `c_r=5`, `λ=10`, `B=10` per 3,600-second window; queue order is
`predicted-savings`, exact budget reference, tick interval 10 events, and
one Oldest-First slot. Latency measurement is off. The learned extension
loads the unchanged frozen Step 7 model and trust settings.

| Policy | VERIFY | REPAIR | Stale uses | Total nominal cost | Budget-matched reference |
| --- | ---: | ---: | ---: | ---: | ---: |
| verify-only | 41 | 0 | 0 | 41 | 36 |
| eager-refresh | 25 | 4 | 0 | 45 | 36 |
| repair-on-first-access | 23 | 4 | 0 | 43 | 36 |
| periodic-refresh | 27 | 4 | 0 | 47 | 36 |
| oldest-first | 30 | 4 | 0 | 50 | 36 |
| p1 | 33 | 3 | 0 | 48 | 36 |
| p2 | 24 | 4 | 0 | 44 | 36 |
| periodic-refresh-stale | 0 | 4 | 25 | 270 | 25 |
| p3 | 41 | 0 | 0 | 41 | 36 |
| p3-hedged | 33 | 3 | 0 | 48 | 36 |

All maximum per-window repair spends are at most 10. The stale-use reference
has different action semantics and relaxes expiry episodes, as documented
in Step 2. Its 25 is not directly interchangeable with the verify/repair
reference's 36. This single-seed wiring check is not a held-out comparison
or an estimate of statistical uncertainty.

![All ten policies on the development smoke](smoke/ten/costs.png)

Saved evidence is under [`smoke/eight/`](smoke/eight/) (32 result rows) and
[`smoke/ten/`](smoke/ten/) (40 rows): results, summaries, settings, source
identity, environment metadata, manifests, and plots. The generated workload
stays outside Git; regenerate it with the fixed script settings. A manifest's
`workload.json` hash describes that external/regenerable file, not a missing
committed input. Exact fingerprints:

- Workload: `ad042d365c837e81deb807dba8190378aa79f3607f1bd1c7d42a9659daf659c9`.
- Trace: `35305f4d40885c9c4b8b9b84367ba76f21b3f6fee4357fce6725d21215c13f48`.
- Eight-policy result CSV: `fcce72471afb9cea09b5ad2881dcdf1dcc8d11782a28d62d3f3ec77b6715a9a0`.
- Ten-policy result CSV: `eada876d76f21c02ef63e51756d78c946f5d9d33fefe24d02b8dd090daaaa504`.

## Independent reproduction and reviews

An independent agent used a local clone of the base commit in
`/private/tmp/step8-integrated-checkout-20261128`, overlaid the integrated
working-tree files, and verified all 246 files against
[`source-snapshot-inventory.json`](source-snapshot-inventory.json). That
inventory identifies the snapshot before final audit evidence/docs were
added. The runtime source identity remained unchanged. The clone has no
original checkout environment/cache directories. After a regular package
install into the clean pinned Python 3.11 environment, both the eight-policy
and frozen ten-policy commands passed without `PYTHONPATH`.

For each run, all seven deterministic files matched both independent and
primary-checkout replays byte-for-byte: workload, results, summary, settings,
source identity, manifest, and PNG. `environment.json` was excluded because
Git/runtime observations differ. Exact PNG matching was observed on the same
pinned plotting runtime and platform; cross-platform reproducibility should
compare deterministic data and settings, with visual review of the plot.
[`reproduction.json`](reproduction.json) records commands, locations, and
comparisons. The large/generated workload outputs remain external.

Separate agents reviewed the smoke code/tests, scanner/security boundaries,
and workflow/environment setup. Required findings were fixed before final
checks: stale regular installs could misidentify runtime source; the scanner
could follow a symlinked parent directory or overwrite an output; and a
job-level workflow environment used a disallowed `runner` context. Added
regressions cover the source/scanner fixes, and actual actionlint checked
the workflows after the context fix. Action release commits were verified
against upstream releases. Agent review is not human teammate sign-off.

## Teammate reproduction gate

A teammate must reproduce from a clean committed checkout using
[the instructions](README.md), then record name/date, revision, OS/Python,
environment profile, commands, the workload/result hashes above, plot review,
and differences. The owner chose repository delivery at
[`docs/artifact-audit.md`](../artifact-audit.md); that package is stored here.
Teammate reproduction is complete: see
[teammate-reproduction.md](teammate-reproduction.md) (November 29, 2026,
clean clone at `ada8af0`, all deterministic artifacts byte-identical). An
owner decision on repository licensing remains open. No test/unseen-shift trace was scored, no predictor was fitted, and
Step 9 was not started.
