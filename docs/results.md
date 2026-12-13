# SettleSafe: evaluation results (PLAN §8)

Every number here comes from a script in the repo, run on the project VM. Raw data is in `docs/results/` and
`/opt/settlesafe/reports/fault_experiment.jsonl` on the VM.

## E1: Which gate layer catches which silent fault? *(running: 3 × 5 faults + 8 clean, results pending)*
Setup: `ci/scripts/fault_experiment.sh 3 skip-half rounding-drift timezone-slip dup-on-retry open-window`, then `… 8 clean`.
- Each run is a real settlement canary on bucket 0 (10% of merchants) with payouts held.
- The judge Jobs run the stable image.
- Afterwards, SQL checks for live duplicate payouts and for bucket-0 transactions left unsettled.

Each fault passes all tests and its canary Job reports **Completed** in Kubernetes, so a standard error/latency canary
would release it. Results from the first rounds (Gate 3, D6):

| Fault | Bug | Caught by (failed checks) | Batch | Bucket 0 settled once |
|---|---|---|---|---|
| skip-half | pagination stops after page 1 | count, amount, checksum, recon, shadow | voided | yes |
| rounding-drift | per-txn float fee | recon, shadow | voided | yes |
| timezone-slip | "now" read as UTC on an IST host → settles 0 of 0 | shadow, volume baseline (self-checks pass) | voided | yes |
| dup-on-retry | page-wise settle + own-batch retry under a page key | duplicates, recon, shadow | voided | yes |
| open-window | SCOPE_END taken as the window to settle *through* | shadow, volume baseline | voided | yes |
| clean | — | — (PASS) | released | yes |

## E2: Does the risk model beat chance?
Data: ApacheJIT, 106,674 commits, time-ordered 80/20 split. Features: Kamei metrics.

| Model | AUC | Brier | Buggy commits caught when flagging 20% |
|---|---|---|---|
| Calibrated LR (deployed, explainable) | **0.801** | 0.135 | **52%** |
| HistGradientBoosting | 0.812 | — | — |
| Random gating | 0.5 | — | 20% |

Figure: `docs/figures/risk_effort_curve.png`. Tier shares on the test split: low 57%, medium 37%, high 6%.

**Two-stage project model** (D3): calibrated LR on the mutation corpus with `jit_prior` as a feature, GroupKFold by file.
- 346 labelled changes: AUC **0.866**, against 0.368 for the ApacheJIT prior alone.
- The ApacheJIT prior does not transfer to one-line mutants.
- The corpus confounds diff shape with the label, so the project model is served as `max(JIT, project)`: it can only raise risk.

## E3: Does adaptive testing save time? *(pending: `collect_results` → `docs/results/e3_builds.json`)*

## E4: Does the API scale? *(pending: RATE=400 for 5 min after E1)*

## E5: Zero downtime? *(pending: `docs/results/e5_deploys.json`)*
Spot checks:
- build #20: 974 probes, 0 errors
- build #26: 2,584 / 0
- build #31: 1,043 / 0
- build #32: 119 / 0

## E6: Test selection on held-out mutants
Data:
- 439 corpus candidates (289 mutants + 150 refactors), each a real commit, full suite + payout oracle.
- 109,311 (change, test) rows.
- GroupKFold(5) by mutated file.
- 185 changes with at least one failing test.

| Ordering | APFD | Failing change caught within 10% of tests | within 30% | within 60% |
|---|---|---|---|---|
| **Test-failure model (LR, testsel_v3, deployed)** | **0.947** | **0.83** | **1.00** | 1.00 |
| Import-graph heuristic (CORE base) | 0.939 | 0.83 | 1.00 | 1.00 |
| HistGradientBoosting | 0.759 | 0.38 | 0.77 | 0.82 |
| Random order | 0.782 | 0.51 | 0.76 | 0.88 |

Model lifecycle (`settlesafe-ml`):
- testsel_v3 **promoted** (APFD 0.947 vs serving 0.924, +0.023).
- testsel_v4 (25% sample) **refused** (−0.0007, below the +0.01 bar).
- Both decisions are logged as `ml.train`.

## E7: The gate on silent mutants
Mutation corpus (D2), 289 mutants:

| Outcome | Count |
|---|---|
| Caught by tests | 188 (65%) |
| Equivalent (no observable change) | 93 |
| **Silent: all tests pass, payouts wrong (oracle)** | **8** |

All 150 behaviour-preserving refactors passed both tests and oracle (0 false alarms).

The 8 silent mutants went through the real settlement canary (`fault_experiment.sh 1 mut-…`):

| Mutant | Change | Canary Job | Gate | Result |
|---|---|---|---|---|
| mut-0011 | loop stops after its first iteration | Completed | FAIL: count, amount, checksum, recon, shadow | voided, bucket 0 settled once |
| mut-0033 | `<` → `<=` | Completed | FAIL: count, amount, checksum, recon, shadow | voided, settled once |
| mut-0047 | `1` → `0` | Completed | FAIL: count, amount, checksum, recon, shadow, baseline | voided, settled once |
| mut-0005, -0012, -0016, -0037 | float coercion / early return / sign flip | Failed (crash) | FAIL | re-settled by stable |
| mut-0085 | `return 0` → `return 1` in `main()` | Failed (exit 1, money correct) | money PASS → payouts released | **canary passed: bug found, fixed (`candidate_job_failed`)** |

**3/3** non-crashing silent mutants were caught by the money gate after Kubernetes reported success. The experiment also
found a real gap in the canary itself: it judged only the money. That gap is now closed.
