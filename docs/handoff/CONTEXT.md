# SettleSafe: full handoff context (base for HANDOFF-50/80/95)

This file lets any AI or engineer continue SettleSafe at the depth of the session that built it. Read it, then
`CLAUDE.md`, `docs/PROGRESS.md` (live status, gates, deviations) and `docs/PLAN.md` (locked design; §1 and §3 must
never change). **Never put secrets in git.** All values below are locations, not secrets.

## 1. What this is
- Course: CSE 816 (Software Production Engineering) final project.
  - Team "goldbergs": Nirbhay Sharma (user) and Aaryan Antala. TA: Swayam. Demo over Google Meet.
  - Marks out of 30: working pipeline 20, Vault + Ansible + HPA 3, innovation 2, domain (finance) 5.
- Product: a UPI-style settlement service shipped by a Jenkins pipeline with two release controls:
  - **(A) Adaptive delivery:** commit-risk model + guardrails → tier low/medium/high → how many tests run, approval, canaries.
  - **(B) Reconciliation-aware settlement canary:**
    - New code settles bucket 0 (10% of merchants) with payouts held.
    - The *stable* image judges it with self-checks, an independent recon, a shadow diff and a volume baseline.
    - Bad money → payouts voided, bucket 0 re-settled by the stable image, release stopped, even when Kubernetes says Completed.
- Repo: `git@github.com:NirbhaySharma504/settlesafe.git`, branch `main`.
  - Fault branches `faults/*`, never merged into main except in the demo flow.

## 2. Working conventions (user's rules)
- Commit **and push** after every task, without asking; keep moving through blocks all night.
  - Commit messages must have **no `Co-Authored-By` and no Claude attribution**.
  - Before each commit: `git diff --cached | grep -iE "password|token|secret"`.
- Order: CORE B0–B7 strict; DEPTH D1–D7 only after Gate 4 (green). **B7 (evaluation, report, recording) is never skipped.**
- Fallback-first: every DEPTH upgrade keeps its base as automatic fallback. Any ML failure → base; base fails → tier high + full suite.
- Money: integer paise only; fee = `ceil(gross*5/1000)` per (merchant, 2-min window).
  - `app/recon_job` must not import `app.settlement_job`, `app.common.money` or `app.common.windows`.
- Fixtures: < 200 rows per scope, amounts multiples of 200 paise (the faults depend on it). Never weaken a test to hide a fault.
- Usage handoffs: from 01:05 IST 2026-12-14, at 50/80/95% of the 5-hour plan limit write `docs/handoff/HANDOFF-50|80|95.md`.
  - Each is a full copy of this file updated to that moment. Commit and push it.

## 3. Infrastructure and access (secrets live only on the user's Mac or in Vault)
- **Azure VM `settlesafe-vm`:**
  - Standard_D4as_v4 (4 vCPU / 16 GB), India South Central, Ubuntu 24.04.
  - Public IP 172.198.49.227. NSG: only 22 and 8080 open. Runs 24/7 until the demo (no auto-shutdown in this region).
- **SSH:** `ssh ss`. `~/.ssh/config` has LocalForwards:
  - 8000 → 30080 (API)
  - 5601 (Kibana)
  - 8200 → 30820 (Vault)
  - 9200 (ES)
  - For one-off commands while a tunnel is open: `ssh -o ClearAllForwardings=yes ss '...'`.
- **k3s** (traefik disabled), Helm 3. Namespaces:
  - `settlesafe`: postgres StatefulSet, payments-api + HPA 2–6 @60% CPU, NodePort 30080, txn-generator, CronJobs `settlement-stable` (*/2) and `recon` (* * * * *), ConfigMaps `app-config` (TZ=IST-5:30) and `settlement-tracks` (stable_buckets 0-9)
  - `vault`: standalone, Helm chart 0.29.1 with injector, NodePort 30820
  - `ml`: ml-service (NodePort 30090; `/risk`, `/select-tests`, `/model-info`, `/health`)
  - `observability`: Filebeat DaemonSet
- **ELK 8.15.3:** Docker Compose project `elk` under `/opt/settlesafe/deploy/elk`.
  - ES :9200, security off, 1 GB heap.
  - Logstash :5044 (beats) and 127.0.0.1:8081 (http, Jenkins events).
  - Kibana 127.0.0.1:5601.
  - Indices are daily: `app-logs-*`, `settlement-results-*`, `recon-results-*`, `deploy-gate-*`, `ci-builds-*`, `ci-tests-*`, `deployments-*`, `ml-*`.
  - Kibana dashboards: "SettleSafe 1 · App activity", "2 · Settlement health", "3 · CI & deployments".
- **Jenkins:** 2.580.x LTS on Java 21, native, :8080.
  - Admin password: `/etc/default/jenkins-casc` on the VM (`JENKINS_ADMIN_PASSWORD`).
  - JCasC + job-dsl create job `settlesafe-main` (GitHub webhook + pollSCM H/5). CI venv: `/opt/settlesafe-ci/venv`.
  - Vault AppRole credential id `vault-approle` (role/secret ids in `/etc/default/jenkins-vault`).
  - POSTs to the Jenkins API need a crumb (`/crumbIssuer/api/json` + cookie jar).
- **Vault (standalone since 2026-12-14 01:41 IST, D5).** File storage on a 1Gi PVC, 1-share init. Unseal key + root
  token only in the Mac's gitignored `ansible/.secrets/vault-init.json`. After a VM/pod restart:
  `ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags unseal`. Fallback: `vault_mode: dev` in
  `ansible/roles/vault/defaults/main.yml` (then revert the API annotations to KV).
  - Database engine: role `settlesafe-app` → short-lived Postgres users (TTL 1h, max 24h) for payments-api and the
    API canary (`database/creds/settlesafe-app`). Batch Jobs/CronJobs still read KV `secret/settlesafe/db`.
  - KV v2 paths: `secret/settlesafe/db` (username, password, dsn), `secret/settlesafe/pg-superuser`, `secret/ci/dockerhub` (username, token).
  - Policies (in `vault/policies/*.hcl`): settlesafe-app, settlesafe-migrate, postgres, jenkins.
  - Kubernetes auth roles for SAs settlesafe, settlesafe-migrate, postgres.
  - Injector: API sidecar; CronJobs, Jobs and postgres are init-only.
  - Dev root token and AppRole ids: gitignored `ansible/.secrets/` on the Mac.
- **Docker Hub:** `hades504/settlesafe:<BUILD>-<SHA7>` (the user is `hades504`). Token in Vault `secret/ci/dockerhub`.
- **Ansible** (from the Mac):
  - `ansible-playbook -i ansible/inventory.ini ansible/site.yml [--tags common,docker,k3s,elk,vault,jenkins,app_deploy]`. Idempotent (re-run changed=0).
  - Secrets in gitignored `ansible/secrets.yml` and `ansible/.secrets/`.
- **Local dev (Mac):** `.venv` (Python 3.12), Homebrew Postgres 18.
  - Run: `TEST_DATABASE_URL=postgresql://localhost/settlesafe_test .venv/bin/pytest -q -n 4`. Currently **231 tests pass**.
  - Lint: `.venv/bin/ruff check .`. No Docker on the Macs.

## 4. Code map
- **`app/common/`:** config, db (`FileDsnConnection` re-reads `/vault/secrets/db` per connection), logging (JSON lines), money, windows, checksum, migrate (+ `schema.sql`), seed.
- **`app/payments_api/main.py`:**
  - FastAPI: `POST /payments`, `/health`, `/version`, `/api/batches`, `/api/gates`, dashboard.
  - Banner "SettleSafe — every paisa reconciled · build #N · sha".
  - Request logs carry `track`.
- **`app/txn_generator/main.py`:** async, 20 tps. Waits for /health; load shedding with a `dropped` counter.
- **`app/settlement_job/main.py`:**
  - Scope from `SCOPE_END`, else floor(now). Expected snapshot, then keyset pages ordered by txn_id (PAGE_SIZE 200), grouped by (merchant, window).
  - Payout insert is `ON CONFLICT (idempotency_key) WHERE status <> 'voided' DO NOTHING`.
  - `DRY_RUN=1` → `shadow_payouts`. `TRACK` is stable/canary/shadow (shadow requires dry run).
- **`app/recon_job/`:** an independent recompute; it fails closed.
- **`app/gate/`:**
  - Blocking checks: count, amount, checksum, duplicates, recon, shadow_diff.
  - The volume baseline is needs_approval. It uses median ± max(4·MAD, 20%) over 30 bucket-0 windows, **anchored on the batch's `started_at`**, never on the candidate's reported scope.
  - Exit codes: 0 pass (release), 1 fail (void), 3 needs_approval.
- **`ci/Jenkinsfile`:** stages in order:
  1. Checkout: clears `reports/`, computes changed.txt.
  2. Change features: `ml/features/change.py`.
  3. Risk: `ml/risk/score.py`. Reasons are rendered with `jq`, because the sandbox forbids `JSONArray.join`.
  4. Test plan: `ci/select_tests.py`. Pytest runs `@reports/tests.txt`.
  5. Lint.
  6. Test: CI Postgres via compose, `pytest -n 4 --reruns 1`, JUnit, `ship_junit`.
  7. Build & push: `withVault` Docker Hub.
  8. Migrate.
  9. Approve: tier high, 15-minute `input`.
  10. Settlement canary: only if batch code changed or tier high; 2 windows if high.
  11. API rollout: low → rolling update; medium/high → API canary pod with a 60/180 s bake and an ES check, then the rolling update.
  12. Promote batch images.
  13. Post: `ci.build` and `ci.deploy` events.
  - Build parameter `RISK_MODEL` points the scorer at another model file (drills).
- **`ci/scripts/`:**
  - `settlement_canary.sh <IMAGE> <BUILD> <N> <SHA>`: bucket-0 mutex ConfigMap `settlement-canary-lock`. Judge = current `cronjob/settlement-stable` image.
  - `wait_window.py`, `resolve_gate.sh`.
  - `fault_experiment.sh [REPEATS] [branches…]`: builds fault images on the VM and imports them into k3s, runs the canary, checks the SQL exactly-once invariants, writes `reports/fault_experiment.jsonl` on the VM.
  - `api_canary_check.py`, `zero_downtime_check.py` (`--stop-file` mode), `post_event.py`, `ship_junit.py`.
- **`ml/`:**
  - `features/change.py`: Kamei metrics + money_path/schema/deps/infra/batch_code flags.
  - `features/importgraph.py`.
  - `risk/train.py`: ApacheJIT; data in gitignored `ml/data/apachejit/apachejit_total.csv`, downloaded from github.com/harsh8398/apachejit `dataset/`.
  - `risk/score.py`, `risk/guardrails.py`.
  - Committed model: `ml/models/risk_lr_v1.joblib` + `.metrics.json`.
  - `mutation/` (D2): `operators.py`, `refactors.py`, `generate.py`, `oracle.py`, `run.py`.
- **`deploy/`:** `k8s/base/*.yaml` and `k8s/jobs/*.yaml`. The jobs are envsubst templates: db-migrate, settlement-shadow/canary, recon-once, canary-gate, load-spike, api-canary.
- **`observability/`:**
  - Logstash pipeline routes by `event.dataset`.
  - ES index template (numeric mappings for build fields).
  - `kibana/build_dashboards.py` → `dashboards.ndjson`, imported by the `elk` role.

## 5. Status and evidence (2026-12-14 ~00:55 IST)
- **Gate B2, Gate 1** (push → webhook → … → refresh shows build; ELK logs) and **Gate 2** (Vault, no secrets in git, HPA 2→6, idempotent Ansible): green 2026-12-13.
- **Gate 3 green** (run fx12132355):

  | Candidate | Canary Job | Gate | Caught by | Batch |
  |---|---|---|---|---|
  | skip-half | Complete | FAIL | count, amount, checksum, recon, shadow | voided |
  | rounding-drift | Complete | FAIL | recon, shadow | voided |
  | timezone-slip | Complete | FAIL | shadow_diff + volume_baseline (after the anchor fix; 0 txns vs band [166, 326]) | voided |
  | clean | Complete | PASS | — | released |

  Every run: 0 live duplicates, 0 bucket-0 transactions left unsettled.
- **Gate 4 green:**
  - #14 docs → low, heuristic 169/204.
  - #19 money path → medium, heuristic 193/204, 1-window canary pass.
  - #17 Jenkinsfile → medium, full suite.
  - #18 drill (`RISK_MODEL` → corrupt file) → fallback high, full suite, approval prompt. Unapproved after 15 min → "not deploying".
  - From 01:25 IST 2026-12-14 the user authorised Claude to approve Jenkins inputs during testing (only after every
    blocking money check passed; log each in PROGRESS). Demo-day approvals are the user's own.
- **Risk model:** ApacheJIT, 106,674 commits, time split 80/20.
  - LR AUC 0.801, Brier 0.135; 52% of buggy commits caught at 20% effort. HGB AUC 0.812 (LR deployed).
  - Figure: `docs/figures/risk_effort_curve.png`.
- **D1 API canary done** (build #20): canary 244 requests vs stable 1,779 → pass; 974 probes, 0 errors.
- **D2 in progress:**
  - Corpus run on the VM: clone `/opt/settlesafe-data/mutation-repo`, scratch Postgres compose project `mutation` on port 55499.
  - Command: `nohup /opt/settlesafe-ci/venv/bin/python -m ml.mutation.run --pg postgresql://postgres:ci@127.0.0.1:55499/postgres --jobs 2`.
  - Log: `/opt/settlesafe-data/mutation-run.log`. Output: `/opt/settlesafe-data/mutation-repo/ml/data/mutation/corpus.jsonl`.
  - 439 candidates: 289 mutants + 150 refactors, seed 816. The run is resumable.
  - Oracle reference: 150 payouts, 1,948 transactions settled.
- **D6 faults pushed** (both pass all 231 tests; both are oracle-bad without crashing):
  - `faults/dup-on-retry`: settles page by page and retries own-batch conflicts under a page key → duplicate payouts.
  - `faults/open-window`: SCOPE_END taken as the window to settle *through* → scope one window too far.
  - Canary run started: `ci/scripts/fault_experiment.sh 1 dup-on-retry open-window`. Log: `/opt/settlesafe/reports/fx-run3.out`.
  - Expected: dup-on-retry → duplicates + shadow (+ recon); open-window → shadow + baseline.

### Update 2026-12-14 ~01:55 IST
- **D2:** corpus run restarted after a /tmp lock-file bug (first 114 rows invalid) and a worktree bug; ~391/439 done.
  Summary at 379: tests catch 188/223 mutants, 8 silent (3 fully silent: mut-0011, mut-0033, mut-0047; 5 crash the job
  on oracle data), all 101 refactors clean. Tools: `python -m ml.mutation.summary corpus.jsonl`.
- **D6 done:** dup-on-retry → FAIL [duplicates, recon, shadow_diff]; open-window → FAIL [shadow_diff, volume_baseline].
- **Gate fix:** the volume baseline judges each window the batch settled (from `transactions`), not the batch total.
- **D3 (most):** testsel_v1 (LR, APFD 0.924 vs heuristic 0.923 vs random 0.829), `ml/testsel/policy.py`, ml-service,
  `ci/scripts/risk_client.py` + `select_client.py` (10 s timeout → base → high/full), Jenkinsfile uses them. Left: two-stage risk.
- **D5 done** (see Vault above). **D4 code done:** `ml/registry.py`, `ci/Jenkinsfile.ml` (`settlesafe-ml`),
  `ci/Jenkinsfile.nightly` (`settlesafe-nightly`), dashboard 4. Left: apply the jenkins role (restarts Jenkins: wait for
  an idle pipeline), run settlesafe-ml once normally (promote) and once with FORCE_REFUSE_DRILL (refuse).
- **E7 tooling:** `ml/mutation/materialize.py`; `ci/scripts/fault_experiment.sh 1 mut-0011 …` builds corpus mutants.
- **Fixes:** Filebeat OOM (700Mi), API canary p95 needs a persistent breach (>1/3 of 15 s buckets), canary resumes
  remaining windows after an approved needs_approval run.
- **Builds:** #26 user drill (fallback high, approved, failed closed at the API canary because Filebeat was down);
  #27 high (approved by Claude) shipped; #28 false p95 failure (fixed); #29 high, approved by Claude.

## 6. What is left (in this order) — as of 2026-12-14 02:20 IST
DEPTH D1–D7 are done. Docs: `report.md`, `runbook.md`, `demo-script.md`, `form-text.md` written; `results.md` has
E2, E3, E5, E6, E7 final and E1 partial. Remaining:
1. **E1** is running on the VM (`/opt/settlesafe-data/run-e1.sh`, log `/opt/settlesafe/reports/e1-run.out`, prints
   `E1-DONE` at the end; 15 fault runs (TAG e1f) and 8 clean runs (TAG e1c), ~3 min each). When done:
   - `scp ci/scripts/collect_results.py ss:/opt/settlesafe-data/`
   - on the VM, `/opt/settlesafe-ci/venv/bin/python collect_results.py --faults /opt/settlesafe/reports/fault_experiment.jsonl --out-dir results-out`
   - copy `results-out/*.json` into `docs/results/` and fill the E1 table in `results.md` from `e1_faults.json`
     (rows tagged e1f-/e1c-): caught per layer, false rollbacks on clean (target 0), 0 duplicates, bucket-0 leftovers 0.
   - Note: the E7 mutant rows are in the same file.
   - Note: rounding-drift run 1 also tripped `volume_baseline`.
2. **E4** is queued: `/opt/settlesafe-data/run-e4.sh` (same as `ci/scripts/hpa_experiment.sh`) starts by itself after
   E1-DONE and writes `/opt/settlesafe/reports/e4/` (log ends `E4-DONE`, ~20 min). Then summarise it. Original plan:
   - `kubectl -n settlesafe get hpa -w` while running the load Job `deploy/k8s/jobs/load-spike.yaml` (RATE=400, 5 min).
   - Record replicas over time, p95 and throughput from `gen.summary` in ES, against the 2-replica baseline.
   - Fill the E4 section of `results.md`.
3. Update the E1/E4 lines in `report.md` §6 and tick B7 items in PROGRESS.
4. The user records the demo and rehearses (Gate 5). Demo approvals are the user's; Claude may approve test-phase
   Jenkins inputs only after the blocking checks pass (log each in PROGRESS).

## 7. Known issues and lessons
- Jenkins: after a jenkins-role restart, job-dsl jobs may need POST `/reload` to appear. A new job's first build
  has no parameters (use `/build`, then `buildWithParameters`).
- Builds batch every commit since the last *successful* build, so after a failure the next diff is large and often
  scores high: Claude may approve (test phase) once the full suite is green.
- Today's `ci-builds` docs were lost by a reindex mistake and restored from Jenkins artifacts (`restored: true`).
  - Lesson: `refresh=true` on the first reindex, and verify counts before deleting.
- A corrupt model committed to git is caught by unit tests (#15/#16 failed). Simulate CI-host breakage with `RISK_MODEL`.
- API canary pods share the stable selector `app=payments-api`; they are told apart by `track=canary` (documented deviation).
- Dashboard objects need `typeMigrationVersion`, and bucket columns first. A full page reload is needed after import.
- PyPI from the VM needs classic TLS curves (OpenSSL config in the Dockerfile).
- Jenkins sandbox: avoid `.join`/`.take` on JSON arrays and `String.format`; use `jq` in `sh` instead.
