# Course form text (PLAN §10; only features that landed)

**Title:** SettleSafe: Smart CI/CD That Catches Silent Payment Failures

**Description:**
1. **The service and its delivery.**
   - A UPI-style settlement service: FastAPI, PostgreSQL and Kubernetes batch jobs, with integer-paise money and idempotent payouts.
   - Every push goes through a Jenkins pipeline: GitHub webhook → tests → Docker Hub → Kubernetes, with zero-downtime updates.
   - Ansible roles provision the VM. HashiCorp Vault (standalone, Kubernetes auth, AppRole) injects secrets, including short-lived dynamic Postgres users for the API. HPA autoscales the API, and ELK/Kibana carries the logs.
2. **ML inside the pipeline.**
   - An explainable commit-risk model, pre-trained on 106k ApacheJIT commits (AUC 0.80) and refined on a 439-commit mutation corpus, combines with payment-specific guardrails to set each release's tier.
   - The tier decides how many tests run, how long the canaries are, and whether a human approves.
   - A test-failure model ranks the tests: it finds a failing test within the first 10% of tests for 83% of breaking changes.
   - Flaky tests (fail, then pass on rerun) are detected from their flip rate over recent runs and quarantined to a non-blocking stage, so they no longer block builds. Failed steps are triaged from their logs, and infrastructure failures (registry timeouts, Docker or cluster errors) are retried automatically before images are pushed to Docker Hub.
   - Both models are served by an ml-service with automatic fallbacks, and a new model is promoted only when it beats the current one.
3. **A reconciliation-aware settlement canary.**
   - New code settles 10% of merchants with payouts held. The trusted stable version then checks that work with self-checks, an independent recompute, a shadow diff and a volume baseline.
   - Releases whose money does not reconcile are voided and rolled back automatically, even when Kubernetes reports the job as Completed.
   - An API canary compares the new version with stable using version-split Elasticsearch data.

**Uniqueness:**
- Standard canaries judge a release by errors and latency, so a batch job that exits successfully after settling the wrong amount looks healthy.
- SettleSafe holds the money and has the stable version re-check the new version's work. Releases that don't reconcile are rolled back.
- It caught every injected silent fault, and every silent mutant that completed normally, though all of them passed the test suite.
- Its ML adapts how much each commit is tested and how carefully it ships, and is evaluated against hundreds of generated faulty commits.
