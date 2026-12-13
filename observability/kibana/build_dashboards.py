"""Generate the Kibana saved objects (Lens visualizations + dashboards) as NDJSON.

    python observability/kibana/build_dashboards.py > observability/kibana/dashboards.ndjson
    curl -X POST localhost:5601/api/saved_objects/_import?overwrite=true -H kbn-xsrf:true \
         --form file=@observability/kibana/dashboards.ndjson

Data views are created by the Ansible `elk` role with ids equal to their names (app-logs, ...).
"""

from __future__ import annotations

import json
import sys

LAYER = "layer1"


def date_col(interval: str = "auto") -> dict:
    return {"label": "@timestamp", "dataType": "date", "operationType": "date_histogram", "sourceField": "@timestamp",
            "isBucketed": True, "scale": "interval",
            "params": {"interval": interval, "includeEmptyRows": True, "dropPartials": False}}


def count_col(label: str = "Count") -> dict:
    return {"label": label, "customLabel": True, "dataType": "number", "operationType": "count", "isBucketed": False,
            "scale": "ratio", "sourceField": "___records___", "params": {"emptyAsNull": False}}


def agg_col(op: str, field: str, label: str, **params) -> dict:
    return {"label": label, "customLabel": True, "dataType": "number", "operationType": op, "sourceField": field,
            "isBucketed": False, "scale": "ratio", "params": params or {"emptyAsNull": False}}


def terms_col(field: str, order_by: str, size: int = 5, label: str | None = None, dtype: str = "string") -> dict:
    return {"label": label or f"Top values of {field}", "customLabel": label is not None, "dataType": dtype,
            "operationType": "terms", "scale": "ordinal", "sourceField": field, "isBucketed": True,
            "params": {"size": size, "orderBy": {"type": "column", "columnId": order_by}, "orderDirection": "desc",
                       "otherBucket": False, "missingBucket": False}}


def _order(columns: dict) -> list[str]:
    """Lens expects bucket (x / split) columns before metric columns."""
    return [c for c, v in columns.items() if v["isBucketed"]] + [c for c, v in columns.items() if not v["isBucketed"]]


def lens(vid: str, title: str, view: str, query: str, columns: dict, viz_type: str, viz: dict) -> dict:
    return {
        "type": "lens", "id": vid,
        "attributes": {
            "title": title, "description": "", "visualizationType": viz_type,
            "state": {
                "datasourceStates": {"formBased": {"layers": {LAYER: {"columns": columns,
                                                                      "columnOrder": _order(columns)}}}},
                "visualization": viz, "query": {"language": "kuery", "query": query}, "filters": [],
            },
        },
        "references": [{"type": "index-pattern", "id": view, "name": f"indexpattern-datasource-layer-{LAYER}"}],
    }


def xy(vid, title, view, query, columns, y: list[str], split: str | None = None, series="line") -> dict:
    layer = {"layerId": LAYER, "layerType": "data", "seriesType": series, "xAccessor": "x", "accessors": y}
    if split:
        layer["splitAccessor"] = split
    viz = {"legend": {"isVisible": True, "position": "bottom"}, "valueLabels": "hide",
           "preferredSeriesType": series, "layers": [layer]}
    return lens(vid, title, view, query, columns, "lnsXY", viz)


def metric(vid, title, view, query, col: dict) -> dict:
    viz = {"layerId": LAYER, "layerType": "data", "metricAccessor": "m"}
    return lens(vid, title, view, query, {"m": col}, "lnsMetric", viz)


def table(vid, title, view, query, columns: dict) -> dict:
    viz = {"layerId": LAYER, "layerType": "data", "columns": [{"columnId": c} for c in columns]}
    return lens(vid, title, view, query, columns, "lnsDatatable", viz)


def donut(vid, title, view, query, group: dict) -> dict:
    viz = {"shape": "donut", "layers": [{"layerId": LAYER, "layerType": "data", "primaryGroups": ["g"],
                                         "metrics": ["m"], "numberDisplay": "percent", "categoryDisplay": "default",
                                         "legendDisplay": "default"}]}
    return lens(vid, title, view, query, {"g": group, "m": count_col()}, "lnsPie", viz)


REQ = 'event.dataset : "app.request"'
GEN = 'event.dataset : "gen.summary"'

APP = [
    xy("ss-req-by-version", "Requests by build (git_sha): rolling updates show as a colour change", "app-logs", REQ,
       {"x": date_col(), "y": count_col("Requests"), "s": terms_col("git_sha", "y", 4)}, ["y"], "s", "bar_stacked"),
    xy("ss-latency", "API latency p50 / p95 (ms)", "app-logs", REQ,
       {"x": date_col(), "p50": agg_col("percentile", "latency_ms", "p50", percentile=50),
        "p95": agg_col("percentile", "latency_ms", "p95", percentile=95)}, ["p50", "p95"]),
    xy("ss-gen-errors", "Generator: sent vs errors (zero-downtime evidence)", "app-logs", GEN,
       {"x": date_col(), "sent": agg_col("sum", "sent", "sent"), "non2xx": agg_col("sum", "non_2xx", "non-2xx"),
        "conn": agg_col("sum", "conn_errors", "connection errors")}, ["sent", "non2xx", "conn"]),
    metric("ss-gen-error-total", "Generator errors (non-2xx + connection), selected range", "app-logs",
           GEN + " and (non_2xx > 0 or conn_errors > 0)", count_col("Windows with errors")),
    xy("ss-req-by-pod", "Requests by pod (HPA scale-out)", "app-logs", REQ,
       {"x": date_col(), "y": count_col("Requests"), "s": terms_col("kubernetes.pod.name", "y", 8)}, ["y"], "s",
       "bar_stacked"),
    donut("ss-payment-status", "Payments by status", "app-logs", 'event.dataset : "app.payment"',
          terms_col("status", "m", 3)),
]

SETTLE = [
    xy("ss-settle-records", "Settlement: records expected vs processed", "settlement-results", "not dry_run : true",
       {"x": date_col(), "exp": agg_col("sum", "records_expected", "expected"),
        "proc": agg_col("sum", "records_processed", "processed")}, ["exp", "proc"]),
    xy("ss-settle-amount", "Settlement: amount expected vs settled (paise)", "settlement-results",
       "not dry_run : true",
       {"x": date_col(), "exp": agg_col("sum", "amount_expected_paise", "expected paise"),
        "set": agg_col("sum", "amount_settled_paise", "settled paise")}, ["exp", "set"]),
    metric("ss-dup-payouts", "Duplicate payouts (must be 0)", "settlement-results", "",
           agg_col("sum", "duplicate_payouts", "duplicate payouts")),
    xy("ss-recon", "Reconciliation results (pass / fail)", "recon-results", "",
       {"x": date_col(), "y": count_col("Batches"), "s": terms_col("passed", "y", 2, "passed", "boolean")}, ["y"],
       "s", "bar_stacked"),
    xy("ss-settle-by-track", "Batches by track (stable / canary / shadow)", "settlement-results", "",
       {"x": date_col(), "y": count_col("Runs"), "s": terms_col("track", "y", 3)}, ["y"], "s", "bar_stacked"),
    table("ss-gate-table", "Gate verdicts", "deploy-gate", "",
          {"b": terms_col("batch_id", "n", 20, "batch"), "v": terms_col("verdict", "n", 3, "verdict"),
           "f": terms_col("failed_checks", "n", 5, "failed checks"), "n": count_col("records")}),
]


def dashboard(did: str, title: str, vis: list[dict], cols: int = 2) -> dict:
    panels, refs = [], []
    w, h = 48 // cols, 12
    for i, v in enumerate(vis):
        pid = str(i)
        panels.append({"type": "lens", "panelIndex": pid, "panelRefName": f"panel_{pid}", "embeddableConfig": {},
                       "gridData": {"x": (i % cols) * w, "y": (i // cols) * h, "w": w, "h": h, "i": pid}})
        refs.append({"type": "lens", "id": v["id"], "name": f"panel_{pid}"})
    return {
        "type": "dashboard", "id": did,
        "attributes": {
            "title": title, "description": "Generated by observability/kibana/build_dashboards.py",
            "panelsJSON": json.dumps(panels), "optionsJSON": json.dumps({"useMargins": True, "hidePanelTitles": False}),
            "timeRestore": True, "timeFrom": "now-30m", "timeTo": "now",
            "refreshInterval": {"pause": False, "value": 10000},
            "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"},
                                                                      "filter": []})},
        },
        "references": refs,
    }


# Objects are written in the current (8.15) format; stamping the versions stops Kibana from running
# legacy migrations on them during import.
TYPE_VERSIONS = {"lens": "8.9.0", "dashboard": "10.2.0"}


def objects() -> list[dict]:
    objs = [*APP, *SETTLE,
            dashboard("settlesafe-app", "SettleSafe 1 · App activity", APP),
            dashboard("settlesafe-settlement", "SettleSafe 2 · Settlement health", SETTLE)]
    for o in objs:
        o["coreMigrationVersion"] = "8.8.0"
        o["typeMigrationVersion"] = TYPE_VERSIONS[o["type"]]
    return objs


def main() -> int:
    for obj in objects():
        sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
