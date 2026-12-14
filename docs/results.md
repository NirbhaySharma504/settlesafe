# SettleSafe: evaluation results (PLAN §8)

Every number here comes from a script in the repo, run on the project VM. Raw data is in `docs/results/`.

## E1: Which gate layer catches which silent fault?
Setup: `ci/scripts/fault_experiment.sh 3 skip-half rounding-drift timezone-slip dup-on-retry open-window` (TAG e1f),
then `… 8 clean` (TAG e1c), run 2026-12-14 02:10–03:00 IST.
- Each run is a real settlement canary on bucket 0 (10% of merchants) with payouts held.
- The judge Jobs run the stable image.
- Afterwards, SQL checks for live duplicate payouts and for bucket-0 transactions left unsettled.
- Raw rows: `docs/results/fault_experiment.jsonl` (all 38 canary runs, a copy of the VM's
  `reports/fault_experiment.jsonl`). Rows before 20:40Z are trial runs and the E7 mutants.
- This table: `docs/results/e1_faults.json`, the 23 runs from 20:40Z (`collect_results --since 2026-12-13T20:40:00Z`).

Every fault passes the full test suite, and in **all 15 fault runs Kubernetes reported the canary Job `Complete`**.
A standard error/latency canary would have released every one.

| Fault (3 runs each) | Bug | Gate layers that failed (runs) | Verdict | Batch | Duplicates left | Bucket-0 txns left | Run time (mean) |
|---|---|---|---|---|---|---|---|
| skip-half | pagination stops after page 1 | count, amount, checksum, recon, shadow (3/3) | 3/3 FAIL | voided | 0 | 0 | 113 s |
| rounding-drift | per-txn float fee | recon, shadow (3/3); volume baseline (1/3) | 3/3 FAIL | voided | 0 | 0 | 97 s |
| timezone-slip | "now" read as UTC on an IST host → settles 0 of 0 | **shadow, volume baseline only (3/3); self-checks pass** | 3/3 FAIL | voided | 0 | 0 | 95 s |
| dup-on-retry | page-wise settle + own-batch retry under a page key | duplicates, recon, shadow (3/3) | 3/3 FAIL | voided | 0 | 0 | 102 s |
| open-window | SCOPE_END taken as a window to settle through | **shadow (3/3); volume baseline (1/3); self-checks and recon pass** | 3/3 FAIL | voided | 0 | 0 | 197 s* |
| **clean** (8 runs) | — | none | **8/8 PASS** | released | 0 | 0 | 101 s |

\* open-window waits for one extra window boundary.

**Result: 15/15 faulty releases stopped, 0/8 false rollbacks; bucket 0 was settled exactly once in all 23 runs.**

Detection per layer, across the 15 fault runs:

| Layer | Fault runs it caught |
|---|---|
| Self-checks (count / amount / checksum / duplicates) | 6/15 (skip-half, dup-on-retry) |
| Independent recompute (recon) | 9/15 |
| Shadow diff against the stable image | **15/15** |
| Volume baseline (needs a human, never blocks on its own) | 5/15 |

The two scope faults (timezone-slip, open-window) are self-consistent: the candidate settles a wrong set correctly. Only
the layers judged by the stable image (the shadow diff and the baseline) see them. That is the case for running the
judges on the stable image.

## E2: Does the risk model beat chance?
Data: ApacheJIT, 106,674 commits, time-ordered 80/20 split. Features: Kamei metrics.

| Model | AUC | Brier | Buggy commits caught when flagging 20% |
|---|---|---|---|
| Calibrated LR (deployed, explainable) | **0.801** | 0.135 | **52%** |
| HistGradientBoosting | 0.812 | 0.136 | 53% |
| Random gating | 0.5 | — | 20% |

Figure: `docs/figures/risk_effort_curve.png`. Tier shares on the test split: low 57%, medium 37%, high 6%.

**Two-stage project model** (D3): calibrated LR on the mutation corpus with `jit_prior` as a feature, GroupKFold by file.
- 346 labelled changes: AUC **0.866**, against 0.368 for the ApacheJIT prior alone.
- The ApacheJIT prior does not transfer to one-line mutants.
- The corpus confounds diff shape with the label, so the project model is served as `max(JIT, project)`: it can only raise risk.

## E3: Does adaptive testing save time?
Source: `docs/results/e3_builds.json`, 32 `ci.build` events (`settlesafe-main` #2–#34).

| Plan | Builds | Tests run / total (mean) | Notes |
|---|---|---|---|
| Full suite (high tier, or shared code changed: `app/common`, `ci/`, requirements) | 24 | 100% | #2–#9 ran before the risk stage existed. 7 failed: tests (#15, #16), API canary (#26, #28, #30), approval not given (#18), pipeline script error (#10) |
| Import-graph heuristic (base) | 6 | 80% (range 25–97%) | #23 ran 58/231 tests |
| Test-failure model (ml-service) | 2 | 85% (212/249) | #32, #33 low tier |

Findings:
- Most builds took the full suite because tonight's commits mostly touched shared code (`ci/`, `app/common`). The
  policy forces the full suite there, by design.
- The suite is small (about 30 s of test time), so the absolute saving per build is seconds. The value is the policy
  shape: risk decides the budget, and the safety tests always run.
- The nightly full run (`settlesafe-nightly` #1) found **0 misses**: no failing test was ever skipped by a plan.
- Offline, the model's ranking reaches the first failing test far earlier than random (E6).

## E4: Does the API scale?
Setup: `ci/scripts/hpa_experiment.sh`, a load Job at RATE=400 with CONCURRENCY=150 and a new connection per request,
on top of the normal 20 tps. It ran 2026-12-14 03:01–03:15 IST, in two phases:
1. the HPA pinned at max 2 replicas (the baseline) for 3 min;
2. the HPA restored (2–6 replicas, CPU target 60%) for 5 min.

The replica count was sampled every 15 s. Raw data: `docs/results/e4/`.

| | Fixed 2 replicas | HPA 2 → 6 |
|---|---|---|
| Replicas | 2 | **6** (desired 6 at the first sample, all 6 Ready within 31 s); back to 2 within ~1 min of the load ending |
| API CPU (% of request) | 220–339% (saturated) | ~90–120% |
| Throughput achieved | 256 req/s | 272 req/s (+6%) |
| p95 latency (median of the 10 s windows; even count → upper middle value) | 793 ms | **657 ms (−17%)** |
| p95 worst 10 s window | 1,560 ms | 1,347 ms |
| Requests / errors (non-2xx + connection) | 46,177 / **0** | 81,670 / **0** |

Findings:
- The HPA works as configured. It scaled out to the maximum under load and back in afterwards, and every one of the
  127,847 requests succeeded, including those served while pods were being added and removed.
- The gain is modest, and neither phase reached the target 400 req/s. Everything runs on one 4-vCPU node that the API
  shares with Postgres, Elasticsearch, Jenkins and the load generator itself (the generator is limited to 1.5 CPU). Once
  the node is saturated, extra pods can only share the same CPU.
- On a multi-node cluster, throughput should grow with the replica count. That is listed under future work.
- The HPA phase began while CPU was still high from the baseline phase, so its scale-up time is measured from a hot
  start.

## E5: Zero downtime?
Source: `docs/results/e5_deploys.json`. The prober polls `/version` through the Service during every rollout.

| Deploys with probes | Probes | Errors (non-2xx + connection) |
|---|---|---|
| 26 | 12,699 | **0** |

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

Source: `docs/results/e6_testsel_v3_metrics.json` (the serving model's metrics, from ml-service `/model-info`).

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
