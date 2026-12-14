# SettleSafe: Smart CI/CD That Catches Silent Payment Failures

SettleSafe is a UPI-style payment-settlement service, shipped by a Jenkins pipeline with two release controls:

- **Risk-adaptive delivery.**
  - An explainable ML commit-risk model plus payment-specific guardrails puts each commit into a low, medium or high tier.
  - The tier decides how many tests run, how carefully the change rolls out, and whether a human must approve.
- **Reconciliation-aware settlement canary.**
  - New code settles 10% of merchants, and those payouts are held.
  - The trusted stable version re-checks the work: an independent recompute, a shadow diff and a volume baseline.
  - If the money doesn't reconcile, the payouts are voided and the release is rolled back, even when Kubernetes reports the job as Completed.

**Stack:**

| Area | Tools |
|---|---|
| App | FastAPI, PostgreSQL 16 |
| Delivery | k3s, Jenkins, Docker Hub |
| Operations | Ansible roles, HashiCorp Vault, HPA, ELK (Filebeat → Logstash → Elasticsearch → Kibana) |
| ML | scikit-learn |

**Results** (all from experiments on the project VM; details in [docs/results.md](docs/results.md)):
- **Silent faults:** 15/15 faulty releases stopped (5 faults × 3 runs), though every one passed all tests and its
  Kubernetes Job reported Completed. 8/8 clean releases released (0 false rollbacks). No merchant was settled twice.
- **Commit risk:** AUC 0.80 on 106k ApacheJIT commits. Flagging 20% of commits catches 52% of buggy ones.
- **Test selection:** a failing test is found within the first 10% of tests for 83% of breaking changes (random: 51%).
- **Operations:**
  - HPA 2 → 6 pods with 0 errors in 127,847 requests.
  - 26 deploys and 12,699 probes during rollouts, all with 0 errors.

**Docs:**
- Report: [docs/report.md](docs/report.md)
- Results: [docs/results.md](docs/results.md)
- Runbook: [docs/runbook.md](docs/runbook.md)
- Demo script: [docs/demo-script.md](docs/demo-script.md)
- Design and build plan: [docs/PLAN.md](docs/PLAN.md)
- Build log: [docs/PROGRESS.md](docs/PROGRESS.md)

**Team goldbergs (CSE 816):**
- Nirbhay Sharma (IMT2023103)
- Aaryan Antala (IMT2023548)
