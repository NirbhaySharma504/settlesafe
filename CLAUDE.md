# SettleSafe — instructions for every Claude session

You are the **implementer**. The design is finished and locked in `docs/PLAN.md` (written in a high-effort planning session). Your job is to build it faithfully, quickly and with tests, not to redesign it.

## Start of every session (do this first, every time)
1. Read `docs/PROGRESS.md`: the current block, the next unchecked task, the clock checkpoints, and any logged deviations.
2. Read the parts of `docs/PLAN.md` that the task needs. Section numbers are given in each task (e.g. §4.3).
3. Check the time against the checkpoints in `PROGRESS.md`. If a checkpoint has passed, apply its rule before doing anything else.
4. Do the next unchecked task in the **current block only**.

## Hard rules
1. **Never change PLAN.md §1 (locked decisions) or §3 (contracts).** That covers names, env vars, schema, log fields, ports and the tier policy. If something is truly impossible, use the fallback listed in the plan, and log the deviation and the reason under "Deviations" in `PROGRESS.md`.
2. **Order:**
   - CORE blocks B0–B7 run in strict order.
   - DEPTH items (D1–D7) start only after Gate 4 is green.
   - B7 (evaluation, report, recording) is never skipped.
3. **Fallback-first.** Every DEPTH upgrade keeps its CORE base as an automatic fallback. Never delete a working base. Any ML failure → base; if the base fails too → tier `high` + full suite.
4. **Money:**
   - Integer paise (`BIGINT`/`int`) everywhere. No floats in money paths, except inside `faults/*` branches.
   - Fee = `ceil(gross*5/1000)` per (merchant, window).
5. **Independence:**
   - `app/recon_job/` must NOT import `app.settlement_job`, `app.common.money` or `app.common.windows`. It has its own fee and window logic.
   - The judge Jobs (shadow, recon, gate) always run the **stable** image, never the candidate.
6. **Secrets:**
   - No secrets in git, ever.
   - Real values live in `ansible/secrets.yml` and `ansible/.secrets/` (both gitignored) or in Vault.
   - Run `git diff --cached | grep -iE "password|token|secret"` before each commit.
7. **Faults** live only on `faults/*` branches and must pass the full test suite. If a test catches a fault, make the fault subtler. Never weaken a test.
8. **Tests:**
   - Every module gets unit tests.
   - DB code gets integration tests.
   - Mark invariant tests `@pytest.mark.safety`.
   - Fixtures stay under 200 rows per scope, with amounts that are multiples of 200 paise. The faults depend on this.
   - Run `make test` (and `make itest` if DB code changed) before pushing.
9. **After each task:**
   - tick it in `PROGRESS.md` with the time spent;
   - commit (small, clear message; **no `Co-Authored-By` or any Claude attribution line**, the user's explicit rule);
   - push.

   At each gate, run its check and record the result and date/time in `PROGRESS.md`.
10. **Keep it boring.** Raw SQL with psycopg 3, no ORM. FastAPI. Plain YAML manifests with `envsubst` for Job templates. No Helm charts of our own (Helm is only used to install Vault). No extra frameworks.
11. **If blocked for more than 30 minutes** on one problem: write down what's blocking you in `PROGRESS.md`, use the plan's fallback, and move on. If there's no fallback, ask the user.

## Environment facts
- **Macs are thin clients.** No Docker locally. Everything else runs on one Azure VM (`ssh ss`, see PLAN §6.3).
- **Local dev:**
  - Python 3.12 venv at `.venv` (`make venv`).
  - Local tests run against Homebrew Postgres via `TEST_DATABASE_URL` (default `postgresql://localhost/settlesafe_test`).
- **VM:** Ubuntu 24.04, k3s, Jenkins native on :8080, ELK via Compose, Vault in k3s.
- **Tunnels from the Mac:**
  - 8000 → API (NodePort 30080)
  - 5601 → Kibana
  - 8200 → Vault (30820)
  - 9200 → ES
- **Docker Hub image:** `${DOCKERHUB_USER}/settlesafe:<BUILD>-<SHA7>`. The `DOCKERHUB_USER` value is recorded in `PROGRESS.md`.

## Useful commands
```
make venv          # create .venv and install dev + ml requirements
make lint          # ruff
make test          # unit + smoke tests (no DB needed)
make itest         # integration tests (needs local Postgres)
make run-api       # run the API locally on :8000
ansible-playbook -i ansible/inventory.ini ansible/site.yml [--tags <role>]
```

## Communication
Be brief with the user:
- what you did;
- what's next;
- anything **they** must do by hand (Azure portal, GitHub settings, Docker Hub, secrets). Give exact steps for those.
