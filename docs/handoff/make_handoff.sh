#!/usr/bin/env bash
# Build docs/handoff/HANDOFF-<N>.md (N = 50 | 80 | 95): a standalone handoff for another AI. It concatenates the
# maintained context (CONTEXT.md), a live status snapshot from the VM (no secrets), the full PROGRESS log, the
# results so far and the runbook. Usage: docs/handoff/make_handoff.sh 50 "<one-line note on what is in flight>"
set -euo pipefail
cd "$(dirname "$0")/../.."
N=${1:?50|80|95}; NOTE=${2:-}
OUT=docs/handoff/HANDOFF-$N.md
live=$(ssh -o ClearAllForwardings=yes -o ConnectTimeout=10 ss 'bash -s' <<'REMOTE' 2>/dev/null || echo "(VM unreachable)"
echo "VM time: $(date)"; uptime
kubectl get deploy,sts,ds,cronjob,hpa -A --no-headers 2>/dev/null | awk '{print $1, $2, $3, $4}'
echo "non-Running pods (excluding finished Jobs):"; kubectl get pods -A --no-headers | grep -vE "Running|Completed|Error" || echo none
echo "Vault sealed: $(curl -s localhost:30820/v1/sys/seal-status | jq -r .sealed)"
echo "ml-service: $(curl -s localhost:30090/model-info | jq -c '{testsel:.testsel.version, risk:.risk.version, project:.risk.project.version}')"
P=$(sudo grep ^JENKINS_ADMIN_PASSWORD= /etc/default/jenkins-casc | cut -d= -f2-)
for j in settlesafe-main settlesafe-ml settlesafe-nightly; do
  curl -s -u "admin:$P" "http://127.0.0.1:8080/job/$j/api/json?tree=builds%5Bnumber,result,description%5D%7B0,4%7D" \
    | jq -r --arg j "$j" '.builds[] | "\($j) #\(.number) \(.result // "RUNNING") \((.description // "") | gsub("<[^>]*>"; " ") | .[0:140])"'
done
echo "E1 log tail:"; tail -3 /opt/settlesafe/reports/e1-run.out 2>/dev/null | cut -c1-200
echo "fault_experiment.jsonl rows: $(wc -l < /opt/settlesafe/reports/fault_experiment.jsonl)"
REMOTE
)
{
  echo "# HANDOFF-$N: SettleSafe (written at the ${N}% mark of the 5-hour usage window)"
  echo
  echo "Generated $(date '+%Y-%m-%d %H:%M %Z') from commit $(git rev-parse --short HEAD). Standalone: read all of it."
  echo "Contains no secrets (locations only). Conventions: commit + push after every task, **no Co-Authored-By /"
  echo "Claude attribution lines**, check \`git diff --cached | grep -iE \"password|token|secret\"\` before committing."
  [ -n "$NOTE" ] && { echo; echo "**In flight right now:** $NOTE"; }
  echo; echo "---"; echo
  cat docs/handoff/CONTEXT.md
  echo; echo "---"; echo; echo "## Live status snapshot (VM)"; echo; echo '```'; echo "$live"; echo '```'
  echo; echo "---"; echo; echo "## docs/PROGRESS.md (verbatim)"; echo
  sed 's/^#/##/' docs/PROGRESS.md
  echo; echo "---"; echo; echo "## docs/results.md (verbatim)"; echo
  sed 's/^#/##/' docs/results.md
  echo; echo "---"; echo; echo "## docs/runbook.md (verbatim)"; echo
  sed 's/^#/##/' docs/runbook.md
  echo; echo "---"; echo
  echo "## How to continue"
  echo "1. Read CLAUDE.md, then this file top to bottom. PLAN.md §1/§3 are locked."
  echo "2. Check the live status above against the VM (\`ssh ss\`). Finish anything listed as in flight."
  echo "3. Continue with section 6 of the context (What is left). B7 is never skipped."
} > "$OUT"
grep -qiE "BEGIN (RSA|OPENSSH)|hvs\.|s\.[A-Za-z0-9]{24}|dckr_pat_" "$OUT" && { echo "secret-like string in $OUT; aborting" >&2; rm -f "$OUT"; exit 1; }
wc -l "$OUT"
