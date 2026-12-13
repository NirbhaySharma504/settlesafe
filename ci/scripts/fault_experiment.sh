#!/usr/bin/env bash
# E1 fault experiment (PLAN §8): run the settlement canary against fault images and clean controls.
#   ci/scripts/fault_experiment.sh [REPEATS] [BRANCH...]      (default: 1 x skip-half rounding-drift timezone-slip clean)
# A name like mut-0011 is a mutation-corpus candidate (E7): rebuilt from MUT_REPO's candidates/corpus files.
# Each fault branch is built into a local image and imported into k3s (no registry push). "clean" uses the image
# that is live now. After each run the script checks the money with SQL: no live duplicate payouts, and no bucket-0
# transaction of the canary scope left unsettled (i.e. bucket 0 settled exactly once). Results: reports/fault_experiment.jsonl
set -uo pipefail
cd "$(dirname "$0")/../.."
REPEATS=${1:-1}; shift || true
BRANCHES=("$@"); [ ${#BRANCHES[@]} -eq 0 ] && BRANCHES=(skip-half rounding-drift timezone-slip clean)
NS=settlesafe; OUT=reports/fault_experiment.jsonl; mkdir -p reports
TAG=${TAG:-fx$(date +%m%d%H%M)}
psql_q() { kubectl -n "$NS" exec postgres-0 -c postgres -- psql -U postgres -d settlesafe -tAc "$1"; }

image_for() {
  local b=$1
  if [ "$b" = clean ]; then kubectl -n "$NS" get cronjob settlement-stable -o jsonpath='{..containers[0].image}'; return; fi
  if [[ "$b" == mut-* || "$b" == ref-* ]]; then
    local mr=${MUT_REPO:-/opt/settlesafe-data/mutation-repo} img="settlesafe-fault:$b"
    if ! sudo k3s ctr images ls -q | grep -q "$img\$"; then
      local wt; wt=$(mktemp -u -d)
      (cd "$mr" && "${PY:-python3}" -m ml.mutation.materialize --id "$b" --dest "$wt" --repo "$mr") >/dev/null || return 1
      docker build -q -t "$img" --build-arg GIT_SHA="$b" --build-arg BUILD_NUMBER="mutant" --build-arg IMAGE_TAG="$b" "$wt" >/dev/null
      (cd "$mr" && git worktree remove --force "$wt")
      docker save "$img" | sudo k3s ctr images import - >/dev/null
    fi
    echo "$img"; return
  fi
  git fetch -q origin "faults/$b" || return 1
  local sha; sha=$(git rev-parse --short=7 "origin/faults/$b")
  local img="settlesafe-fault:$b-$sha"
  if ! sudo k3s ctr images ls -q | grep -q "settlesafe-fault:$b-$sha"; then
    local wt; wt=$(mktemp -d); git worktree add -q --detach "$wt" "origin/faults/$b"
    docker build -q -t "$img" --build-arg GIT_SHA="$sha" --build-arg BUILD_NUMBER="fault" --build-arg IMAGE_TAG="$b-$sha" "$wt" >/dev/null
    git worktree remove --force "$wt"
    docker save "$img" | sudo k3s ctr images import - >/dev/null
  fi
  echo "$img"
}

for r in $(seq 1 "$REPEATS"); do
  for b in "${BRANCHES[@]}"; do
    img=$(image_for "$b") || { echo "cannot build $b" >&2; continue; }
    id="$TAG-${b//-/}-$r"
    echo "=== $b (run $r) image=$img id=$id" >&2
    start=$(date +%s)
    ci/scripts/settlement_canary.sh "$img" "$id" 1 "$b" > /dev/null 2> "reports/fx-$id.log"; rc=$?
    took=$(( $(date +%s) - start ))
    rep=$(cat reports/settlement_canary.json)
    sleep 20   # let a resettle job (if any) finish
    batch="b-$id-1"
    scope_end=$(grep -o 'scope_end=[^ ]*' "reports/fx-$id.log" | head -1 | cut -d= -f2)   # the scope the canary intended
    dup=$(psql_q "select count(*) from (select idempotency_key from payouts where status<>'voided' group by 1 having count(*)>1) d")
    left=$(psql_q "select count(*) from transactions t join merchants m using (merchant_id) where m.bucket=0 and t.status='SUCCESS' and t.settled_batch_id is null and t.created_at < '$scope_end'" 2>/dev/null)
    status=$(psql_q "select status from settlement_batches where batch_id='$batch'")
    kstatus=$(kubectl -n "$NS" get job "settlement-canary-$id-1" -o jsonpath='{.status.conditions[?(@.status=="True")].type}' 2>/dev/null)
    jq -c -n --arg b "$b" --arg r "$r" --argjson rc "$rc" --argjson rep "$rep" --arg k "$kstatus" --arg s "$status" \
      --arg dup "$dup" --arg left "${left:-?}" --arg took "$took" --arg se "$scope_end" \
      '{branch:$b, run:($r|tonumber), canary_job:$k, gate_exit:$rc, verdict:$rep.verdict,
        failed_checks:($rep.results[-1].failed_checks // []), batch_status:$s, live_duplicate_keys:($dup|tonumber),
        bucket0_unsettled_before_scope_end:$left, scope_end:$se, seconds:($took|tonumber)}' | tee -a "$OUT"
  done
done
