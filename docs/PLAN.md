# SettleSafe — Master Build Plan (one implementer, 52 hours, full ambition, layered)

## 0. Context

**Course.** CSE 816 final project, out of 30:
- 20: working pipeline (GitHub webhook → Jenkins → tests → Docker Hub → Kubernetes → change visible on refresh → logs in ELK/Kibana)
- 3: Vault + Ansible roles + HPA
- 2: innovation
- 5: domain (Finance)

**Team.** "goldbergs". TA is Swayam. Demo over Google Meet.

**Constraints.**
- **About 52 hours of wall-clock time remain** (≈ 30–34 working hours).
- **One implementer:** Claude in medium mode, driven by the user. Work is sequential.
- Two 8 GB Macs (thin clients) and $100 Azure credit.
- **All decisions are locked here.**

**What SettleSafe is.** A UPI-style settlement service shipped by a Jenkins pipeline with two intelligent release controls:
- **(A) Adaptive delivery (ML).**
  - A commit-risk model (ApacheJIT prior + a SettleSafe model trained on a mutation-testing corpus) puts every commit into a rollout tier.
  - A test-failure model picks which tests run within the tier's time budget.
  - Both are served by `ml-service`, retrained and promoted only if they beat the current model.
- **(B) Reconciliation-aware settlement canary.**
  - New code settles bucket 0 (10% of merchants) with payouts **held**.
  - A layered gate, run by the **trusted stable image**, checks: self-checks, an independent recompute, a **shadow diff** against stable, and a volume baseline.
  - If the money doesn't reconcile → voided and rolled back, even though Kubernetes says Completed.
  - An API canary compares the new version with stable using Elasticsearch data split by version.

**Competitive position.**
- Unique in Swayam's group.
- Class-wide "ledger must balance" teams (PayFlow, Payments Ledger, Tally) are under other TAs and use single-layer API invariants.
- Ours: silent **batch** failures, held money, a judge independent of the new code, ML inside the pipeline, and evaluation against generated faulty commits.

### How the full ambition fits in 52 hours: fallback-first layering
Each feature is built **twice in thinking, once in code**:
1. a simple **base** version that always works;
2. a **depth upgrade** that replaces it, with the base kept as the automatic fallback.

So no upgrade can break the pipeline, and running out of time only means some upgrades don't land.

The plan has:
- **CORE** (blocks B0–B6, ≈ 25 h): every rubric mark plus the innovation, secured first.
- **DEPTH** (D1–D7, ≈ 16 h): scheduled straight after, in order of value, each with a timebox.

Total ≈ 41 h against ≈ 32 h available. Expect most, not necessarily all, depth to land. **Decision checkpoints (§7) decide what to drop, based on the gate status at fixed times, not on feel.** Background compute (the mutation corpus) runs while other work continues.

| Feature | Base (CORE) | Depth upgrade (DEPTH) |
|---|---|---|
| Test selection | import-graph change-impact + safety set + tier budget | D3: test-failure ML model ranks tests (fallback: base) |
| Risk score | ApacheJIT LR script in Jenkins + guardrails | D3: two-stage model (ApacheJIT prior + project model on the mutation corpus), served by `ml-service` (fallback: script, then tier high) |
| Model lifecycle | models trained by hand and committed | D4: `settlesafe-ml` retrain → evaluate → promote-if-better; nightly full suite to find misses |
| API rollout | zero-downtime rolling update | D1: canary Deployment + ES version-split check (fallback: rolling) |
| Vault | dev mode, KV, Kubernetes auth, injector, AppRole | D5: standalone + unseal + **dynamic Postgres credentials** (fallback: dev KV) |
| Faults | skip-half, rounding-drift, timezone-slip | D6: + dup-on-retry, open-window |
| Evaluation | E1–E5 | D7: E6 test-selection on mutants, E7 gate on silent mutants |
| Training data | ApacheJIT | D2: mutation + refactor corpus (≈ 300 + 150 real commits labelled by tests and a payout oracle) |

---

## 1. Locked decisions

| Area | Decision |
|---|---|
| Hosting | One Azure VM: **Standard_D4as_v5** (4 vCPU, 16 GB, non-burstable), Ubuntu 24.04, 64 GB Standard SSD, static IP, SSH keys only. Fallback: B4ms, then two 8 GB VMs. |
| Macs | Thin clients (editor, git, Ansible, SSH tunnels, browser); Python 3.12 venv + `postgresql@16` for local tests. No Docker on the Macs. |
| Kubernetes | **k3s** native (`--disable traefik --write-kubeconfig-mode 644`), bundled metrics-server and local-path storage, NodePorts via SSH tunnel. No Argo, no ingress. |
| CI | **Jenkins native on the VM** (apt LTS, JDK 17, `-Xmx1g`), port 8080 public.<br>`settlesafe-main`: **"GitHub hook trigger for GITScm polling"**, `ci/Jenkinsfile`, deploys from `main` only, `disableConcurrentBuilds()`.<br>D4 adds `settlesafe-nightly` and `settlesafe-ml`; D2 adds `settlesafe-mutation`. |
| Images | App image `<USER>/settlesafe:<BUILD>-<SHA7>` (api, generator, settlement, recon, gate, migrate). D3 adds `<USER>/settlesafe-ml:<MODEL_VERSION>`. Docker Engine on the VM; Compose for ELK, CI Postgres, local stack. |
| Libraries | Python 3.12, FastAPI + uvicorn, Jinja2, **psycopg 3 + psycopg_pool, raw SQL**, httpx, pytest, pytest-xdist, pytest-rerunfailures, ruff. ML: scikit-learn, pandas, numpy, joblib, matplotlib (CI venv + ml image only). |
| Database | PostgreSQL 16 StatefulSet; idempotent `schema.sql` via a `db-migrate` Job. **Integer paise BIGINT only.** Pool uses `FileDsnConnection` (re-reads `/vault/secrets/db` on every new connection, `max_lifetime=1800`), built in CORE so D5 needs only config. |
| Logging | JSON lines → Filebeat DaemonSet → Logstash (Compose) → ES → Kibana; Jenkins posts events to Logstash HTTP `:8081`. Elastic **8.15.3**, single node, 1 GB heap, security off, tunnel-only (documented trade-off). |
| Secrets | **CORE:** Vault dev mode (Helm, injector on): KV v2 `secret/settlesafe/db`, `secret/settlesafe/pg-superuser`, `secret/ci/dockerhub`; Kubernetes auth; AppRole for Jenkins `withVault`; one policy per consumer; NodePort 30820. After a VM start: `--tags vault`.<br>**D5:** standalone file storage on a PVC, 1-share init (keys only on the Mac, `ansible/.secrets/vault-init.json`), `--tags unseal`; database engine → dynamic users for app pods (TTL 1h, max 24h). |
| Config mgmt | Ansible from the Mac. Roles `common, docker, k3s, jenkins, elk, vault, app_deploy`, idempotent, tagged; secrets in gitignored `ansible/secrets.yml`. |
| API rollout | `Deployment payments-api` with RollingUpdate (0 unavailable, surge 1, readiness `/health`); HPA min 2, max 6, CPU 60%. D1 adds `payments-api-canary`. |
| Settlement canary | Buckets 0–9 (5 merchants each); ConfigMap `settlement-tracks.stable_buckets` `0-9` / `1-9`; canary on bucket 0, payouts `pending`. **Judge Jobs (shadow, recon, gate) run the current stable image.** The gate reads Postgres; records also go to ES. |
| ML failure rule | Any ML error → base fallback; if the base also fails → tier **high** + full suite. Slower, never less safe. |
| Timing | `WINDOW_MINUTES=2`; stable CronJob `*/2 * * * *`; recon `* * * * *`; `PAGE_SIZE=200`; generator 20 tps (bucket 0 ≈ 240 per window); fixtures < 200 rows per scope. |
| Fee | `ceil(gross*5/1000)` per (merchant, window); `net = gross − fee`. Recon has its own implementation. |

---

## 2. Repository layout
```
settlesafe/
├── CLAUDE.md README.md Makefile pyproject.toml Dockerfile Dockerfile.ml
├── requirements.txt requirements-dev.txt requirements-ml.txt
├── app/ common/{config,db,logging,money,windows,checksum,migrate,seed}.py schema.sql
│        payments_api/{main.py,templates/dashboard.html}  txn_generator/main.py
│        settlement_job/main.py (--dry-run)  recon_job/{main,compute}.py  gate/{main,checks,baseline}.py
├── ml/ features/{change,importgraph,tests}.py
│       risk/{train,score,guardrails,explain}.py        # CORE: ApacheJIT LR; D3: two-stage
│       testsel/{train,policy}.py                        # D3
│       mutation/{operators,refactors,generate,run,oracle}.py   # D2
│       service/main.py                                  # D3 ml-service
│       registry.py                                      # D4 promote-if-better
│       models/  (CORE: risk_lr_v1.joblib + metrics.json committed; later versions baked into the ml image)
│       data/    (gitignored: ApacheJIT, mutation corpus)
├── tests/ unit/ integration/ smoke/ conftest.py (per-xdist-worker DBs)
├── ci/ Jenkinsfile Jenkinsfile.nightly Jenkinsfile.ml Jenkinsfile.mutation select_tests.py
│      scripts/{settlement_canary.sh,wait_window.py,api_canary_check.py,post_event.py,ship_junit.py,
│               risk_client.py,select_client.py,zero_downtime_check.py,fault_experiment.sh}
├── deploy/ docker-compose.yml docker-compose.ci.yml elk/docker-compose.yml
│          k8s/base/ (ns, SAs, configmap, postgres, api, svc, hpa, generator, cronjobs, filebeat, ml-service)
│          k8s/jobs/ (db-migrate, settlement-shadow, settlement-canary, recon-once, canary-gate, api-canary)
├── observability/ logstash/pipeline/settlesafe.conf elasticsearch/templates/ kibana/dashboards.ndjson
├── vault/policies/ ansible/{site.yml,inventory.ini,secrets.example.yml,roles/...}
└── docs/ PLAN.md PROGRESS.md results.md report.md demo-script.md runbook.md figures/
```

---

## 3. Contracts

### 3.1 Environment variables
| Var | Meaning |
|---|---|
| `DATABASE_URL` | `/vault/secrets/db` wins if present, re-read on every new connection |
| `GIT_SHA`, `BUILD_NUMBER`, `IMAGE_TAG` | baked into the image |
| `SERVICE_NAME` | per workload |
| `BANNER_TEXT` | constant in `payments_api/main.py` |
| generator | `RATE`=20, `CONCURRENCY`=20, `API_URL` |
| settlement | `TRACK` (stable/canary/shadow), `BUCKETS`, `PAYOUT_STATUS`, `BATCH_ID`, `SCOPE_END`, `DRY_RUN`, `RUN_ID`, `WINDOW_MINUTES`=2, `LOOKBACK_MINUTES`=60, `PAGE_SIZE`=200 |
| recon / gate | `BATCH_ID`, `SHADOW_RUN_ID`, `ALLOW_DIFF`, `CANDIDATE_SHA`, `BUILD_NUMBER` |
| CI | `ML_URL`=`http://127.0.0.1:30090`, `ES_URL`=`http://127.0.0.1:9200`, `LOGSTASH_HTTP`=`http://127.0.0.1:8081` |

### 3.2 Schema
- **`merchants`** (`merchant_id` PK, `name`, `vpa`, `bucket`). Seed `m001…m050`, `bucket=(n-1)%10`.
- **`transactions`** (`txn_id` PK, `payer_vpa`, `merchant_id`, `amount_paise BIGINT>0`, `status`, `created_at`, `settled_batch_id NULL`).
  - Indexes: `(status, settled_batch_id, created_at)` and `(settled_batch_id)`.
- **`settlement_batches`** (`batch_id` PK, `track`, `buckets INT[]`, `scope_start`, `scope_end`, `git_sha`, `image_tag`, `build_number`, `status running|finished|released|voided`, `started_at`, `finished_at`, `result JSONB`, `recon_status`).
- **`payouts`** (`payout_id`, `batch_id`, `merchant_id`, `window_start`, `window_end`, `txn_count`, `gross_paise`, `fee_paise`, `net_paise`, `status pending|released|voided`, `idempotency_key`).
  - **`UNIQUE INDEX … (idempotency_key) WHERE status <> 'voided'`**; inserts use `ON CONFLICT (idempotency_key) WHERE status <> 'voided' DO NOTHING`.
- **`shadow_payouts`** (`run_id`, `merchant_id`, `window_start`, `window_end`, `txn_count`, `gross`, `fee`, `net`). PK `(run_id, merchant_id, window_start)`.
- **`recon_results`** (`batch_id` PK, `result JSONB`, `passed`, `created_at`).
- **`gate_results`** (`id`, `batch_id`, `build_number`, `git_sha`, `checks JSONB`, `verdict pass|fail|needs_approval`, `created_at`).
- **Roles (used by D5, created in CORE):** `settlesafe_owner` owns the tables; group `settlesafe_rw` has DML grants + default privileges. In CORE the app user is simply a member of `settlesafe_rw`.
- `idempotency_key = sha256("{merchant}|{window_start iso}|{window_end iso}")`.

### 3.3 Log records (`event.dataset` → index)
| dataset | Index | Key fields |
|---|---|---|
| `app.request` | app-logs-* | `method, path, status, latency_ms, git_sha, build_number, track` |
| `app.payment` | app-logs-* | `txn_id, merchant_id, amount_paise, status` |
| `gen.summary` | app-logs-* | `sent, ok, non_2xx, conn_errors, p95_ms` |
| `settlement.result` | settlement-results-* | `run_id, batch_id, track, buckets, dry_run, git_sha, build_number, image_tag, records_expected, records_processed, records_failed, amount_expected_paise, amount_settled_paise, checksum_expected, checksum_actual, duplicate_payouts, duration_ms, exit_code` |
| `recon.result` | recon-results-* | `batch_id, expected_count, expected_gross, payout_count, payout_gross, payout_net, recomputed_net, mismatches[], passed, judge_sha` |
| `deploy.gate` | deploy-gate-* | `batch_id, build_number, candidate_sha, judge_sha, checks{name:{value,expected,pass,blocking}}, verdict` |
| `ci.build` | ci-builds-* | `build_number, git_sha, risk{score,model_tier,guardrail_tier,final_tier,reasons,model_version,fallback}, tests_selected, tests_total, budget_s, test_duration_s, selection_mode (model/heuristic/full), result, failure_class` |
| `ci.test` | ci-tests-* | `build_number, job, test_id, outcome, duration_s, selected, predicted_p_fail` |
| `ci.deploy` | deployments-* | `build_number, git_sha, tier, settlement_canary{runs,verdicts,failed_checks}, api_canary{...}, verdict, rollback_reason, commit_to_live_s` |
| `ml.predict`, `ml.train` | ml-* | `endpoint, model_version, latency_ms` / `model, version, metrics, baseline_metrics, promoted, reason` |

All records carry `@timestamp, service, level, message`.

### 3.4 Kubernetes objects
**Namespace `settlesafe`:**
- service accounts `settlesafe`, `settlesafe-migrate`, `postgres`
- `postgres` StatefulSet
- `payments-api` (+ `payments-api-canary` in D1), Service NodePort **30080**, HPA
- `txn-generator`
- CronJobs `settlement-stable`, `recon` (container `job`)
- ConfigMap `settlement-tracks`
- Jobs `db-migrate-<b>`, `settlement-shadow-<b>-<n>`, `settlement-canary-<b>-<n>`, `recon-<b>-<n>`, `canary-gate-<b>-<n>`, `resettle-<b>`

**Namespace `ml`:** `ml-service`, NodePort **30090** (D3). **Namespace `observability`:** `filebeat`. **Namespace `vault`:** `vault`, NodePort **30820**.

### 3.5 Tier policy
**Scores:** < 0.30 low · 0.30–0.70 medium · > 0.70 high (tuned so high ≤ ~25%).

**Guardrails (only raise the tier):**
- **Money path** (`app/settlement_job/`, `app/recon_job/`, `app/gate/`, `app/common/{money,windows,checksum}.py`) → at least medium.
- **`schema.sql`** → at least medium.
- **Both** → high.
- **Infra** (`deploy/k8s/`, `ansible/`, `ci/Jenkinsfile`) → at least medium.

**What each tier does:**

| | Low | Medium | High |
|---|---|---|---|
| Tests | safety + top tests within 30% of full-suite time | safety + top within 60% | full suite |
| Approval | — | — | Jenkins `input`, 15-minute timeout |
| Settlement canary (if batch code\* changed; always for high) | 1 window | 1 window | 2 consecutive windows |
| API (rolling in CORE; canary in D1) | rolling | canary, 60 s bake | canary, 180 s bake |

\* Batch code = `app/common/`, `app/settlement_job/`, `app/recon_job/`, `app/gate/`.

**Gate verdict `needs_approval`** (volume-baseline warning, or a shadow diff allowed by a `[settlement-change]` commit tag) → `input`.

### 3.6 ML-service API (D3)
- **`POST /risk`**
  - Request: `{build, features{...}, changed_files[]}`
  - Response: `{score, model_tier, guardrail_tier, final_tier, reasons[3+], model_version, fallback:false}`
- **`POST /select-tests`**
  - Request: `{tier, rows:[{test_id, features{...}, duration_s, safety}]}`
  - Response: `{ordered[], selected[], budget_s, full_suite_s, model_version}`
- **`GET /model-info`**, **`GET /health`**
- CI-side clients (`risk_client.py`, `select_client.py`) use a 10 s timeout. On failure they run the base scripts (`ml.risk.score`, `select_tests.py`) and mark `fallback:true`.

---

## 4. Components

### 4.1 payments-api [CORE]
- `POST /payments` (validate; 97% SUCCESS / 3% FAILED; insert).
- `/health`, `/version`, `/api/batches`, `/api/gates`.
- **Dashboard:**
  - banner `BANNER_TEXT · build #N · sha` (colour from the sha)
  - payments in the last 5 minutes + success %
  - last 20 payments
  - last 10 batches (track, counts, ₹ gross/net, status, recon badge)
  - last 5 gate verdicts + their failed checks
  - held money total
- Request-logging middleware (skips `/health`). One uvicorn worker per pod.

### 4.2 txn-generator [CORE]
Async httpx at `RATE`/`CONCURRENCY`; random merchant, amount 100–500000 paise, random VPA; emits `gen.summary`.

### 4.3 Settlement job [CORE]
1. Scope: `scope_end` = `SCOPE_END`, or the floor of now to the window; `scope_start = scope_end − LOOKBACK`.
2. If not dry-run, create the batch row.
3. **Expected snapshot** (separate query): count, sum and sorted ids of SUCCESS & unsettled txns in scope and buckets → sha256 checksum.
4. **Process.**
   - Keyset pages of `PAGE_SIZE` until empty.
   - Group by (merchant, window).
   - Per group, one transaction: insert the payout (`ON CONFLICT … DO NOTHING RETURNING`), then mark the txns `WHERE settled_batch_id IS NULL`.
   - `DRY_RUN=1` → write `shadow_payouts(RUN_ID)` only.
5. Actual counts, sums and checksum; `duplicate_payouts`.
6. Store the result, log, **exit 0 unless crashed.**

### 4.4 Recon job [CORE]
- Independent code (own window and fee logic; must not import `settlement_job`, `common.money` or `common.windows`).
  - **(a)** Recompute the expected set for the batch's buckets and scope.
  - **(b)** Recompute gross/fee/net per group from the txns settled by this batch.
  - **(c)** Compare with the payouts.
  - Ledger invariant: `gross = fee + net`, `net ≥ 0`.
- Upsert `recon_results`, set `recon_status`, log.

### 4.5 Gate [CORE] (stable image)
Waits up to 120 s for recon (fails closed if missing).

| Check | Rule | Effect |
|---|---|---|
| count | processed == expected | block |
| amount | settled == expected | block |
| checksum | equal | block |
| duplicates | == 0 | block |
| recon | passed | block |
| shadow diff | candidate payouts == stable dry-run per (merchant, window) | block (needs_approval if `ALLOW_DIFF`) |
| volume baseline | `records_expected` and the shadow count within median ± max(4·MAD, 20%) of the last 30 bucket-0 windows (from `transactions`); fewer than 10 windows → `skipped` | needs_approval |

**Outcomes:**
- **Pass:** release payouts; batch `released`.
- **Fail:** void the payouts and free the txns; batch `voided`.
- **needs_approval:** payouts stay pending until a resolve Job runs `--resolve approve|reject`.

Exit codes: 0 pass, 1 fail, 3 needs approval.

### 4.6 `settlement_canary.sh <TAG> <BUILD> <N>` [CORE]
1. `JUDGE_IMAGE` = current `cronjob/settlement-stable` image. None → BOOTSTRAP: skip, exit 0.
2. ConfigMap → `1-9`.
3. `wait_window.py` → next boundary + 15 s → `SCOPE_END`.
4. **Shadow** Job (judge image, `DRY_RUN=1`, `BUCKETS=0`).
5. **Canary** Job (candidate image, `BUCKETS=0`, `TRACK=canary`, `PAYOUT_STATUS=pending`, `BATCH_ID=b-<b>-<n>`); print `kubectl get job` (shows **Completed**).
6. **Recon** Job (judge image).
7. **Gate** Job (judge image); read the exit code from the pod's terminated state.
8. Always ConfigMap → `0-9`. On fail: `kubectl create job resettle-<b> --from=cronjob/settlement-stable`.
9. Print a JSON summary.

### 4.7 Faults (each passes the full suite; if a test catches it, make the fault subtler, never weaken tests)
| Branch | Bug | Why tests miss it | Caught by |
|---|---|---|---|
| `faults/skip-half` [CORE] | pagination exits after the first page | fixtures < 200 rows | count, checksum, recon, shadow |
| `faults/rounding-drift` [CORE] | per-txn float fee `round(a*0.005)`, summed | fixture amounts are multiples of 200 paise | recon net, shadow |
| `faults/timezone-slip` [CORE] | "now" from naive local time treated as UTC (VM in IST) → 0 rows processed | "now" source untested | **self-checks pass (0 = 0)**; baseline + shadow only |
| `faults/dup-on-retry` [D6] | `ON CONFLICT` removed + a retry path | retry path untested | duplicates, shadow |
| `faults/open-window` [D6] | `scope_end` ceil instead of floor in `common/windows.py` | helper tested only with explicit times | recon scope, shadow |

### 4.8 Risk model
- **CORE (base):**
  - **Data:** ApacheJIT CSV into gitignored `ml/data/` (via the README of `github.com/harsh8398/apachejit`; **check the column names first**: `buggy, author_date, la, ld, nf, nd, ns, ent, ndev, age, nuc, aexp`). Fallback if unobtainable within 1 hour: guardrail-only tiers, documented.
  - **`train.py`:**
    - `log1p` + scaler → `LogisticRegression(class_weight=balanced)` → `CalibratedClassifierCV(isotonic, cv=3)`, plus HGB for comparison.
    - Time-ordered 80/20 split.
    - Outputs `risk_lr_v1.joblib`, `metrics.json` (AUC, Brier, tier shares) and `docs/figures/risk_effort_curve.png` (bad commits caught vs commits flagged, against the random diagonal).
  - **`ml/features/change.py`:**
    - `git diff --numstat` → `la, ld, nf, nd, ns, ent`
    - `git log` → `ndev, age, nuc, aexp`
    - plus SettleSafe flags `money_path, schema_change, deps_change, infra_change, test_ratio, n_funcs_changed` (used by guardrails in CORE and as model features in D3)
  - **`score.py`:** model + guardrails + reasons (top 3 coef × z, as text). Any error → high.
- **D3 (upgrade):** two-stage model.
  - `jit_prior` = the CORE model's score.
  - Project model = calibrated LR on all features + `jit_prior` + `max_p_fail` (from the test model).
  - Labels from the mutation corpus (bad = test-failing or oracle-bad mutants, plus fault commits; good = oracle-clean refactors) and real deploy outcomes.
  - Split by held-out operators/modules.
  - HGB as comparison; the LR is deployed unless HGB is more than 0.03 AUC better.

### 4.9 Test selection
- **CORE (base):** `select_tests.py`
  - `ast` import graph → tests whose transitive imports include a changed module.
  - Ordered by last-run failures; filled up to the tier budget using durations from the last JUnit.
  - Always add `-m safety`.
  - High tier, or a change in `app/common`/`ci`/`pyproject`/`requirements` → full suite.
- **D3 (upgrade):** test-failure model.
  - **Rows per (change, test):** `import_distance` (99 if none), `direct_import`, `same_package`, `test_type`, `duration_s` (median of last 20 from `ci-tests`, else 1.0), `fail_rate_50`, `runs_since_last_fail`, `cofail_rate` (module × test history), `la`, `ld`, `nf`.
  - **Model:** `HistGradientBoostingClassifier` vs LR (deploy the higher APFD on grouped held-out modules).
  - **Policy:** safety set, then order by `p_fail / duration` up to the tier budget.
  - **Data:** the mutation corpus (failing tests per mutant) + `ci-tests` history.

### 4.10 Mutation & refactor corpus [D2]
- **`operators.py`** locates nodes with `ast` and **splices source text at exact offsets** (small, realistic diffs). Operators:
  - comparison flip
  - `+`↔`-`, `//`↔`/`
  - integer ±1
  - drop `not`
  - early `break`/`return`
  - SQL clause removal in string literals (`AND settled_batch_id IS NULL`, `ON CONFLICT … DO NOTHING`, `WHERE status <> 'voided'`)
  - float coercion in money expressions
- **`refactors.py`:** rename local, add docstring/comment, extract constant, reorder imports, add log line, add test, banner edit.
- **`run.py`** (Jenkins `settlesafe-mutation`, background on the VM, `-j 3`). For each candidate:
  1. Make a real commit on a scratch worktree.
  2. Full `pytest -n 2` with JUnit.
  3. **`oracle.py`**: template DB with 2,000 deterministic txns across 3 windows → clean `main` settlement on copy A vs the candidate's on copy B → `bad` if any payout differs or it crashes.
  - Output: `ml/data/mutation/corpus.jsonl` with `{id, kind, operator, file, change_features, failing_tests[], tests_all_pass, oracle_bad, crashed}`.
- **Target:** 300 mutants + 150 refactors (≈ 3 h of compute; run it while other work continues; cap at 200 + 100 if needed).
- **Silent mutants** (tests pass and oracle bad) = the evaluation set for the gate (E7).

### 4.11 ml-service [D3]
FastAPI, `/risk`, `/select-tests`, `/model-info`, `/health`; logs `ml.predict`. Image `settlesafe-ml:<risk-vN>-<testsel-vM>` built from `Dockerfile.ml` with the artifacts copied in. Namespace `ml`, NodePort 30090, 1 replica.

### 4.12 Lifecycle [D4]
- **`ci/Jenkinsfile.ml`** (`settlesafe-ml`; manual + after a mutation run):
  1. Data (ApacheJIT cache in `/opt/settlesafe-data`, the corpus, ES exports of `ci-tests` and `deployments`).
  2. Train both models.
  3. Evaluate.
  4. `registry.py` compares with `/model-info`: promote if held-out AUC (risk) or APFD (testsel) ≥ current + 0.01, or equal with a better Brier score.
  5. If promoted: build/push the ml image (`withVault`), `kubectl set image deploy/ml-service`, log `ml.train` (promoted or refused, with the reason).
- **`ci/Jenkinsfile.nightly`** (`settlesafe-nightly`; cron `H 1 * * *` + manual): full suite on `main` → `ci.test` → **misses** = failing tests that weren't selected for the commit that broke them.

### 4.13 API canary [D1]
Apply `payments-api-canary` (new image, 1 replica, same Service) → bake 60/180 s → `api_canary_check.py`:
- canary 5xx ≤ stable + 1 percentage point
- p95 ≤ 1.5 × stable + 50 ms
- at least 30 requests (one 60 s extension, then fail closed)

Pass → promote and delete the canary. Fail → delete the canary.

### 4.14 Tests (CORE target 100–150; ≥ 15 `safety`; xdist with per-worker DBs)
- **unit:**
  - money, windows, checksum, idempotency
  - gate checks + baseline
  - recon compute
  - change features (temporary git repo)
  - import graph
  - `select_tests`
  - guardrails / tiers
  - DSN-file connection
  - (D-items add: mutation operators, policy budget, registry rule)
- **integration:**
  - schema idempotent; seed
  - API + dashboard
  - settlement < 200 rows
  - rerun creates no duplicates
  - dry-run writes shadow only
  - pending → pass releases
  - fail voids and frees → stable re-settles once
  - recon detects tampering
  - shadow diff detects a changed net
  - baseline flags 0 expected
- **smoke (safety):** money/idempotency invariants; the gate fails when processed < expected.

---

## 5. Jenkinsfile (`ci/Jenkinsfile`)
Options: `disableConcurrentBuilds()`, `timestamps()`, `timeout(60 min)`.

1. **Checkout & metadata:** `SHA7`, `TAG`, `BASE = GIT_PREVIOUS_SUCCESSFUL_COMMIT ?: HEAD~1`, `changed.txt`, message.
2. **Change features:** `python -m ml.features.change` → `change.json` (+ test rows in D3).
3. **Test plan:** CORE `select_tests.py`; D3 `select_client.py` (fallback chain).
4. **Risk:** CORE `ml.risk.score`; D3 `risk_client.py` (fallback chain); errors → high; set the build description (score, tier, reasons, tests X/Y). If the tier is high → the test plan becomes the full suite.
5. **Lint:** `ruff`.
6. **Test:** CI Postgres compose → `pytest -n 4 $(cat tests.txt) --reruns 1 --junitxml` → `junit`, `ship_junit.py`, compose down.
7. **Build & push:** build args; `withVault` Docker Hub; `retry(2)` push. **`main` only after this.**
8. **Migrate** Job.
9. **Approve** (high): `input` within `timeout(15 min)`.
10. **Settlement canary** per §3.5: exit 3 → `input` → resolve; fail → FAILURE + reason + record → stop.
11. **API rollout:** CORE rolling; D1 canary per tier.
12. **Promote batch images:** CronJobs + generator.
13. **Record:** `ci.build`, `ci.deploy` (`commit_to_live_s`, `failure_class` test/infra/gate).

**Plugins:** `git github workflow-aggregator pipeline-stage-view pipeline-utility-steps hashicorp-vault-plugin junit configuration-as-code job-dsl credentials-binding timestamper ws-cleanup`.

**JCasC:** admin user; Vault URL + AppRole credential from `/etc/default/jenkins-vault`; job-dsl creates the jobs (`settlesafe-main` with `githubPush()`).

**Webhook:** `http://<IP>:8080/github-webhook/`.

**Fallbacks:** UI configuration if JCasC takes more than 45 minutes; Poll SCM `H/2 * * * *`.

---

## 6. Infrastructure

### 6.1 Ansible roles
| Role | Does |
|---|---|
| `common` | packages (`git make jq curl python3.12-venv gettext-base postgresql-client`), `vm.max_map_count`, 4 GB swap, timezone Asia/Kolkata, `/opt/settlesafe-data` |
| `docker` | Engine + compose; `azureuser`/`jenkins` in the docker group |
| `k3s` | install with the locked flags; wait Ready; Helm; kubeconfig |
| `elk` | `/opt/elk` compose up; templates; data views; import dashboards |
| `jenkins` | apt + JDK 17; JAVA_OPTS (no setup wizard); plugin manager; JCasC; CI venv `/opt/settlesafe-ci/venv`; kubeconfig |
| `vault` | CORE: Helm dev + injector + NodePort; KV, policies, Kubernetes auth roles, AppRole → `/etc/default/jenkins-vault`.<br>D5: standalone + init (keys to the Mac) + `unseal` tag + database engine (`vault_admin` connection, role `settlesafe-app`: `CREATE ROLE … VALID UNTIL … IN ROLE settlesafe_rw`). |
| `app_deploy` | apply base manifests; migrate; DB roles via psql; wait for rollouts; ml-service (D3) |

All tasks set `changed_when` → a re-run reports ≈ 0 changed.

### 6.2 Azure (portal, once)
1. Create the VM.
2. Network rules: inbound 22 and 8080 only.
3. Auto-shutdown 03:00 IST, **disabled on nights the mutation corpus runs**.
4. Budget alerts at $30 and $60.
5. Stop = deallocate.

**After a start:** `--tags vault` (CORE) or `--tags unseal` (D5).

### 6.3 Mac `~/.ssh/config`
```
Host ss
  HostName <IP>
  User azureuser
  LocalForward 8000 localhost:30080
  LocalForward 5601 localhost:5601
  LocalForward 8200 localhost:30820
  LocalForward 9200 localhost:9200
  ServerAliveInterval 30
```

### 6.4 Observability
- **Filebeat:** `filestream` on `/var/log/containers/*_settlesafe_*.log` and `*_ml_*.log`, `container` parser, kubernetes metadata, JSON decode → Logstash 5044.
- **Logstash:** routes by dataset.
- **Dashboards** (export to ndjson):
  1. **App activity** (by `git_sha`; generator errors; pods)
  2. **Settlement health** (expected vs processed, paise, duplicates, recon, gate table, held money)
  3. **CI & deployments** (risk per build, tiers, tests X/Y and selection mode, misses, verdicts, `commit_to_live_s`)
  4. **Models** (D3/D4: versions, promotions, prediction latency)

---

## 7. Schedule and decision checkpoints (T = hours from start; ≈ 32 working hours inside 52 wall-clock)
Block order is strict for CORE. A DEPTH item starts only after CORE Gate 4. Background compute (D2 corpus) overlaps other work.

| Block | Est. | Contents | Exit gate |
|---|---|---|---|
| **B0 Setup** | 2 h | **User:** VM, network rules, budget, repo, Docker Hub + token, brew tools, ssh config. **Claude:** scaffold, `CLAUDE.md`, `PLAN.md`, `PROGRESS.md`, Makefile, pyproject | repo pushed, `ssh ss` works |
| **B1 App core** | 5 h | common (incl. FileDsnConnection + DB roles), API + dashboard, generator, settlement (+dry-run), recon, gate (all checks), tests | `make test itest` green |
| **B2 Platform base** | 4 h | Ansible `common, docker, k3s, elk`; Dockerfile; compose files; `k8s/base` (temporary plain DB Secret) | app runs in k3s; ES up |
| **B3 Pipeline** | 4 h | Ansible `jenkins`, `app_deploy`; Jenkinsfile 1, 5–8, 11–13 (full suite); webhook; Filebeat | **Gate 1 (20 marks)**: push → … → refresh shows the new build; Kibana logs; 0 generator errors |
| **B4 Advanced** | 4 h | Vault dev (KV, Kubernetes auth, injector incl. Postgres, AppRole + `withVault`); remove temporary secrets; HPA; idempotency; dashboards 1–2 | **Gate 2 (+3)** |
| **B5 Settlement canary** | 6 h | job templates, `settlement_canary.sh`, judge logic, resettle; Jenkinsfile stage 10; 3 CORE faults; `fault_experiment.sh` | **Gate 3 (30/30)**: faults → Completed → FAIL at the expected layers → voided → bucket 0 settled once; clean → PASS |
| **B6 Adaptive base** | 3 h | ApacheJIT LR + figure; `change.py`, `score.py`, guardrails; `select_tests.py`; Jenkinsfile 2–4, 9 + tier matrix; dashboard 3 | **Gate 4**: tiers drive tests/approval/canary runs; corrupt model → still ships |
| **D1 API canary** | 1.5 h | §4.13 | medium commit shows a canary pod + check result |
| **D2 Mutation corpus** | 2.5 h build + ~3 h background | §4.10; start the run immediately, continue with D5/D6 while it runs | `corpus.jsonl` ≥ 200 rows |
| **D5 Vault depth** (while D2 runs) | 2.5 h | standalone + unseal + dynamic DB creds | live leases; pods survive a rotation |
| **D6 More faults** (while D2 runs) | 1 h | dup-on-retry, open-window | both caught |
| **D3 Models + ml-service** | 4 h | test model, two-stage risk, ml-service, clients + fallback chain, dashboard 4 | builds show `selection_mode=model`; ml-service at 0 replicas → fallback |
| **D4 Lifecycle** | 2 h | `Jenkinsfile.ml` + registry + nightly | one refused and one promoted model logged |
| **B7 Evaluate + report + record** | 5 h (**reserved, never skipped**) | E1–E5 (+ D7: E6, E7 if D2/D3 landed); report, runbook, demo script, form text; record full + per-scene clips; rehearse | **Gate 5:** 2 clean rehearsals |

### Decision checkpoints (measured against gate status, not feel)
- **CP1 at T+16:** Gate 1 green?
  - If not: all DEPTH except D1 is dropped; focus on Gates 2–4.
- **CP2 at T+30:** Gate 3 green?
  - If not: drop D5, D6, D4; the D2/D3 pair continues only if Gate 4 is green by T+34.
- **CP3 at T+40:** whatever DEPTH is unfinished is merged only if its tests pass and it falls back cleanly; otherwise left on its branch (mention it as in progress in the report).
- **FREEZE at T+46:** no new features. B7 (evaluation, report, recording) uses the last ≈ 6 hours.

**DEPTH value order** (if only part fits): D1 → D2 + D3 → D5 → D6 → D4 → D7.

**Never cut:** Gates 1–4 and B7.

---

## 8. Evaluation (`docs/results.md`)
| # | Question | Setup | Metrics | Baseline |
|---|---|---|---|---|
| E1 | Which gate layer catches which silent fault? | CORE faults × 3 runs (+ D6 faults) + 8 clean | caught per layer, false rollbacks, time to rollback | standard error/latency canary |
| E2 | Does the risk model beat chance? | ApacheJIT time split (+ D3 project held-out) | AUC LR vs HGB, Brier, effort curve | random gating diagonal |
| E3 | Does adaptive testing save time? | ≥ 10 real commits across tiers | tests run, test seconds, nightly misses (D4) | full suite |
| E4 | Does the API scale? | `RATE=400` for 5 minutes | replicas, p95, throughput | 2 fixed replicas |
| E5 | Zero downtime? | ≥ 10 deploys with the generator running | non-2xx + connection errors (target 0) | — |
| E6 [D7] | Test selection on mutants | held-out mutants | % failing caught at 10/30/60% budget; APFD | random, heuristic, run-all |
| E7 [D7] | Gate on silent mutants | silent mutants through the gate | % caught by self-checks / +recon / +shadow / +baseline | standard canary |

**Resume lines (fill in):**
- "Layered reconciliation canary caught X/Y silent settlement faults (and Z% of test-surviving mutants) that a standard canary passed, with 0 false rollbacks."
- "Risk model AUC A on 106k ApacheJIT commits drives three-tier adaptive delivery."
- "Test-failure model caught B% of failing changes using C% of test time."

---

## 9. Demo over Google Meet (about 12–15 minutes)
**Yes, this works over Meet.** Everything runs on the VM. The presenter's Mac only runs Meet, Chrome (dashboard, Jenkins, Kibana via the tunnel) and one terminal (`kubectl get pods,jobs -n settlesafe -w`).
- Share the **window**; terminal font 16+; browser zoom 125%.
- The other member keeps the tunnels open as backup presenter.
- Phone hotspot as backup internet.

**Pre-flight (30 minutes before):**
1. VM start.
2. `--tags vault` (or `unseal`).
3. Pods Running.
4. Generator running for at least 20 minutes.
5. Kibana last 30 min, auto-refresh 10 s.
6. Test Meet share.

**Scenes:**
1. **IaC:** roles + idempotent re-run.
2. **Low-risk change:** banner push → **risk low** + reasons + tests X/Y (+ selection mode) → Docker Hub → rolling → refresh shows the new banner, 0 errors.
3. **Secrets:** Jenkinsfile clean; Vault paths; injected file; (D5) live dynamic leases.
4. **Scaling:** HPA under `RATE=400`.
5. **The silent bug:** `faults/skip-half` → tier ≥ medium → tests pass → canary Job **Completed** → Kibana mismatch → gate FAIL → voided → re-settled → Jenkins red with the reason.
6. **What self-checks can't see:** `faults/timezone-slip` → 0 = 0 → baseline + shadow catch it.
7. **Recovery:** revert → PASS → released.
8. **(D3/D4) Models:** model versions, a refused promotion.
9. **Results slide.**

**Waiting moments:** use scripted talking points. **Backup:** full recording + per-scene clips; play one if a scene stalls for more than 60 s.

**Reset:** revert fault merges; ConfigMap back to `0-9`; optionally truncate + reseed.

---

## 10. Course form text (finalised in B7 to match what landed)
- **Title:** SettleSafe: Smart CI/CD That Catches Silent Payment Failures
- **Description:**
  1. A UPI-style settlement service (FastAPI, PostgreSQL, Kubernetes batch jobs). It uses integer-paise money and idempotent payouts, and is delivered by a Jenkins pipeline triggered by a GitHub webhook to Docker Hub and Kubernetes with zero-downtime updates. Ansible roles provision it, HashiCorp Vault injects secrets, HPA autoscales it, and ELK/Kibana carries the logs.
  2. ML inside the pipeline: an explainable commit-risk model (pre-trained on 100k+ ApacheJIT commits) with payment-specific guardrails sets each release's tier, which decides how many tests run, how long the canaries are, and whether a human approves. A test-failure model picks which tests to run. Both are served by an ml-service and promoted only when they beat the current model.
  3. A reconciliation-aware settlement canary: new code settles 10% of merchants with payouts held, and is auto-voided and rolled back unless an independent recompute, a shadow diff against the stable version and a volume baseline agree the money is right.
- **Uniqueness:** Standard canaries judge releases by errors and latency, so a batch job that exits successfully after settling the wrong amount looks healthy. SettleSafe holds the money, has the trusted stable version re-check the new version's work, and rolls back releases that don't reconcile, even when Kubernetes reports Completed. Its ML adapts how much each commit is tested and how carefully it ships, evaluated against hundreds of generated faulty commits.

**Drop any claim whose feature did not land.**

---

## 11. Rules for implementer sessions (copy into `CLAUDE.md`)
1. Read `docs/PLAN.md` + `docs/PROGRESS.md`. Work only on the current block; DEPTH only after Gate 4; check the §7 checkpoints by clock time.
2. Never change §1/§3. If something is impossible, use the listed fallback and log it in `PROGRESS.md`.
3. Every DEPTH item keeps its base as an automatic fallback. Never remove a working base.
4. Integer paise only; recon import rule; the judge runs the stable image.
5. No secrets in git; faults only on `faults/*`.
6. Tests for every module; `make test`/`make itest` before pushing.
7. After each task: tick `PROGRESS.md` (with time spent), commit, push. At each gate and checkpoint, record the status.

---

## 12. Verification (acceptance before recording)
1. `site.yml` twice → ≈ 0 changed; restart → `--tags vault`/`unseal` → all Running.
2. Banner push → green, low tier, `<build>-<sha>` on Docker Hub, `/version` updated, 0 generator errors.
3. Every index populated; dashboards render.
4. No real secrets in the repo; injected files present; (D5) leases + rotation OK.
5. HPA 2 → ≥ 4 → back to 2.
6. Every fault → Completed + FAIL at the expected layers; bucket 0 settled exactly once (SQL); revert → PASS.
7. Low/medium/high commits follow §3.5; corrupt model / ml-service at 0 → fallback, still ships.
8. (D4) one refused and one promoted model in `ml.train`.
9. Full pytest green locally and in Jenkins; `results.md` complete for every experiment whose feature landed.
