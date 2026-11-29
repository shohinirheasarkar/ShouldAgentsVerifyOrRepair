# Step 8.5 teammate reproduction — November 29, 2026

This record answers the reproduction gate in [validation.md](validation.md#teammate-reproduction-gate).

| Field | Value |
| --- | --- |
| Teammate | Amelia |
| How it ran | On Amelia's own laptop, a different machine and environment from Arik's audit runs. |
| Date | November 29, 2026 |
| Revision | `ada8af08309c04b2d6e8fbc40be8b9e9623c2cf0` (`main`, "Merge Step 7 P3 and Step 8 artifact audit") |
| Checkout | Fresh `git clone` of `https://github.com/shohinirheasarkar/ShouldAgentsVerifyOrRepair.git`; `git status` clean; smoke manifests record `git_tracked_dirty: false` |
| Hardware / OS | Apple M2, 8 logical CPUs, macOS 15.7.3 (Darwin 24.6.0) |
| Python | CPython 3.11.18 (uv-managed), new virtual environment |
| Profiles | `requirements/build.txt` + `requirements/analysis.txt`; then `requirements/learned.txt` for the ten-policy run |
| Key packages | numpy 2.4.6, scipy 1.17.1, matplotlib 3.11.0, pytest 9.1.1, xgboost 3.2.0 (CPU); SQLite 3.53.1 |

## Commands

These follow [the Step 8 instructions](README.md) exactly, with the
environment created by `uv`. `$ENV` is the new environment; the smoke output
directories were new.

```bash
git clone https://github.com/shohinirheasarkar/ShouldAgentsVerifyOrRepair.git repo && cd repo
uv python install 3.11 && $(uv python find 3.11) -m venv $ENV
$ENV/bin/python -m pip install -r requirements/build.txt -r requirements/analysis.txt
$ENV/bin/python -m pip install --no-deps --no-build-isolation .
$ENV/bin/python -m pip check
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 $ENV/bin/python -m pytest -q
$ENV/bin/python scripts/run_artifact_smoke.py --output-dir $OUT/smoke-eight
$ENV/bin/python -m pip install -r requirements/learned.txt && $ENV/bin/python -m pip check
DYLD_LIBRARY_PATH=/opt/homebrew/opt/libomp/lib \
  $ENV/bin/python scripts/run_artifact_smoke.py --include-learned --output-dir $OUT/smoke-ten
```

OpenMP for XGBoost came from Homebrew's `libomp`, a different source from
the workaround in `requirements/README.md`.

## Results

| Check | Result |
| --- | --- |
| `pip check` (analysis and learned) | No broken requirements |
| Core suite | **998 passed, 2 deselected** (optional `semantic`/`llm` markers) in 75 s |
| Eight-policy smoke | Completed |
| Ten-policy smoke (frozen P3, hash-verified) | Completed |

Every deterministic artifact is **byte-identical** to the committed audit
outputs in [`smoke/eight/`](smoke/eight/) and [`smoke/ten/`](smoke/ten/):

| File | eight (SHA-256 prefix) | ten (SHA-256 prefix) |
| --- | --- | --- |
| `workload.json` | `ad042d365c837e81` | `ad042d365c837e81` |
| `results.csv` | `fcce72471afb9cea` | `eada876d76f21c02` |
| `summary.csv` | `38d1ed7258f7d864` | `6dd1d35b46afdb20` |
| `settings.json` | `052e71a938ec473a` | `ddc3299410eca9ca` |
| `manifest.json` | `1327c2c2eca3dbe7` | `84017aa0cd562a5a` |
| `source_identity.json` | `720903dc2686da61` | `720903dc2686da61` |
| `costs.png` | `c443100f2ec055d4` | `ceb34ceb04650112` |

Full hashes are in `reproduction-2026-11-29/{eight,ten}/SHA256SUMS`.

## Differences

Only `environment.json` differs. It records the machine, not results; both
copies are saved under [`reproduction-2026-11-29/`](reproduction-2026-11-29/).

| Field | Committed audit run | This reproduction |
| --- | --- | --- |
| `git_head` | `1a05303…` | `ada8af0…` |
| `git_tracked_dirty` | true (uncommitted Step 7/8 work) | **false** |
| Python | 3.11.14 | 3.11.18 |
| OS release / CPUs | Darwin 25.5.0, 10 | Darwin 24.6.0, 8 |
| SQLite | 3.51.0 | 3.53.1 |
| `uv` package in environment | 0.13.10 | not installed |

The committed audit outputs came from an uncommitted working tree; this run
confirms the same outputs from the committed, merged revision.

## Plot review

Reviewed [`smoke/ten/costs.png`](smoke/ten/costs.png):

- All ten policies are present, each with its VERIFY / REPAIR / stale-penalty
  split and a budget-matched reference marker.
- Every policy's total is at or above its reference marker.
- Periodic-Refresh-Stale is dominated by the λ penalty, as expected at λ = 10.
- The title and footnote state the seed (8801), the budget (B = 10/hour),
  costs 1/5, λ = 10, and "no accuracy or held-out result".

This is a wiring and reproduction check on one development trace, not a
performance result.

## Not covered

- Live LLM and semantic integrations (opt-in markers; not run).
- The GitHub-hosted CI workflow.
- The repository license decision.
- Held-out test and unseen-shift traces (not scored, by design).
