#!/usr/bin/env bash
# Reconciliation-aware settlement canary (PLAN §4.6).
#   ci/scripts/settlement_canary.sh <CANDIDATE_IMAGE> <BUILD> <RUNS> [CANDIDATE_SHA]
# For each run: stable_buckets → 1-9, wait for a window boundary, shadow dry run (judge image), candidate
# settles bucket 0 with payouts held, recon + gate (judge image). Always restores stable_buckets → 0-9.
# Exit 0 = every run passed (payouts released), 1 = a run failed (voided + bucket 0 re-settled by stable),
# 3 = a run needs approval (payouts held; resolve with RESOLVE=approve|reject, see resolve_gate below).
# Writes reports/settlement_canary.json.
set -uo pipefail

CANDIDATE=${1:?candidate image}; BUILD=${2:?build}; RUNS=${3:-1}; CANDIDATE_SHA=${4:-${CANDIDATE##*-}}
NS=${NS:-settlesafe}; JOBS=${JOBS_DIR:-deploy/k8s/jobs}; PY=${PY:-python3}
ALLOW_DIFF=${ALLOW_DIFF:-}; REPORT=${REPORT:-reports/settlement_canary.json}
mkdir -p "$(dirname "$REPORT")"
VARS='$NAME $IMAGE $SCOPE_END $RUN_ID $BATCH_ID $SHADOW_RUN_ID $CANDIDATE_SHA $ALLOW_DIFF $RESOLVE $BUILD'

log() { echo "[canary $(date -u +%H:%M:%S)] $*" >&2; }

set_stable_buckets() {
  kubectl -n "$NS" patch configmap settlement-tracks --type merge -p "{\"data\":{\"stable_buckets\":\"$1\"}}" >/dev/null
  log "stable_buckets = $1"
}

# apply_job <template> ; uses exported NAME and friends
apply_job() {
  envsubst "$VARS" < "$JOBS/$1" | kubectl apply -f - >/dev/null
}

# wait_job <name> <timeout_s> → echoes complete|failed|timeout
wait_job() {
  local name=$1 deadline=$(( $(date +%s) + $2 )) s f
  while [ "$(date +%s)" -lt "$deadline" ]; do
    s=$(kubectl -n "$NS" get job "$name" -o jsonpath='{.status.succeeded}' 2>/dev/null)
    f=$(kubectl -n "$NS" get job "$name" -o jsonpath='{.status.failed}' 2>/dev/null)
    [ "${s:-0}" -ge 1 ] && { echo complete; return; }
    [ "${f:-0}" -ge 1 ] && { echo failed; return; }
    sleep 2
  done
  echo timeout
}

# exit code of the job's main container (the gate encodes its verdict in it)
job_exit_code() {
  kubectl -n "$NS" get pods -l "job-name=$1" \
    -o jsonpath='{.items[-1:].status.containerStatuses[?(@.name=="job")].state.terminated.exitCode}' 2>/dev/null
}

JUDGE=$(kubectl -n "$NS" get cronjob settlement-stable -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].image}' 2>/dev/null)
if [ -z "$JUDGE" ]; then
  log "BOOTSTRAP: no stable settlement image yet, nothing to compare against; skipping canary"
  echo '{"verdict":"skipped","reason":"bootstrap","runs":0}' > "$REPORT"; cat "$REPORT"; exit 0
fi
log "candidate=$CANDIDATE judge=$JUDGE runs=$RUNS"

# Only one canary may own bucket 0 at a time (pipeline builds and fault experiments share it).
LOCK=settlement-canary-lock
acquire_lock() {
  local deadline=$(( $(date +%s) + ${LOCK_WAIT_S:-1200} )) created age
  until kubectl -n "$NS" create configmap "$LOCK" --from-literal=owner="$BUILD" >/dev/null 2>&1; do
    created=$(kubectl -n "$NS" get configmap "$LOCK" -o jsonpath='{.metadata.creationTimestamp}' 2>/dev/null)
    if [ -n "$created" ]; then
      age=$(( $(date +%s) - $(date -d "$created" +%s) ))
      if [ "$age" -gt 900 ]; then log "breaking stale lock (${age}s old)"; kubectl -n "$NS" delete configmap "$LOCK" >/dev/null 2>&1; continue; fi
    fi
    [ "$(date +%s)" -ge "$deadline" ] && { log "could not get $LOCK"; return 1; }
    log "waiting for $LOCK (held by $(kubectl -n "$NS" get configmap "$LOCK" -o jsonpath='{.data.owner}' 2>/dev/null))"; sleep 10
  done
}
release_lock() {
  [ "$(kubectl -n "$NS" get configmap "$LOCK" -o jsonpath='{.data.owner}' 2>/dev/null)" = "$BUILD" ] \
    && kubectl -n "$NS" delete configmap "$LOCK" >/dev/null 2>&1
  return 0
}
acquire_lock || { echo '{"verdict":"fail","reason":"canary lock timeout","runs":0,"results":[]}' > "$REPORT"; exit 1; }
trap 'set_stable_buckets 0-9; release_lock' EXIT
RESULTS='[]'; FINAL=0; FINAL_VERDICT=pass
export IMAGE NAME SCOPE_END RUN_ID BATCH_ID SHADOW_RUN_ID CANDIDATE_SHA ALLOW_DIFF RESOLVE='' BUILD

START=${RUN_START:-1}  # the pipeline resumes after an approved needs_approval run with RUN_START=<next>
for n in $(seq "$START" "$((START + RUNS - 1))"); do
  set_stable_buckets 1-9
  SCOPE_END=$($PY -m ci.scripts.wait_window --grace 15)
  RUN_ID="s-$BUILD-$n"; BATCH_ID="b-$BUILD-$n"; SHADOW_RUN_ID=$RUN_ID
  log "run $n: scope_end=$SCOPE_END batch=$BATCH_ID"

  IMAGE=$JUDGE; NAME="settlement-shadow-$BUILD-$n"; apply_job settlement-shadow.yaml
  st=$(wait_job "$NAME" 240); log "shadow $NAME: $st"
  if [ "$st" != complete ]; then FINAL=1; FINAL_VERDICT=fail
    RESULTS=$(jq -c --arg b "$BATCH_ID" '. + [{batch_id:$b, verdict:"fail", failed_checks:["shadow_run"]}]' <<<"$RESULTS"); break; fi

  IMAGE=$CANDIDATE; NAME="settlement-canary-$BUILD-$n"; apply_job settlement-canary.yaml
  st=$(wait_job "$NAME" 240); log "canary $NAME: $st"; CANARY_ST=$st
  kubectl -n "$NS" get job "$NAME" >&2     # Kubernetes' view: Completed even when the money is wrong

  IMAGE=$JUDGE; NAME="recon-$BUILD-$n"; apply_job recon-once.yaml
  log "recon $NAME: $(wait_job "$NAME" 180)"

  IMAGE=$JUDGE; NAME="canary-gate-$BUILD-$n"; apply_job canary-gate.yaml
  st=$(wait_job "$NAME" 300); code=$(job_exit_code "$NAME"); code=${code:-1}
  log "gate $NAME: $st exit=$code"
  kubectl -n "$NS" logs "job/$NAME" -c job 2>/dev/null | grep '"deploy.gate"' | tail -1 > "reports/gate-$BUILD-$n.json" || true
  verdict=$(jq -r '.verdict // "fail"' "reports/gate-$BUILD-$n.json" 2>/dev/null); verdict=${verdict:-fail}
  failed=$(jq -c '.failed_checks // []' "reports/gate-$BUILD-$n.json" 2>/dev/null); failed=${failed:-[]}
  RESULTS=$(jq -c --arg b "$BATCH_ID" --arg v "$verdict" --argjson f "$failed" --arg c "$code" \
    '. + [{batch_id:$b, verdict:$v, failed_checks:$f, gate_exit:($c|tonumber? // 1)}]' <<<"$RESULTS")

  # A candidate whose Job failed is never promoted, even when the money it wrote is right (e.g. it settles
  # correctly but exits non-zero: every stable run would then "fail"). Verified-and-released money stands.
  if [ "$CANARY_ST" != complete ]; then
    RESULTS=$(jq -c '.[-1].failed_checks += ["candidate_job_failed"] | .[-1].verdict = "fail"' <<<"$RESULTS")
    if [ "$code" = 3 ]; then
      log "candidate Job failed and the gate holds the payouts: rejecting them"
      ci/scripts/resolve_gate.sh "$JUDGE" "$BATCH_ID" reject "$BUILD" >&2 || true; code=1
    elif [ "$code" = 0 ]; then
      FINAL=1; FINAL_VERDICT=fail
      log "candidate Job failed: its payouts were verified by the gate and released, but the release stops here"
      break
    fi
  fi
  if [ "$code" = 0 ]; then continue; fi
  if [ "$code" = 3 ]; then FINAL=3; FINAL_VERDICT=needs_approval; break; fi
  FINAL=1; FINAL_VERDICT=fail
  set_stable_buckets 0-9
  log "gate FAILED ($failed): batch voided; re-settling bucket 0 with the stable image"
  kubectl -n "$NS" delete job "resettle-$BUILD" --ignore-not-found >/dev/null
  kubectl -n "$NS" create job "resettle-$BUILD" --from=cronjob/settlement-stable >/dev/null
  log "resettle-$BUILD: $(wait_job "resettle-$BUILD" 240)"
  break
done

jq -n --arg v "$FINAL_VERDICT" --arg c "$CANDIDATE" --arg j "$JUDGE" --argjson r "$RESULTS" \
  '{verdict:$v, candidate:$c, judge:$j, runs:($r|length), results:$r}' > "$REPORT"
cat "$REPORT"
exit $FINAL
