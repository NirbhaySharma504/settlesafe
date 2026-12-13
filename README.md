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

**Docs:**
- Design and build plan: [docs/PLAN.md](docs/PLAN.md)
- Status: [docs/PROGRESS.md](docs/PROGRESS.md)
- Coming in B7:
  - results: [docs/results.md](docs/results.md)
  - report: [docs/report.md](docs/report.md)
  - runbook: [docs/runbook.md](docs/runbook.md)

**Team goldbergs (CSE 816):**
- Nirbhay Sharma (IMT2023103)
- Aaryan Antala (IMT2023548)
