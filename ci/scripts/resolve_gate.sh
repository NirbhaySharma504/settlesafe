#!/usr/bin/env bash
# Resolve a held (needs_approval) canary batch with the judge image.
#   ci/scripts/resolve_gate.sh <JUDGE_IMAGE> <BATCH_ID> approve|reject <BUILD>
# approve → payouts released (exit 0); reject → payouts voided, txns freed, bucket 0 re-settled by stable (exit 1).
set -uo pipefail
JUDGE=${1:?judge image}; BATCH_ID=${2:?batch}; RESOLVE=${3:?approve|reject}; BUILD=${4:?build}
NS=${NS:-settlesafe}; JOBS=${JOBS_DIR:-deploy/k8s/jobs}
export IMAGE=$JUDGE NAME="canary-resolve-$BUILD" BATCH_ID RESOLVE BUILD SHADOW_RUN_ID='' CANDIDATE_SHA='' ALLOW_DIFF=''
envsubst '$NAME $IMAGE $BATCH_ID $SHADOW_RUN_ID $CANDIDATE_SHA $ALLOW_DIFF $RESOLVE $BUILD' < "$JOBS/canary-gate.yaml" \
  | kubectl apply -f - >/dev/null
for _ in $(seq 1 90); do
  s=$(kubectl -n "$NS" get job "$NAME" -o jsonpath='{.status.succeeded}'); f=$(kubectl -n "$NS" get job "$NAME" -o jsonpath='{.status.failed}')
  [ "${s:-0}" -ge 1 ] || [ "${f:-0}" -ge 1 ] && break; sleep 2
done
code=$(kubectl -n "$NS" get pods -l "job-name=$NAME" \
  -o jsonpath='{.items[-1:].status.containerStatuses[?(@.name=="job")].state.terminated.exitCode}')
echo "resolve $BATCH_ID → $RESOLVE: exit ${code:-?}" >&2
if [ "${code:-1}" != 0 ]; then
  kubectl -n "$NS" delete job "resettle-$BUILD" --ignore-not-found >/dev/null
  kubectl -n "$NS" create job "resettle-$BUILD" --from=cronjob/settlement-stable >/dev/null
  echo "bucket 0 re-settling via resettle-$BUILD" >&2
  exit 1
fi
exit 0
