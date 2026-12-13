#!/usr/bin/env bash
# B7 E4: RATE=400 against payments-api, first pinned at 2 replicas (baseline), then with the HPA (2-6).
# Output: /opt/settlesafe/reports/e4/{baseline,hpa}-{replicas.tsv,summary.jsonl}
set -u
while ! grep -q E1-DONE /opt/settlesafe/reports/e1-run.out 2>/dev/null; do sleep 30; done
NS=settlesafe; OUT=/opt/settlesafe/reports/e4; mkdir -p $OUT
IMAGE=$(kubectl -n $NS get deploy txn-generator -o jsonpath='{.spec.template.spec.containers[0].image}')
restore() { kubectl -n $NS patch hpa payments-api --type merge -p '{"spec":{"maxReplicas":6}}' >/dev/null; }
trap restore EXIT
sample() {  # $1 label, $2 seconds
  local end=$((SECONDS + $2))
  while [ $SECONDS -lt $end ]; do
    printf '%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" \
      "$(kubectl -n $NS get deploy payments-api -o jsonpath='{.status.readyReplicas}')" \
      "$(kubectl -n $NS get hpa payments-api -o jsonpath='{.status.desiredReplicas}')" \
      "$(kubectl -n $NS get hpa payments-api -o jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}')" >> $OUT/$1-replicas.tsv
    sleep 15
  done
}
run() {  # $1 label, $2 duration, $3 watch seconds
  local name=e4-$1-$(date +%H%M)
  IMAGE=$IMAGE RATE=400 DURATION=$2 NAME=$name envsubst '$IMAGE $RATE $DURATION $NAME' \
    < /opt/settlesafe/deploy/k8s/jobs/load-spike.yaml | kubectl apply -f - >/dev/null
  echo "$(date -u +%FT%TZ) start $1 job=load-$name" >> $OUT/log
  sample $1 $3
  kubectl -n $NS wait --for=condition=complete job/load-$name --timeout=300s >/dev/null 2>&1
  kubectl -n $NS logs job/load-$name 2>/dev/null | grep '"gen.summary"' > $OUT/$1-summary.jsonl
  echo "$(date -u +%FT%TZ) end $1 rows=$(wc -l < $OUT/$1-summary.jsonl)" >> $OUT/log
}
rm -f $OUT/*
kubectl -n $NS patch hpa payments-api --type merge -p '{"spec":{"maxReplicas":2}}' >/dev/null
run baseline 180 200
restore
echo "waiting for scale-down to 2 before the HPA run" >> $OUT/log
for i in $(seq 1 40); do [ "$(kubectl -n $NS get deploy payments-api -o jsonpath='{.status.readyReplicas}')" = 2 ] && break; sleep 15; done
run hpa 300 600
echo E4-DONE >> $OUT/log
