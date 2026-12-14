# SettleSafe demo script (Google Meet, ~14 min)

Presenter shares **one window**:
- Chrome tabs: dashboard `localhost:8000`, Jenkins, Kibana dashboards 1–4.
- A terminal (font 16+) running `kubectl -n settlesafe get pods,jobs -w`.

The teammate keeps a tunnel open as backup presenter. Approvals in the demo are the presenter's (click them live).

## Pre-flight (30 min before)
1. VM up.
   - `ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags unseal`
   - `kubectl get pods -A` all Running.
2. Generator running ≥ 20 min. Dashboard 1 shows steady traffic and 0 errors.
3. Kibana: last 30 min, auto-refresh 10 s. Jenkins `settlesafe-main` last build green.
4. Prepare the branches locally so each scene is one push:
   - `demo/banner` (banner text change)
   - `faults/skip-half` and `faults/timezone-slip` (already on origin)
5. Fallback clips ready (one per scene). Play one if a scene stalls > 60 s.

## Scenes
| # | Scene | Do | Say / show |
|---|---|---|---|
| 1 | IaC (1 min) | `ansible-playbook … site.yml` second run | roles common/docker/k3s/elk/vault/jenkins/app_deploy; `changed=0`; Vault is standalone and unsealed from the Mac |
| 2 | Low-risk change (2 min) | push the banner change | Jenkins: risk **low** + 3 reasons, tests X/Y (source ml-service), image on Docker Hub, rolling update; refresh dashboard: new banner, build #, 0 generator errors |
| 3 | Secrets (1 min) | Jenkinsfile `withVault`; `kubectl exec … cat /vault/secrets/db` (masked) | no secrets in git; API pod's DB user is a **dynamic** `v-kubernet-…` role valid 1 h (`select rolname, rolvaliduntil from pg_roles`) |
| 4 | Scaling (1 min) | on the VM in `/opt/settlesafe`: `IMAGE=$(kubectl -n settlesafe get deploy txn-generator -o jsonpath='{..image}') RATE=400 DURATION=300 NAME=demo envsubst '$IMAGE $RATE $DURATION $NAME' < deploy/k8s/jobs/load-spike.yaml \| kubectl apply -f -` | `kubectl -n settlesafe get hpa -w`: 2 → 6 within ~30 s, 0 generator errors (E4) |
| 5 | The silent bug (3 min) | merge `faults/skip-half` | tier ≥ medium; **all tests pass**; canary Job **Completed** in the terminal; gate FAIL [count, amount, checksum, recon, shadow]; payouts voided; bucket 0 re-settled by stable; Jenkins red with the reason; dashboard 2 |
| 6 | What self-checks can't see (2 min) | merge `faults/timezone-slip` | the candidate settles **0 of 0**, so self-checks pass; the shadow diff + volume baseline (judged by the *stable* image) catch it |
| 7 | Recovery (1 min) | revert the fault | canary PASS → payouts released |
| 8 | Models (2 min) | Kibana dashboard 4; Jenkins `settlesafe-ml` #2/#3 | test-failure model promoted (APFD 0.947 > 0.924), a weaker candidate refused; two-stage risk can only raise risk; corrupt-model drill → fallback high, still ships |
| 9 | Results (1 min) | `docs/results.md` table | E1 (faults caught by layer, 0 false rollbacks), E2 AUC, E6/E7 |

### While waiting for windows (talking points)
- Why a batch job that "Completed" can still be wrong: Kubernetes judges the process, not the money.
- Why the judge is the *stable* image: the new code must not grade its own homework.
- Exactly-once: idempotency keys + the voided-aware unique index; SQL check shows 0 duplicates and bucket 0 settled once.
- Fallback-first: ML down → base scorer/heuristic; base down → tier high + full suite. Slower, never less safe.

## Reset after the demo
Revert fault merges on `main`. `kubectl -n settlesafe patch configmap settlement-tracks -p '{"data":{"stable_buckets":"0-9"}}'`.
Optionally truncate and reseed (see runbook).
