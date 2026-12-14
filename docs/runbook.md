# SettleSafe runbook

Operational how-to for the single Azure VM (`ssh ss`). Secrets are never written here: they live in Vault or in the
gitignored `ansible/secrets.yml` and `ansible/.secrets/` on the Mac.

## Access
| What | How |
|---|---|
| Shell | `ssh ss` (one-off commands while a tunnel is open: `ssh -o ClearAllForwardings=yes ss '…'`) |
| API / dashboard | tunnel `localhost:8000` → NodePort 30080 |
| Kibana / ES | tunnel `localhost:5601` / `localhost:9200` |
| Vault UI | tunnel `localhost:8200` → NodePort 30820 (root token: `ansible/.secrets/vault-init.json` on the Mac) |
| Jenkins | `http://<VM IP>:8080`, user `admin`; password: `sudo grep ^JENKINS_ADMIN_PASSWORD= /etc/default/jenkins-casc` |
| ml-service | `curl localhost:30090/model-info` on the VM |

## After the VM (or the Vault pod) restarts
1. Wait for k3s: `kubectl get pods -A` until postgres, payments-api and vault-0 are Running (vault-0 is 0/1 while sealed).
2. Unseal Vault from the Mac: `ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags unseal`.
   - Dev-mode fallback (`vault_mode: dev`): use `--tags vault` instead, which re-creates everything in memory.
3. Pods stuck in `Init` (Vault agent) recover on their own once Vault is unsealed. Otherwise:
   `kubectl -n settlesafe rollout restart deploy/payments-api deploy/txn-generator`.
4. ELK runs under Docker Compose with restart policies: `docker ps` should show elasticsearch, logstash and kibana.

## Re-provision / verify idempotency
`ansible-playbook -i ansible/inventory.ini ansible/site.yml` twice; the second run should report `changed=0`.
Roles can be run alone with `--tags common,docker,k3s,elk,vault,unseal,jenkins,app_deploy`.
- `elk` imports the dashboards from the VM's checkout, which `common` updates. After a dashboard change, run
  `--tags common,elk`.
- Logstash reads its pipeline from the same checkout with automatic reload, so `--tags common` alone applies a
  pipeline change.
- `jenkins` restarts Jenkins.
  - Wait for an idle pipeline first.
  - If a job-dsl job does not appear afterwards, POST `/reload` (Manage Jenkins → Reload Configuration from Disk).
  - A brand-new parameterised job needs one plain `/build` before `buildWithParameters` works.

## Jenkins jobs
| Job | Trigger | What it does |
|---|---|---|
| `settlesafe-main` | GitHub webhook, poll H/5 | risk → test plan → lint → tests → image → migrate → (approve) → settlement canary → API rollout → promote |
| `settlesafe-ml` | manual | retrain test-failure model on the corpus → promote only if better (`FORCE_REFUSE_DRILL` shows a refusal) |
| `settlesafe-nightly` | cron `H 1 * * *` | full suite on main; "misses" = failures the last adaptive plan did not select |
| `settlesafe-mutation` | manual (~1 h) | regenerate the mutation corpus |

### Approvals
- **High tier:** `input` "Deploy?", 15-minute timeout, fails closed.
- **Settlement gate `needs_approval`:** the volume baseline flagged it; reject or timeout voids the held payouts.

Approve only when every *blocking* money check has passed and the flag is explained. Approving through the API needs a
crumb:

```bash
# on the VM
P=$(sudo grep ^JENKINS_ADMIN_PASSWORD= /etc/default/jenkins-casc | cut -d= -f2-); J=http://127.0.0.1:8080
CJ=$(mktemp); C=$(curl -s -c $CJ -u "admin:$P" "$J/crumbIssuer/api/json" | jq -r '.crumbRequestField+":"+.crumb')
ID=$(curl -s -u "admin:$P" "$J/job/settlesafe-main/<N>/wfapi/pendingInputActions" | jq -r '.[0].id')
curl -b $CJ -u "admin:$P" -H "$C" -X POST "$J/job/settlesafe-main/<N>/input/$ID/proceedEmpty"
```

### Flaky tests and infrastructure retries
- **Flaky:** a test that fails and then passes on its automatic rerun passes the build and is logged in `ci-tests`
  with `flaky: true`. Tests flaky in > 5% of their last 30 runs (at least twice), plus anything listed in
  `ci/quarantine.yml`, are quarantined: left out of the blocking Test stage and run in the non-blocking
  "Quarantined tests" stage. Safety tests are never quarantined. `tests/flaky_seed/` holds 3 deliberately
  timing-dependent tests (flaky only when `FLAKY_SEED=1`, which the main pipeline sets).
- **Infrastructure:** every pipeline shell step that touches the network or Docker (deps, lint, CI DB, tests, image
  build, push) runs through `infraRetry`. On failure, `ci/scripts/triage.py` labels the log `infra` (retried once
  after 15 s), `test` or `code`. The label is recorded as `failure_class`; retries as `infra_retries`.

### Drills
- **Infrastructure failure** (triage labels it infra and retries it):
  - Build with Parameters, tick `INJECT_INFRA_FAULT`. The first Docker Hub push fails with a TLS timeout; the log
    shows `triage: infra` and the retry; the build goes green with `infra_retries: 1`.
- **Corrupt risk model** (falls back to tier high and still ships):
  - Build with Parameters, `RISK_MODEL=/var/lib/jenkins/settlesafe-history/corrupt-model.joblib`.
  - Expect fallback high, the full suite, then the Deploy prompt.
- **ml-service down** (the pipeline falls back to the base scorer and heuristic selection):
  - `kubectl -n ml scale deploy/ml-service --replicas=0`, then push; builds show `source: base/heuristic`.
  - Scale back to 1 afterwards.

## Settlement canary by hand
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

## Experiments (B7)
- **Faults:** on the VM in `/opt/settlesafe`, run
  `PY=/opt/settlesafe-ci/venv/bin/python ci/scripts/fault_experiment.sh 3 skip-half rounding-drift timezone-slip dup-on-retry open-window`.
  - Corpus mutants work as names too: `… 1 mut-0011 mut-0033`.
  - Results go to `reports/fault_experiment.jsonl`.
- **Collect:** `python -m ci.scripts.collect_results --out-dir docs/results`.

## Known failure modes
| Symptom | Cause | Fix |
|---|---|---|
| API canary fails `requests` with 0 canary and 0 stable | Filebeat down (OOMKilled), no logs in ES | `kubectl -n observability get pods`. Keep `add_kubernetes_metadata` a *global* processor: per-input copies multiply with the number of log files and OOM. Many finished Job pods can be removed with `kubectl -n settlesafe delete pod --field-selector=status.phase==Succeeded`. |
| API canary p95 fails with unchanged code | CPU contention on the node, or the canary gets no real traffic | Check per-path latency by `track` in ES. The generator must not use keep-alive (`GEN_KEEPALIVE=0`). |
| Builds keep scoring high | the diff since the last *successful* build is large | Expected after a failure. Get one green build. |
| `needs_approval` on a clean build | the canary settled a catch-up window | Fixed: the baseline judges each window. If it recurs, check `per_window` in `gate_results.checks`. |
| Pods stuck in Init | Vault sealed | `--tags unseal` |
| `docker build` / pip hangs on the VM | PQ TLS ClientHello to PyPI | the Dockerfiles use classic curves for pip |
