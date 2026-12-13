# HANDOFF-50: SettleSafe (written at the 50% mark of the 5-hour usage window)

Generated 2026-12-14 03:50 IST from commit 22c2efe. Standalone: read all of it.
Contains no secrets (locations only). Conventions: commit + push after every task, **no Co-Authored-By /
Claude attribution lines**, check `git diff --cached | grep -iE "password|token|secret"` before committing.

**In flight right now:** nothing: all build work is done and main is green (#42); only the user's tasks remain (budget alerts, demo recording + rehearsal, form)

---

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

## 6. What is left — as of 2026-12-14 03:20 IST
All of CORE B0–B6, DEPTH D1–D7 and the B7 experiments E1–E7 are done. The docs (`results.md`, `report.md`,
`runbook.md`, `demo-script.md`, `form-text.md`) are final. Remaining, all the user's:
1. Azure budget alerts ($30/$60) in the portal.
2. (Webhook verified working.)
3. Record the demo (full + per-scene clips) following `docs/demo-script.md`, then rehearse twice over Meet (Gate 5).
   Demo approvals are the user's.
4. Paste `docs/form-text.md` into the course form.
Optional for an implementer: polish only. No new features; FREEZE applies.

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

---

## Live status snapshot (VM)

```
VM time: Mon Dec 14 03:50:52 IST 2026
 03:50:52 up  5:34,  2 users,  load average: 2.99, 2.07, 2.12
kube-system deployment.apps/coredns 1/1 1
kube-system deployment.apps/local-path-provisioner 1/1 1
kube-system deployment.apps/metrics-server 1/1 1
ml deployment.apps/ml-service 1/1 1
settlesafe deployment.apps/payments-api 2/2 2
settlesafe deployment.apps/txn-generator 1/1 1
vault deployment.apps/vault-agent-injector 1/1 1
settlesafe statefulset.apps/postgres 1/1 5h
vault statefulset.apps/vault 1/1 129m
observability daemonset.apps/filebeat 1 1
settlesafe cronjob.batch/recon * *
settlesafe cronjob.batch/settlement-stable */2 *
settlesafe horizontalpodautoscaler.autoscaling/payments-api Deployment/payments-api cpu:
non-Running pods (excluding finished Jobs):
settlesafe      txn-generator-576fc976d6-7gpqc                         1/1   Terminating   0     18m
Vault sealed: false
ml-service: {"testsel":"testsel_v3","risk":"risk_lr_v1","project":"risk_project_v1"}
settlesafe-main #42 SUCCESS 22c2efe: Filebeat: harvester_limit 512, close inactive 30s (new canary pod's file starved behind the backlog in #41) risk 0.5778 &rarr;  med
settlesafe-main #41 FAILURE af4280f: API CANARY FAILED [requests]
settlesafe-main #40 FAILURE 303accf: API CANARY FAILED [requests]
settlesafe-main #39 FAILURE fe16826: API CANARY FAILED [requests]
settlesafe-ml #3 SUCCESS testsel_v4: refused (APFD 0.9463 vs 0.9470 (-0.0007) below the +0.01 bar)
settlesafe-ml #2 SUCCESS testsel_v3: PROMOTED (APFD 0.9470 vs 0.9238 (+0.0232))
settlesafe-ml #1 FAILURE 
settlesafe-nightly #1 SUCCESS failing 0, missed by selection 0 (full)
E1 log tail:
=== clean (run 8) image=hades504/settlesafe:37-18217bd id=e1c-clean-8
{"branch":"clean","run":8,"canary_job":"SuccessCriteriaMet Complete","gate_exit":0,"verdict":"pass","failed_checks":[],"batch_status":"released","live_duplicate_keys":0,"bucket0_unsettled_before_scope
E1-DONE
fault_experiment.jsonl rows: 38
```

---

## docs/PROGRESS.md (verbatim)

## SettleSafe — Progress

### Clock
- **T0 (start):** 2026-12-13 19:40 IST
- **Deadline (T+52):** ≈ 2026-12-15 23:40 IST. *Adjust this line if the real submission or demo time differs.*

| Checkpoint | Time (IST) | Rule |
|---|---|---|
| CP1 (T+16) | 2026-12-14 11:40 | Gate 1 not green → drop all DEPTH except D1; focus on Gates 2–4 |
| CP2 (T+30) | 2026-12-15 01:40 | Gate 3 not green → drop D5, D6 and D4; D2/D3 only if Gate 4 is green by T+34 (05:40) |
| CP3 (T+40) | 2026-12-15 11:40 | Unfinished DEPTH merged only if its tests pass and it falls back cleanly; else leave it on its branch |
| FREEZE (T+46) | 2026-12-15 17:40 | No new features. B7 only |

**Current block:** DEPTH (D1 done; next D2 mutation corpus)
**Current status:** Gates B2, 1, 2 and 3 green (Gate 3: 2026-12-14 00:05 IST, far ahead of CP2). Gate 4 green 2026-12-14 00:40 IST (T+5 h). D1 done. Next: D2 (mutation corpus, run in the background) with D5/D6 alongside.

### Facts (fill in as they become known; never put secrets here)
| Item | Value |
|---|---|
| GitHub repo URL | git@github.com:NirbhaySharma504/settlesafe.git (https://github.com/NirbhaySharma504/settlesafe) |
| Docker Hub user | hades504 (image hades504/settlesafe) |
| VM public IP | 172.198.49.227 |
| VM private IP | 172.16.0.4 (subnet 172.16.0.0/24; no overlap with k3s 10.42/10.43 or docker 172.17) |
| VM size actually used | Standard_D4as_v4 (4 vCPU, 16 GB, AMD x64), region India South Central, $0.182/hr |
| Jenkins URL | http://<VM IP>:8080 |

---

### B0 Setup (2 h)
**User (manual):**
- [x] Azure: create VM **Standard_D4as_v5**, Ubuntu 24.04, 64 GB Standard SSD, static public IP, SSH key auth, user `azureuser` (PLAN §1, §6.2)
- [x] Azure: network rules: inbound only 22 and 8080
- [ ] Azure: budget alerts at $30 / $60 (auto-shutdown not supported in this region; see Deviations)
- [x] Mac: `brew install python@3.12 ansible`; `.venv` built (`make venv`); local Postgres 18 running (brew services) with DBs `settlesafe_test`, `settlesafe_dev`
- [x] Mac: add the `Host ss` block to `~/.ssh/config` (PLAN §6.3) and check that `ssh ss` works
- [x] GitHub: create a **public** repo `settlesafe`; add the teammate as collaborator
- [x] Docker Hub: create the public repo `settlesafe` + an access token (Read/Write). Keep the token for `ansible/secrets.yml`; never in git

**Claude:**
- [x] Repo scaffold, `CLAUDE.md`, `docs/PLAN.md`, `docs/PROGRESS.md`, Makefile, pyproject, requirements, .gitignore, git init
- [x] Add the GitHub remote + first push
- [x] `ansible/inventory.ini` with the VM IP
- [x] `ansible/secrets.yml` filled (token by user; passwords generated; chmod 600; gitignored)

**Gate 0:** repo pushed; `ssh ss` works → [x] 2026-12-13 (budget alerts + teammate SSH access still optional)

### B1 App core (5 h): PLAN §3.1, §3.2, §4.1–4.5, §4.14
- [x] `app/common`: config, logging (JSON, §3.3 fields), db (pool + FileDsnConnection), money, windows, checksum, schema.sql (+ roles), migrate, seed
- [x] payments-api + dashboard
- [x] txn-generator
- [x] settlement job (+ `--dry-run` → `shadow_payouts`)
- [x] recon job (independent; import rule)
- [x] gate (all 7 checks, baseline, release/void, resolve, exit codes)
- [x] unit + integration + smoke tests (≥ 15 safety)

**Gate B1:** `make test itest` green → [x] 2026-12-13 22:45 IST: 163 tests pass (31 safety), serial and `-n 4`; ruff clean

### B2 Platform base (4 h): PLAN §6.1, §1
- [x] Ansible roles `common`, `docker`, `k3s`, `elk`, `app_deploy` + `site.yml` (first run: ok=44 changed=27 failed=0)
- [x] ~~Self-deallocate at 06:00 IST~~ dropped: the user chose to keep the VM running 24/7 until the demo (≈ ₹410/day, ≈ ₹1,100 total, well inside the credit)
- [x] Logstash pipeline, ES index template, 8 Kibana data views
- [x] Dockerfile, `docker-compose.yml` (local stack), `docker-compose.ci.yml` (CI Postgres)
- [x] `deploy/k8s/base` (temporary plain DB Secret rendered by `app_deploy`, never in git)

**Gate B2:** app runs in k3s; ES up → [x] 2026-12-13 23:05 IST: postgres, payments-api ×2 + HPA, generator, settlement/recon CronJobs running; 6 stable batches released, recon PASS, 0 stale unsettled; ES/Logstash/Kibana up

### B3 Pipeline (4 h): PLAN §5, §6.4
- [x] Ansible `jenkins` (JCasC: admin, `dockerhub` credential, job `settlesafe-main` with githubPush + pollSCM fallback; plugins; CI venv; kubeconfig) + `app_deploy`
- [x] Jenkinsfile stages 1, 5–8, 11–13 (full suite; Docker Hub creds temporarily in Jenkins). Every stage's commands were run by hand as the `jenkins` user on the VM: 170 tests passed against the CI Postgres, image `hades504/settlesafe:b3test-1` pushed, migrate Job complete, rolling update with **91 probes / 0 errors**, CronJobs + generator promoted
- [x] GitHub webhook → `http://<IP>:8080/github-webhook/` (verified 03:20 IST: active, push events, last delivery 200; builds show "Started by GitHub push")
- [x] Filebeat DaemonSet → Logstash (app-logs ≈ 10k docs, settlement/recon results indexed); `post_event.py`, `ship_junit.py`, `zero_downtime_check.py` (+ 7 unit tests)

**Gate 1 (20 marks):** banner push → webhook → tests → Docker Hub → rolling deploy → refresh shows the new build; logs in Kibana; 0 generator errors → [x] 2026-12-13 23:21 IST: build #2 (`2-ef8487f`, 71 s): lint, 171 tests, image pushed with Vault creds, migrate, rollout 121 probes / 0 errors, `/version` shows the new banner; webhook deliveries 200 (first job build had to be manual, see runbook)

### B4 Advanced (4 h): PLAN §1 Secrets, §6.1
- [x] Vault role (dev via Helm chart 0.29.1, KV v2, 4 policies in `vault/policies/`, k8s auth roles per SA, injector for api (sidecar) / CronJobs + migrate + postgres (init-only), AppRole → Jenkins `withVault`; fixed dev root token + AppRole ids in gitignored `ansible/.secrets/` so `--tags vault` restores identities after a restart). Verified: `/vault/secrets/db` in api pods, withVault test build read Docker Hub creds (masked)
- [x] Remove temporary secrets: `settlesafe-db` Secret deleted (no Secrets left in the namespace), Jenkins holds only `vault-approle`
- [x] HPA + spike runbook (`deploy/k8s/jobs/load-spike.yaml`, `docs/runbook.md`): 400 tps offered → 2 → 4 (30 s) → 6 (45 s) replicas, 0 errors; API saturates ≈ 200 rps on the shared node; generator now sheds load (`dropped`) instead of queueing
- [x] Idempotency pass: full `site.yml` re-run → **ok=70 changed=0** (postgres apply gated on `kubectl diff`; dropped a task that fought the pipeline)
- [x] Kibana dashboards 1–2 (generated by `observability/kibana/build_dashboards.py` → `dashboards.ndjson`, imported by the `elk` role; verified rendering in the browser)

**Gate 2 (+3):** no secrets in the repo; `/vault/secrets/db` present in pods; HPA 2 → ≥ 4; re-run ≈ 0 changed → [x] 2026-12-13 23:45 IST: 0 of 7 real secret values in any commit (`git log --all -S`), no k8s Secrets in `settlesafe`, `/vault/secrets/db` in api pods, HPA 2 → 6, `site.yml` re-run changed=0. Webhook-triggered build #3 green (119 probes / 0 errors)

### B5 Settlement canary (6 h): PLAN §4.6, §4.7, §3.5
- [x] `k8s/jobs` templates (shadow, canary, recon-once, gate, migrate, load-spike); all Vault-injected (init-only agent)
- [x] `settlement_canary.sh`, `wait_window.py`, `resolve_gate.sh`, judge-image logic, bootstrap skip, resettle. Clean run on the VM (t2): 292 bucket-0 rows (2 pages), shadow diff 0, baseline ok (median 239, 27 windows), gate PASS, 5 payouts released
- [x] Jenkinsfile stage 10: canary → exit 3 → `input` (15 min, default reject) → resolve; fail → FAILURE with the reason, `failure_class=gate`. Builds #6–#9 green with canary PASS. Canary mutex (ConfigMap lock) so pipeline and experiments never share bucket 0
- [x] `faults/skip-half`, `faults/rounding-drift`, `faults/timezone-slip` pushed (each passes the full suite: 182/182)
- [x] `fault_experiment.sh`: builds each fault image on the VM, imports it into k3s, runs the canary, checks the money with SQL → `reports/fault_experiment.jsonl`

**Gate 3 (30/30):** each fault → Completed → FAIL at the expected layers → voided → bucket 0 settled exactly once; clean → PASS + released → [x] **GREEN 2026-12-14 00:05 IST** (run fx12132355):

| Candidate | Canary Job | Gate | Failed checks | Batch | Live dup keys | Bucket-0 txns left unsettled |
|---|---|---|---|---|---|---|
| skip-half | Complete | FAIL | count, amount, checksum, recon, shadow_diff | voided | 0 | 0 |
| rounding-drift | Complete | FAIL | recon, shadow_diff | voided | 0 | 0 |
| timezone-slip | Complete | FAIL | shadow_diff (self-checks pass 0 = 0) | voided | 0 | 0 |
| clean (8-33f4e7b) | Complete | PASS | none | released | 0 | 0 |

Found by this run: the baseline compared against history before the *candidate-reported* scope, so a slipped scope picked its own (empty) comparison window and showed `skipped`. Fixed: the gate anchors history on the batch's `started_at` (DB clock), so timezone-slip now also trips the baseline (integration test added).

### B6 Adaptive base (3 h): PLAN §4.8, §4.9, §3.5
- [x] ApacheJIT `dataset/apachejit_total.csv` (106,674 commits, columns as planned) → `ml/risk/train.py` → `risk_lr_v1.joblib` + metrics + `docs/figures/risk_effort_curve.png`. Time split 80/20: **LR AUC 0.801**, Brier 0.135, 52% of buggy commits caught at 20% effort; HGB AUC 0.812 (within 0.03 → LR deployed)
- [x] `ml/features/change.py`, `ml/risk/score.py`, `guardrails.py` + tests (corrupt/missing model or features → tier high, `fallback: true`)
- [x] `ci/select_tests.py` (+ `ml/features/importgraph.py`) + tests; history = last full-run JUnit kept in `/var/lib/jenkins/settlesafe-history`
- [x] Jenkinsfile stages 2–4, 9 + the tier matrix (live since build #12); dashboard 3 "SettleSafe 3 · CI & deployments" (risk per build, tiers, tests X/Y, test seconds by mode, builds and deployments tables, commit-to-live, failed tests)

**Gate 4:** builds show score, tier, reasons and tests X/Y; low/medium/high sample commits take their paths; corrupt model → fallback high, still ships → [x] **GREEN 2026-12-14 00:40 IST** (one human step left for the demo, see below)

| Build | Change | Risk → tier | Tests | Approval | Settlement canary | Result |
|---|---|---|---|---|---|---|
| #14 | docs only | 0.19 → **low** | heuristic 169/204 (30% budget) | — | skipped (no batch code) | shipped, rolling, 0 errors |
| #19 | money-path file (`app/gate/baseline.py`) | 0.05, guardrail → **medium** | heuristic 193/204 (60% budget; 52 impacted + 39 safety) | — | 1 window, PASS | shipped, 0 errors |
| #17 | `ci/Jenkinsfile` | 0.09, guardrail → **medium** | full 204/204 (shared code) | — | skipped | shipped |
| #18 | drill: `RISK_MODEL` → corrupt file on the Jenkins host | model error → **high** (`fallback: true`) | full 204/204 | `input` shown with the reasons; nobody approved in 15 min → "not approved: not deploying" | (2 windows after approval) | stopped, fail-closed |

Notes: a corrupt model committed to git (#15/#16) is caught by the unit tests that load the committed model, as it should be. Hence the `RISK_MODEL` build parameter, which simulates a broken model artifact on the CI host. The approval itself is a human's: Claude did not approve #18. **For the demo:** Jenkins → settlesafe-main → Build with Parameters → `RISK_MODEL=/var/lib/jenkins/settlesafe-history/corrupt-model.joblib` → approve the prompt → full suite + 2 canary windows → ships.

### DEPTH (only after Gate 4; order: D1 → D2 + D3 → D5 → D6 → D4 → D7)
- [x] **D1** API canary (§4.13): `deploy/k8s/jobs/api-canary.yaml` + `ci/scripts/api_canary_check.py` (split by `track`; ≥ 30 requests with one 60 s extension; 5xx ≤ stable + 1 pp; p95 ≤ 1.5× + 50 ms; ES errors fail closed). Build #20 (medium): canary 244 requests, p95 0.7 ms vs stable 1,779 / 5.8 ms → PASS → rolling → canary deleted; 974 probes / 0 errors across the whole lifecycle. 0.3 h
- [x] **D2** mutation corpus (§4.10), 439/439 candidates (finished 01:52 IST 2026-12-14; restarted twice: /tmp lock
  permission bug, stale worktrees). 289 mutants: 188 caught by tests (65%), 62 oracle-bad, **8 silent** (tests pass,
  payouts differ; 3 without crashing: mut-0011 early_break, mut-0033 `<`→`<=`, mut-0047 `1`→`0`, all in
  `app/settlement_job/main.py`), 93 equivalent. 150 refactors: all clean. `docs/results/mutation_corpus_summary.*`.
  Corpus: gitignored `ml/data/mutation/`, on the VM `/var/lib/jenkins/settlesafe-history/mutation/corpus-latest.jsonl`.
- [x] **D5** Vault standalone + unseal + dynamic DB creds (2026-12-14 01:41–01:47 IST, ~45 min incl. prep)
  - `vault_mode: standalone` (fallback `dev`): file storage on a 1Gi local-path PVC, 1-share init; unseal key + root
    token only in the Mac's gitignored `ansible/.secrets/vault-init.json`. After a VM/pod restart:
    `ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags unseal`. Re-run of `--tags vault`: changed=0.
  - Database engine: Postgres login `vault_admin` (CREATEROLE + ADMIN of `settlesafe_rw`), role `settlesafe-app`
    (`CREATE ROLE … VALID UNTIL … IN ROLE settlesafe_rw`, TTL 1h, max 24h, revocation drops the role).
    The playbook checks a dynamic user can read `merchants` (50) and revokes it.
  - payments-api (and the API canary) now render the DSN from `database/creds/settlesafe-app`; both pods run as
    `v-kubernet-settlesa-…` users; generator 201/201 ok after the switch. Batch Jobs/CronJobs stay on KV
    (init-only, a recon every minute would otherwise mint a Postgres role per minute).
  - Known: the injector's init container and sidecar each take a lease (2 roles per pod); the init one expires in 1 h.
- [x] **D6** faults `dup-on-retry`, `open-window` pushed (both pass 231/231 tests, both oracle-bad without crashing). Canary: dup-on-retry → FAIL [duplicates, recon, shadow_diff], voided, bucket 0 once; open-window → FAIL [shadow_diff, volume_baseline], voided, bucket 0 once (the candidate settled one window too far; self-checks and recon are consistent with its own scope, so only the judge-side layers see it)
- [x] **D3** test-failure model, two-stage risk, ml-service, clients + fallback chain, dashboard 4 (01:05–02:00 IST)
  - [x] testsel_v1 (LR; GroupKFold by mutated file on 164 corpus candidates): APFD 0.924 vs heuristic 0.923 vs random 0.829; caught@30% 0.99
  - [x] ml-service (`ml` ns, NodePort 30090, image `settlesafe-ml:risk_lr_v1-testsel_v1` built on the VM + imported into k3s)
  - [x] `risk_client.py` / `select_client.py` (10 s timeout → base scripts → tier high/full); Jenkinsfile uses them (`ML_URL`)
  - [x] two-stage risk `risk_project_v1` (calibrated LR on corpus labels + `jit_prior`; GroupKFold by file):
    AUC 0.866 vs JIT prior alone 0.368 on 346 labelled changes. Served as max(JIT, project): the corpus confounds
    diff shape with label (1-line mutants vs larger refactors), so alone it would under-score big real commits.
  - [x] dashboard 4 "SettleSafe 4 · Models" imported
  - **D3 gate GREEN (02:20 IST):** builds #32/#33 ran `selection_mode=model` (212/249 tests, source ml-service).
    Drill with ml-service scaled to 0 (CI clients on the VM): risk → `source: base` (same tier), test plan →
    `heuristic` (74/249), both with `service_error: ConnectError`; scaled back to 1.
  - Build #29 (D5 + D3 clients) SUCCESS: high tier (approved by Claude), 2 canary windows passed, dynamic-creds API canary passed.
- Gate 4 drill by the user (build #26, 2026-12-14 01:00–01:22 IST): `RISK_MODEL`=corrupt → fallback **high**, full suite 232/232,
  user approved the Deploy input and the gate's needs_approval (false volume flag, fixed in 5190507). The API canary then
  **failed closed** with 0 canary/stable requests in ES because Filebeat was OOM-killed (300Mi) → fixed in 3bbb03d
  (700Mi, idle-file close, bounded queue). 2,584 probes, 0 errors. Run 2 of 2 never ran after the approval → fixed in
  337a2d1 (the pipeline resumes the remaining windows).
- [x] **D4** lifecycle (2026-12-14 01:30–02:06 IST): `ml/registry.py` (promote if APFD/AUC ≥ current + 0.01, or tie +
  better Brier; service unreachable → refuse), jobs `settlesafe-ml` (retrain → decide → build/push
  `hades504/settlesafe-ml` → set image/env → `ml.train`), `settlesafe-nightly` (full suite, misses vs the last main
  plan, `ci.nightly`), `settlesafe-mutation`. Gate: `ml.train` holds **settlesafe-ml #2 testsel_v3 PROMOTED** (APFD
  0.9470 vs 0.9238, +0.023; ml-service now `hades504/settlesafe-ml:risk_lr_v1-testsel_v3`) and **#3 testsel_v4 refused**
  (FORCE_REFUSE_DRILL, 25% sample: APFD 0.9463, −0.0007 below the +0.01 bar). settlesafe-nightly #1 (manual, 02:08 IST): 249 tests, 0 failing, 0 misses (last main plan was full).
- [x] **D7** E6, E7
  - **E6** (testsel_v3 eval, 439 candidates, 109,311 (change, test) rows, GroupKFold(5) by mutated file, 185 changes
    with failing tests): APFD LR 0.947 / import-graph heuristic 0.939 / random 0.782 / HGB 0.759; failing change caught
    at 10% of tests: 0.83 / 0.83 / 0.51 / 0.38; at 30%: 1.00 / 1.00 / 0.76 / 0.77.
  - **E7** (8 silent mutants, `fault_experiment.sh 1 mut-…`, TAG e7): the 3 non-crashing ones (mut-0011, -0033,
    -0047) → canary Job **Complete**, gate FAIL [count, amount, checksum, recon, shadow_diff (+volume_baseline for
    0047)], voided, 0 live duplicates, bucket 0 settled once. 4 of the 5 crashing ones → Job Failed before finishing (a standard canary sees these too), bucket 0
    re-settled by stable. **mut-0085** (`return 0`→`return 1` at the end of `main()`) settled correctly (249/249,
    money verified, payouts released) but exited 1 → Job Failed, and the canary *passed*: a bug in the canary script
    (it judged only the money). Fixed: a failed candidate Job is always `candidate_job_failed` → release stopped
    (verified money stays released; held money is rejected + re-settled). Results in `/opt/settlesafe/reports/fault_experiment.jsonl` on the VM.

### B7 Evaluate + report + record (5 h, reserved)
- [x] E1–E7 → `docs/results.md` (all final 2026-12-14 03:20 IST)
  - **E1 ✓ (03:00 IST): 15/15 fault runs stopped + voided, 8/8 clean released (0 false rollbacks), bucket 0 settled
    once in all 23; shadow 15/15, recon 9/15, self-checks 6/15, baseline 5/15.** Ran via `/opt/settlesafe-data/run-e1.sh` (3 × 5 faults, TAG e1f; then 8 clean, TAG
    e1c) → `/opt/settlesafe/reports/fault_experiment.jsonl`, log `reports/e1-run.out` (ends with E1-DONE, ~70 min).
  - **E4 ✓ (03:15 IST): HPA 2→6 in ≤31 s, back to 2 after; p95 793→657 ms; 256→272 req/s (single node CPU-bound);
    0 errors / 127,847 requests.** Was queued 02:20 IST: `/opt/settlesafe-data/run-e4.sh` (= `ci/scripts/hpa_experiment.sh`) starts after E1-DONE;
    output `/opt/settlesafe/reports/e4/` (baseline/hpa replicas.tsv + summary.jsonl, log ends E4-DONE).
  - E3 ✓ (32 builds), E5 ✓ (26 deploys, 12,699 probes, 0 errors) in results.md; HANDOFF-50 written 02:15 IST.
  - Collector: `python -m ci.scripts.collect_results` (run in /opt/settlesafe on the VM) → docs/results/e1/e3/e5 json.
- [x] `docs/report.md` ✓, `runbook.md` ✓, `demo-script.md` ✓, `results.md` ✓ (final), `form-text.md` ✓; course form text (PLAN §10, only claims that landed)
- [ ] Record the full demo + per-scene clips
- [ ] Rehearse ×2 over Meet

**Gate 5:** 2 clean rehearsals → [ ]

---

### Log
| When (IST) | Block | Done | Time spent |
|---|---|---|---|
| 2026-12-13 19:45 | B0 | Repo scaffold + context files | 0.2 h |
| 2026-12-13 22:45 | B1 | App core: common, API + dashboard, generator, settlement (+dry-run), recon, gate; 163 tests | 1.5 h |
| 2026-12-13 23:05 | B2 | Ansible common/docker/k3s/elk/app_deploy, Dockerfile, compose, k8s base, Logstash + template; VM provisioned | 0.5 h |
| 2026-12-13 23:20 | B3 | Jenkins role + JCasC, Jenkinsfile, Filebeat, CI scripts; stages run by hand on VM | 0.5 h |
| 2026-12-13 23:45 | B4 | Vault (dev, KV, policies, k8s auth, injector, AppRole/withVault), Secret removal, HPA spike, dashboards 1–2, idempotency | 0.7 h |
| 2026-12-14 00:05 | B5 | Canary templates + script, stage 10, 3 faults, fault_experiment.sh, Gate 3 | 0.8 h |
| 2026-12-14 00:15 | B6 | ApacheJIT model, change features, scorer + guardrails, test selection, Jenkinsfile stages 2–4/9, dashboard 3 | 0.6 h |
| 2026-12-14 00:40 | B6/D1 | Gate 4 sample builds (#14 low, #17/#19 medium, #18 high drill); API canary (#20) | 0.4 h |

- 2026-12-14 01:20 IST: build #26 (corrupt-model drill, approved by the user) hit a false `volume_baseline` flag:
  the canary legitimately settled two windows (487 txns; stable lost bucket 0 three seconds into its 19:34 run)
  and the batch total was compared with a one-window band. Fix: the gate now judges every window the batch
  settled (counted from `transactions`, not the candidate's report); 0 windows still flags (timezone-slip),
  an extra half-open window still flags (open-window). Tests added.

- 2026-12-14 01:40 IST: build #28 failed the API canary on p95 (102.6 ms vs limit 63.6) with unchanged API code. Per
  15 s bucket the canary was 0–1 ms except two stalls (73, 242 ms); stable stalled too (111 ms). Cause: CPU
  contention (mutation corpus, load 5.3 on 4 vCPU) hitting a pod that serves ~10% of traffic. Fix: the p95 check
  needs a persistent breach (> 1/3 of 15 s buckets); #28's window re-judged → pass ("transient spike").
- 2026-12-14 01:29 IST: Claude approved build #27's high-tier Deploy input (risk 0.74 from 746 batched lines; full
  suite 241/241, lint clean). Both canary windows then passed; the build shipped.

- 2026-12-14 02:00 IST: build #30 failed the API canary on p95 (persistent: 3/5 buckets). Cause found in ES: the
  canary served only 31 `/payments` (stable 2,588; median 77 ms vs 4 ms). The generator's keep-alive connections are
  balanced per TCP connection, so they stayed pinned to the old stable pods; the canary saw mostly probe traffic plus
  a few cold-pool payments. Fixes: generator opens a new connection per payment (`GEN_KEEPALIVE=0` default: each payer
  is an independent client; also lets HPA-added pods take load); API waits for `POOL_MIN=4` warm connections before
  it reports ready. (#30's ml/docs change itself was fine.)
- 2026-12-14 02:00 IST: after the jenkins role restart, job-dsl wrote settlesafe-ml/-nightly/-mutation to disk but
  Jenkins did not load them until "Reload configuration from disk" (POST /reload). Runbook note.

### Deviations from PLAN
| When | What | Why |
|---|---|---|
| 2026-12-14 | API canary pods share the stable Deployment's selector (`app=payments-api`) and are told apart by `track=canary` | The stable Deployment's selector is `{app}` only and selectors are immutable; recreating it would cost downtime. Ownership is by ownerReferences, so it works; the HPA averages the canary pod's CPU in too (harmless). |
| 2026-12-13 | VM is D4as_v4 in India South Central (not D4as_v5 in Central India) | Student subscription allows only uaenorth, indiasouthcentral, koreacentral, malaysiawest, eastasia; DSv5/DASv5 quota is 0. Same 4 vCPU / 16 GB, so no plan impact. |
| 2026-12-13 | No Azure auto-shutdown | Not supported in India South Central. The user decided to keep the VM running 24/7 until the demo (≈ ₹1,100 total), so no self-deallocate cron. This also lets the mutation corpus (D2) run overnight. |
| 2026-12-13 | Fault design refined (PLAN §4.7): **rounding-drift** = MDR charged per transaction (`sum(fee_for(a))`) instead of per window, integer-only | A safety test forbids float literals in money paths, so the float version would be caught by tests. The per-txn version passes all fixtures (amounts are multiples of 200) and is caught by recon net + shadow. |
| 2026-12-13 | Fault design refined: **timezone-slip** lives in `settlement_job.params_from_env`: `SCOPE_END` parsed with `strptime(..., '%Y-%m-%dT%H:%M:%SZ').astimezone(UTC)` (naive → local). App pods set `TZ=IST-5:30` (POSIX form, no tzdata needed), so the canary scope shifts 5.5 h back → 0 of 0 settled | The canary always passes `SCOPE_END`, so a "now()" bug would never run in the canary. The env-parsing glue is the deliberately untested seam. |
| 2026-12-13 | Jenkins on **Java 21** (PLAN §1 says JDK 17); apt key `jenkins.io-2026.key` | Jenkins 2.580.x LTS requires Java 21; the 2023 signing key was rotated. |
| 2026-12-13 | Dockerfile: `pip install` uses an OpenSSL config limited to classic curves | OpenSSL 3.5 (python:3.12-slim) sends a post-quantum key share; those TLS handshakes to PyPI's CDN time out from the Azure VM (classic curves work; MSS clamping did not help). Only affects the build's download step. |
| 2026-12-13 | JCasC: no `crumbIssuer` block | `excludeClientIPFromCrumb` no longer exists in current Jenkins; defaults are fine. |
| 2026-12-13 | Local Mac Postgres is 18 (Homebrew), not 16 | Already installed; only used for local tests. CI and k3s use PG 16 as planned. |

### Blockers / notes
- **2026-12-14 03:40 IST, Filebeat OOM loop (builds #39/#40 API canary FAIL [requests], failed closed):**
  - After E1/E7 there were about 450 container log files and 230 pods. Filebeat was OOM-killed within 4 s of every
    start, even at 700Mi.
  - Root cause: `add_kubernetes_metadata` was an *input-level* processor, which Filebeat instantiates per harvester,
    each with its own pod watcher.
  - Ruled out: a huge registry (an empty one also OOMed), long lines, log volume, Logstash/ES back-pressure.
  - Fix: processors moved to the global level → steady ~100–130Mi, logs flowing, k8s metadata intact.
  - Build #41 then failed [requests] with stable 2,684 / canary 0. The new canary pod's file was queued behind the
    35-min backlog (harvester_limit 64, files held 2 m after EOF; ES 8 min behind). Fix: harvester_limit 512,
    close inactive 30 s → ES within ~20 s, memory ~100Mi.
  - **Verified by build #42 (03:50 IST) SUCCESS: API canary PASS, 746 canary / 1,470 stable requests, p95 6.8 vs 5.7 ms,
    0 errors.**
- 2026-12-14: while fixing ci-builds field types I lost today's `ci.build` documents (a reindex read an unrefreshed temp index). Restored builds #2–#10 from the archived `reports/build_event.json` artifacts with their original timestamps (`restored: true`). Builds #1 (failed before checkout) and one manual smoke event are gone.

---

## docs/results.md (verbatim)

## SettleSafe: evaluation results (PLAN §8)

Every number here comes from a script in the repo, run on the project VM. Raw data is in `docs/results/` and
`/opt/settlesafe/reports/fault_experiment.jsonl` on the VM.

### E1: Which gate layer catches which silent fault?
Setup: `ci/scripts/fault_experiment.sh 3 skip-half rounding-drift timezone-slip dup-on-retry open-window` (TAG e1f),
then `… 8 clean` (TAG e1c), run 2026-12-14 02:10–03:00 IST.
- Each run is a real settlement canary on bucket 0 (10% of merchants) with payouts held.
- The judge Jobs run the stable image.
- Afterwards, SQL checks for live duplicate payouts and for bucket-0 transactions left unsettled.
- Raw rows: `/opt/settlesafe/reports/fault_experiment.jsonl` (VM) and `docs/results/e1_faults.json`.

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

### E2: Does the risk model beat chance?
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

### E3: Does adaptive testing save time?
Source: `docs/results/e3_builds.json`, 32 `ci.build` events (`settlesafe-main` #2–#34).

| Plan | Builds | Tests run / total (mean) | Notes |
|---|---|---|---|
| Full suite (high tier, or shared code changed: `app/common`, `ci/`, requirements) | 22 | 100% | 6 of these failed: tests, gate, API canary |
| Import-graph heuristic (base) | 6 | 77% (range 25–97%) | #23 ran 58/231 tests |
| Test-failure model (ml-service) | 2 | 85% (212/249) | #32, #33 low tier |

Findings:
- Most builds took the full suite because tonight's commits mostly touched shared code (`ci/`, `app/common`). The
  policy forces the full suite there, by design.
- The suite is small (about 30 s of test time), so the absolute saving per build is seconds. The value is the policy
  shape: risk decides the budget, and the safety tests always run.
- The nightly full run (`settlesafe-nightly` #1) found **0 misses**: no failing test was ever skipped by a plan.
- Offline, the model's ranking reaches the first failing test far earlier than random (E6).

### E4: Does the API scale?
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
| p95 latency (median of the 10 s windows) | 793 ms | **657 ms (−17%)** |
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

### E5: Zero downtime?
Source: `docs/results/e5_deploys.json`. The prober polls `/version` through the Service during every rollout.

| Deploys with probes | Probes | Errors (non-2xx + connection) |
|---|---|---|
| 26 | 12,699 | **0** |

### E6: Test selection on held-out mutants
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

### E7: The gate on silent mutants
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

---

## docs/runbook.md (verbatim)

## SettleSafe runbook

Operational how-to for the single Azure VM (`ssh ss`). Secrets are never written here: they live in Vault or in the
gitignored `ansible/secrets.yml` and `ansible/.secrets/` on the Mac.

### Access
| What | How |
|---|---|
| Shell | `ssh ss` (one-off commands while a tunnel is open: `ssh -o ClearAllForwardings=yes ss '…'`) |
| API / dashboard | tunnel `localhost:8000` → NodePort 30080 |
| Kibana / ES | tunnel `localhost:5601` / `localhost:9200` |
| Vault UI | tunnel `localhost:8200` → NodePort 30820 (root token: `ansible/.secrets/vault-init.json` on the Mac) |
| Jenkins | `http://<VM IP>:8080`, user `admin`; password: `sudo grep ^JENKINS_ADMIN_PASSWORD= /etc/default/jenkins-casc` |
| ml-service | `curl localhost:30090/model-info` on the VM |

### After the VM (or the Vault pod) restarts
1. Wait for k3s: `kubectl get pods -A` until postgres, payments-api and vault-0 are Running (vault-0 is 0/1 while sealed).
2. Unseal Vault from the Mac: `ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags unseal`.
   - Dev-mode fallback (`vault_mode: dev`): use `--tags vault` instead, which re-creates everything in memory.
3. Pods stuck in `Init` (Vault agent) recover on their own once Vault is unsealed. Otherwise:
   `kubectl -n settlesafe rollout restart deploy/payments-api deploy/txn-generator`.
4. ELK runs under Docker Compose with restart policies: `docker ps` should show elasticsearch, logstash and kibana.

### Re-provision / verify idempotency
`ansible-playbook -i ansible/inventory.ini ansible/site.yml` twice; the second run should report `changed=0`.
Roles can be run alone with `--tags common,docker,k3s,elk,vault,unseal,jenkins,app_deploy`.
- `elk` imports the dashboards from the VM's checkout, which `common` updates. After a dashboard change, run
  `--tags common,elk`.
- `jenkins` restarts Jenkins.
  - Wait for an idle pipeline first.
  - If a job-dsl job does not appear afterwards, POST `/reload` (Manage Jenkins → Reload Configuration from Disk).
  - A brand-new parameterised job needs one plain `/build` before `buildWithParameters` works.

### Jenkins jobs
| Job | Trigger | What it does |
|---|---|---|
| `settlesafe-main` | GitHub webhook, poll H/5 | risk → test plan → lint → tests → image → migrate → (approve) → settlement canary → API rollout → promote |
| `settlesafe-ml` | manual | retrain test-failure model on the corpus → promote only if better (`FORCE_REFUSE_DRILL` shows a refusal) |
| `settlesafe-nightly` | cron `H 1 * * *` | full suite on main; "misses" = failures the last adaptive plan did not select |
| `settlesafe-mutation` | manual (~1 h) | regenerate the mutation corpus |

#### Approvals
- **High tier:** `input` "Deploy?", 15-minute timeout, fails closed.
- **Settlement gate `needs_approval`:** the volume baseline flagged it; reject or timeout voids the held payouts.

Approve only when every *blocking* money check has passed and the flag is explained. Approving through the API needs a
crumb:

```bash
CJ=$(mktemp); C=$(curl -s -c $CJ -u "admin:$P" "$J/crumbIssuer/api/json" | jq -r '.crumbRequestField+":"+.crumb')
ID=$(curl -s -u "admin:$P" "$J/job/settlesafe-main/<N>/wfapi/pendingInputActions" | jq -r '.[0].id')
curl -b $CJ -u "admin:$P" -H "$C" -X POST "$J/job/settlesafe-main/<N>/input/$ID/proceedEmpty"
```

#### Drills
- **Corrupt risk model** (falls back to tier high and still ships):
  - Build with Parameters, `RISK_MODEL=/var/lib/jenkins/settlesafe-history/corrupt-model.joblib`.
  - Expect fallback high, the full suite, then the Deploy prompt.
- **ml-service down** (the pipeline falls back to the base scorer and heuristic selection):
  - `kubectl -n ml scale deploy/ml-service --replicas=0`, then push; builds show `source: base/heuristic`.
  - Scale back to 1 afterwards.

### Settlement canary by hand
`ci/scripts/settlement_canary.sh <IMAGE> <BUILD> <RUNS> [SHA]` (from the repo root on the VM, with
`PY=/opt/settlesafe-ci/venv/bin/python`).
- It takes the ConfigMap lock `settlement-canary-lock`: one canary at a time.
- A lock older than 900 s is broken.
- It always returns bucket 0 to stable on exit.

To check that bucket 0 was settled exactly once:

```sql
-- live duplicate payouts (must be 0)
select count(*) from (select idempotency_key from payouts where status<>'voided' group by 1 having count(*)>1) d;
-- bucket-0 SUCCESS transactions before a scope end still unsettled (must be 0 a minute after the run)
select count(*) from transactions t join merchants m using (merchant_id)
 where m.bucket=0 and t.status='SUCCESS' and t.settled_batch_id is null and t.created_at < '<scope_end>';
```

Resolve a held batch: `ci/scripts/resolve_gate.sh <JUDGE_IMAGE> <BATCH_ID> approve|reject <BUILD>`.

### Experiments (B7)
- **Faults:** on the VM in `/opt/settlesafe`, run
  `PY=/opt/settlesafe-ci/venv/bin/python ci/scripts/fault_experiment.sh 3 skip-half rounding-drift timezone-slip dup-on-retry open-window`.
  - Corpus mutants work as names too: `… 1 mut-0011 mut-0033`.
  - Results go to `reports/fault_experiment.jsonl`.
- **Collect:** `python -m ci.scripts.collect_results --out-dir docs/results`.

### Known failure modes
| Symptom | Cause | Fix |
|---|---|---|
| API canary fails `requests` with 0 canary and 0 stable | Filebeat down (OOMKilled), no logs in ES | `kubectl -n observability get pods`. Keep `add_kubernetes_metadata` a *global* processor: per-input copies multiply with the number of log files and OOM. Many finished Job pods can be removed with `kubectl -n settlesafe delete pod --field-selector=status.phase==Succeeded`. |
| API canary p95 fails with unchanged code | CPU contention on the node, or the canary gets no real traffic | Check per-path latency by `track` in ES. The generator must not use keep-alive (`GEN_KEEPALIVE=0`). |
| Builds keep scoring high | the diff since the last *successful* build is large | Expected after a failure. Get one green build. |
| `needs_approval` on a clean build | the canary settled a catch-up window | Fixed: the baseline judges each window. If it recurs, check `per_window` in `gate_results.checks`. |
| Pods stuck in Init | Vault sealed | `--tags unseal` |
| `docker build` / pip hangs on the VM | PQ TLS ClientHello to PyPI | the Dockerfiles use classic curves for pip |

---

## How to continue
1. Read CLAUDE.md, then this file top to bottom. PLAN.md §1/§3 are locked.
2. Check the live status above against the VM (`ssh ss`). Finish anything listed as in flight.
3. Continue with section 6 of the context (What is left). B7 is never skipped.
