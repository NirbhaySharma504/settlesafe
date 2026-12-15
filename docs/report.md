# SettleSafe: Smart CI/CD That Catches Silent Payment Failures

CSE 816 (Software Production Engineering), final project. Team goldbergs: Nirbhay Sharma, Aaryan Antala.
Repository: https://github.com/AaryanAntala/SettleSafe. Numbers come from `docs/results.md`; how to operate it is in
`docs/runbook.md`.

## 1. Problem
Payment platforms settle money in batch jobs: collect a window's successful transactions, net the fee, write one
payout per merchant. When new code gets this wrong, nothing crashes. The job exits 0, Kubernetes reports the Job
**Completed**, error rates and latency stay flat. A conventional canary, which judges a release by errors and latency,
promotes it, and merchants are paid the wrong amount.

SettleSafe is a UPI-style payments and settlement service whose delivery pipeline judges releases by **whether the
money reconciles**. It also uses ML to decide how much each change is tested and how carefully it ships.

## 2. The service
- **payments-api** (FastAPI, psycopg 3, raw SQL): `POST /payments`, a dashboard (build banner, recent payments, settlement
  batches, gate verdicts, held money), `/health`, `/version`. 2–6 replicas behind an HPA (CPU 60%).
- **txn-generator**: steady synthetic UPI traffic (20 tps; 400 tps for the load test).
- **Settlement job** (CronJob every 2 min): keyset-paginated, groups by (merchant, window), fee `ceil(gross·5/1000)`,
  integer paise only. Payouts are idempotent: `idempotency_key = sha256(merchant|window)` with a unique index that
  ignores voided rows. Each run records expected vs processed counts, amounts and a sha256 checksum.
- **Recon job**: an independent implementation (it may not import the settlement code or its money/window helpers)
  recomputes every payout and checks `gross = fee + net`.
- **PostgreSQL 16** StatefulSet; merchants are in 10 buckets of 5.

## 3. Platform and pipeline (rubric: working pipeline)
One Azure VM (D4as_v4, Ubuntu 24.04) runs k3s, Jenkins, ELK (Compose) and Vault. The Macs are thin clients.

How each item in the course guidelines is met:

| Guideline | Where |
|---|---|
| Git + GitHub | public repo, faults on `faults/*` branches |
| Jenkins, GitHub hook trigger for GITScm polling, pipelines | `settlesafe-main` (webhook), `-ml`, `-nightly`, `-mutation`; JCasC + job-dsl |
| Docker + Docker Compose | one app image per build on Docker Hub. Compose runs ELK (`deploy/elk/`), a fresh Postgres for every CI test run (`deploy/docker-compose.ci.yml`) and the local stack (`deploy/docker-compose.yml`) |
| Ansible playbooks, modular roles | `ansible/site.yml`, 7 roles |
| Kubernetes + HPA | k3s; `payments-api` HPA 2–6 (E4) |
| ELK + Kibana | Filebeat → Logstash → ES → 4 Kibana dashboards |
| Vault | dynamic DB users, KV, AppRole for Jenkins |
| Live patching (no downtime) | rolling updates + API canary; 0 errors across 26 deploys (E5) |
| Domain | Finance: integer paise, idempotent payouts, reconciliation, held money |

- **Ansible** (`ansible/site.yml`): roles `common, docker, k3s, elk, vault, jenkins, app_deploy`, all idempotent (a re-run
  reports `changed=0`) and tagged.
- **Jenkins** (JCasC + job-dsl, `ci/Jenkinsfile`), triggered by the GitHub webhook:
  1. change features → risk tier → test plan
  2. ruff → pytest (xdist, per-worker databases, one automatic rerun, JUnit shipped to ES) → quarantined flaky tests
     in a separate non-blocking stage
  3. Docker build → push `hades504/settlesafe:<build>-<sha7>` (Docker Hub credentials from Vault via AppRole)
  4. schema migration Job
  5. high-risk approval
  6. settlement canary
  7. API canary / rolling update (zero downtime: maxUnavailable 0, readiness probes, a prober counts errors)
  8. promote the batch images
  9. `ci.build` / `ci.deploy` events

  Every step that touches the network or Docker (dependencies, CI database, tests, image build, push) fails through a
  triage step: infrastructure failures are retried once, test and code failures stop the build (§5).
- **Logs**: JSON lines → Filebeat DaemonSet → Logstash → Elasticsearch → Kibana. There are four dashboards: app activity,
  settlement health, CI & deployments, models.
- **Vault** (standalone, file storage on a PVC, unsealed from the operator's machine with `--tags unseal`):
  - Kubernetes auth and an agent injector.
  - KV for the batch jobs.
  - **Dynamic Postgres users** for the API and API canary (role `settlesafe-app`, TTL 1 h). Each pod connects as its
    own short-lived `v-kubernet-…` role, re-read on every new pool connection.
  - AppRole for Jenkins.
  - No secret is in git.

## 4. Innovation 1: the reconciliation-aware settlement canary
New settlement code first settles only **bucket 0** (10% of merchants), and its payouts are **held** (`pending`).

The canary takes 5 steps:
1. The **stable** image runs a dry-run shadow settlement of the same scope.
2. The candidate runs for real, then recon runs.
3. A **gate**, also run by the stable image, checks the results. The new code never grades itself.
4. The gate's checks:

   | Check | Rule | Effect |
   |---|---|---|
   | self-checks | processed vs expected count, amount, checksum; no duplicate payouts | blocking |
   | independent recompute | recon passed | blocking |
   | shadow diff | candidate payouts equal stable's per (merchant, window) | blocking |
   | volume baseline | each settled window's count within median ± max(4·MAD, 20%) of the last 30 windows | needs a human |

5. The outcome:
   - **Pass** releases the payouts.
   - **Fail** voids them, frees the transactions and has the stable image re-settle bucket 0.
   - **needs_approval** holds them for a Jenkins input.

   In every case bucket 0 is settled exactly once, which SQL checks confirm.

The ML risk tier decides the canary length: high-risk changes need two consecutive clean windows.

An **API canary** (one pod of the new version behind the same Service) is judged on version-split request logs in
Elasticsearch:
- canary 5xx no more than stable + 1 percentage point;
- p95 no more than 1.5 × stable + 50 ms, using a persistent-breach rule over 15 s buckets so one CPU stall is not a
  regression;
- a minimum request count, failing closed.

## 5. Innovation 2: ML inside the pipeline
- **Commit risk.**
  - Calibrated logistic regression on 106,674 ApacheJIT commits (Kamei features; time-ordered split; AUC 0.80).
  - A second stage trained on the project's own mutation corpus (AUC 0.87 on held-out files), served as max(JIT, project)
    so it can only raise risk.
  - Payment guardrails also only raise the tier: money-path code or the schema → at least medium; both → high.
  - Every build shows the score, the tier and three plain-language reasons.
- **Tier policy.**

  | Tier | Tests | Release |
  |---|---|---|
  | low | safety tests + the best tests within 30% of suite time | 1 canary window |
  | medium | within 60% of suite time | 1 canary window, 60 s API canary |
  | high | full suite | human approval, 2 canary windows, 180 s API canary |

- **Test selection.**
  - A test-failure model scores each (change, test) pair from import distance, test history and change size.
  - The safety tests always run.
  - It finds a failing test within the first 10% of tests for 83% of breaking changes (APFD 0.947).
- **Mutation corpus.**
  - 439 real commits: 289 mutants of payment code and 150 behaviour-preserving refactors.
  - Each one was run through the full suite and a payout oracle (two databases, 2,000 transactions, clean vs candidate
    settlement).
  - This is the training data for both project models and the evaluation set for the gate.
- **Serving and lifecycle.**
  - `ml-service` (namespace `ml`) serves both models.
  - The CI clients fall back to the base scorer and the import-graph heuristic if it is down. If those fail too, the
    change gets tier high and the full suite: slower, never less safe.
  - `settlesafe-ml` retrains, evaluates against the serving model and promotes only on a +0.01 gain: one promotion and
    one refusal are logged.
  - `settlesafe-nightly` runs the full suite and reports any failing test the adaptive plan skipped.
- **Flaky tests and failure triage.**
  - A test that fails and then passes on its automatic rerun passes the build and is logged as flaky in `ci-tests`.
  - A test flaky in more than 5% of its last 30 runs (at least twice), or listed in `ci/quarantine.yml`, is
    quarantined: it leaves the blocking test stage and runs in a non-blocking stage whose results are still logged.
    Safety tests are never quarantined.
  - Three deliberately timing-dependent tests (`tests/flaky_seed/`) seed the detector for evaluation.
  - A failed step's log is labelled `infra` (registry timeouts, Docker or cluster unreachable, OOM, disk full), `test`
    or `code`. Infrastructure failures are retried once; the label and retry count are recorded on the build.
    A build parameter injects a Docker Hub timeout to demonstrate the retry.

## 6. Results (summary; details in `docs/results.md`)
- **E1 silent faults (23 real canary runs).**
  - 5 faults × 3 runs: every fault passes all tests, and Kubernetes reported every canary Job Complete.
  - Result: **15/15 stopped** and voided. The 8 clean runs all passed (**0 false rollbacks**). Bucket 0 was settled
    exactly once in every run, with 0 duplicate payouts.
  - The shadow diff caught 15/15, recon 9/15, the self-checks 6/15.
  - timezone-slip and open-window settle a self-consistent wrong scope. Only the stable-run shadow diff and the volume
    baseline catch them, which is why the gate is layered.
- **E2 risk model:** AUC 0.801 (LR) vs 0.5 random; flagging 20% of commits catches 52% of buggy ones.
- **E6 test selection:** APFD 0.947 vs 0.782 random. A failing test is reached within 10% of tests for 83% of breaking
  changes vs 51% for random order.
- **E7 silent mutants:**
  - 8 of 289 mutants are silent: tests pass, but the payout oracle shows wrong payouts.
  - The 3 that run to completion were all caught by the money gate.
  - The experiment also exposed a real gap: a candidate that settled correctly but exited 1 passed the money checks.
    It is fixed: a failed candidate Job now always stops the release.
- **E3 adaptive testing:**
  - Most of tonight's builds touched shared code, so the policy forced the full suite.
  - The 8 selected plans ran 25–97% of the tests (mean 81%); the two model-driven plans ran 85%.
  - The nightly full run found 0 failing tests that a plan had skipped.
- **E4 scaling:**
  - Under 400 req/s the HPA went from 2 to 6 replicas within 31 s and back to 2 after the load.
  - p95 fell 17% and there were 0 errors in 127,847 requests.
  - Throughput is capped by the single 4-vCPU node: 272 vs 256 req/s.
- **E5 zero downtime:** 26 deploys, 12,699 probes during rollouts, **0 errors**.
- **Flaky quarantine and triage:** verified in the local suite (the three seeded tests fail once and pass on rerun
  under `-n 4`; quarantine exclude/only selection; triage labels), with 19 unit tests. Pipeline-level numbers
  (seeded tests detected and quarantined, an injected infrastructure failure retried) are not part of the measured
  experiments E1–E7; the mechanism is shown live in the demo (§5).

## 7. Engineering notes and deviations
Each deviation was found in testing and fixed with a test:
- **Volume baseline:** it originally judged a catch-up batch spanning two windows as one window; it now judges each
  window.
- **Load-generator traffic:** HTTP keep-alive pinned the traffic to old pods, so the API canary saw almost no traffic.
  The generator now opens a new connection per payment, and the API warms its connection pool before it reports ready.
- **Filebeat:** it was OOM-killed under load, leaving the API canary with zero data; its limits and queue were retuned.
  The canary failed closed in the meantime.
- **VM size:** D4as_v4 instead of v5 (regional capacity).

## 8. Limitations and future work
- Single node: Elasticsearch and Jenkins share 4 vCPU with the app, so latency checks are noisy and use a
  persistent-breach rule.
- The project risk model is trained on synthetic mutants, whose diff shape correlates with the label. It is therefore
  only allowed to raise risk; real deploy outcomes should replace it as they accumulate.
- Elasticsearch runs without security and is reachable only through an SSH tunnel.
- Flaky detection and failure triage are rule-based (flip rate; log patterns), not learned models: the project has too
  few real flaky tests and infrastructure failures to train on. The labelled history in `ci-tests` and `ci-builds` is
  the training data a model would use later.
- Next steps: multi-node k3s; Vault auto-unseal; a gate on reconciliation with the bank's (simulated) settlement file.
