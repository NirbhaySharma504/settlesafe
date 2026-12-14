import pytest

from ml.registry import decide


def ts(apfd, deployed="lr"):
    return {"deployed": deployed, "results": {deployed: {"apfd": apfd}}}


def test_testsel_promotes_only_with_margin():
    assert decide("testsel", ts(0.95), ts(0.92))["promoted"] is True
    refused = decide("testsel", ts(0.925), ts(0.92))
    assert refused["promoted"] is False and "below" in refused["reason"]
    assert decide("testsel", ts(0.80), ts(0.92))["promoted"] is False


def test_risk_tie_with_better_brier_promotes():
    cur = {"lr": {"auc": 0.80, "brier": 0.14}}
    assert decide("risk", {"lr": {"auc": 0.805, "brier": 0.13}}, cur)["promoted"] is True
    assert decide("risk", {"lr": {"auc": 0.805, "brier": 0.15}}, cur)["promoted"] is False


def test_no_serving_model_promotes_and_missing_metric_refuses():
    assert decide("testsel", ts(0.9), None)["promoted"] is True
    assert decide("testsel", {"results": {}}, ts(0.9))["promoted"] is False


@pytest.mark.safety
def test_unreachable_service_refuses(tmp_path):
    import json

    from ml.registry import main
    p = tmp_path / "m.json"
    p.write_text(json.dumps(ts(0.99)))
    out = tmp_path / "d.json"
    main(["--kind", "testsel", "--candidate", str(p), "--current-url", "http://127.0.0.1:9", "--out", str(out)])
    assert json.loads(out.read_text())["promoted"] is False


def test_nightly_misses_only_count_unselected_failures():
    from ci.scripts.nightly_misses import misses
    res = [{"test_id": "a", "outcome": "failed"}, {"test_id": "b", "outcome": "failed"},
           {"test_id": "c", "outcome": "passed"}]
    m = misses(res, ["a", "c"], "heuristic")
    assert m["missed"] == ["b"] and m["misses"] == 1 and m["failing"] == ["a", "b"]
    assert misses(res, [], "full")["misses"] == 0
    assert m["tests_selected"] == 2 and "selected" not in m  # ci-tests maps "selected" as a per-test boolean
