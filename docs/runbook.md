# SettleSafe runbook

All commands run on the VM (`ssh ss`) unless marked **Mac**.

## Access (Mac)
```
ssh -f -N ss          # tunnels: 8000 → API dashboard, 5601 → Kibana, 8200 → Vault UI, 9200 → Elasticsearch
open http://localhost:8000        # SettleSafe dashboard
open http://localhost:5601        # Kibana → Dashboards → "SettleSafe 1 · App activity", "SettleSafe 2 · Settlement health"
open http://172.198.49.227:8080   # Jenkins (admin password: ansible/secrets.yml → jenkins_admin_password)
```

## After a VM restart
Vault runs in dev mode (in memory), so its data is gone after a restart. Re-seed it from the Mac, then restart the pods that wait on it:
```
ansible-playbook -i ansible/inventory.ini ansible/site.yml --tags vault          # Mac
kubectl -n settlesafe rollout restart statefulset/postgres deploy/payments-api
```
The dev root token and Jenkins AppRole ids are fixed (kept in `ansible/.secrets/` on the Mac), so Jenkins keeps working without a reconfigure.

## HPA spike (E4 / demo scene 4)
```
cd /opt/settlesafe
IMAGE=$(kubectl -n settlesafe get deploy txn-generator -o jsonpath='{..image}') RATE=400 DURATION=240 NAME=spike-$(date +%H%M) \
  envsubst '$IMAGE $RATE $DURATION $NAME' < deploy/k8s/jobs/load-spike.yaml | kubectl apply -f -
watch -n5 kubectl -n settlesafe get hpa,pods -l app=payments-api
```
Expected (measured 2026-12-13): 2 → 4 replicas after ~30 s, 6 after ~45 s, 0 non-2xx / connection errors. Throughput tops out around
180–240 rps on the shared 4-vCPU node (p95 2–4 s at saturation); the generator then counts `dropped` sends (offered load above
capacity) instead of queueing them. Scale-down to 2 follows ~60 s after the spike ends (HPA stabilisation window).
Kibana: "Requests by pod" shows the new pods taking traffic.

## Pipeline
- Push to `main` → GitHub webhook → Jenkins `settlesafe-main` (fallback: SCM polling every 5 min).
- A new Pipeline job polls nothing until its first build has checked out the repo: after (re)creating the job, run it once by hand.
- Build/push credentials come from Vault (`secret/ci/dockerhub`, AppRole `jenkins`); Jenkins stores only the AppRole.

## Known one-off error windows in Kibana
- 2026-12-13 17:21Z: generator started before the API (fixed: generator waits for `/health`).
- 2026-12-13 17:38–17:39Z: switch to Vault-injected credentials restarted PostgreSQL; both API pods failed readiness while the DB was down.
