import pytest

from ci.scripts.api_canary_check import decide, parse, query, run


def _bucket(track, n, errors, p95):
    return {"key": track, "doc_count": n, "errors": {"doc_count": errors}, "p95": {"values": {"95.0": p95}}}


def _resp(*buckets):
    return {"aggregations": {"track": {"buckets": list(buckets)}}}


def test_query_shape():
    q = query("2026-01-01T00:00:00Z")
    assert q["aggs"]["track"]["terms"]["field"] == "track"
    assert q["query"]["bool"]["filter"][1]["range"]["@timestamp"] == {"gte": "2026-01-01T00:00:00Z"}


def test_parse():
    s = parse(_resp(_bucket("stable", 200, 2, 40.0), _bucket("canary", 100, 0, 35.5)))
    assert s["stable"] == {"requests": 200, "errors_5xx": 2, "error_rate": 0.01, "p95_ms": 40.0}
    assert s["canary"]["requests"] == 100 and s["canary"]["error_rate"] == 0.0


def test_healthy_canary_passes():
    r = decide(parse(_resp(_bucket("stable", 300, 3, 40.0), _bucket("canary", 120, 1, 55.0))))
    assert r["verdict"] == "pass" and r["failed_checks"] == []


@pytest.mark.safety
def test_error_spike_fails():
    r = decide(parse(_resp(_bucket("stable", 300, 0, 40.0), _bucket("canary", 100, 5, 40.0))))
    assert r["verdict"] == "fail" and r["failed_checks"] == ["error_rate"]


def test_slow_canary_fails():
    # limit = 1.5 * 40 + 50 = 110 ms
    r = decide(parse(_resp(_bucket("stable", 300, 0, 40.0), _bucket("canary", 100, 0, 111.0))))
    assert r["failed_checks"] == ["p95"]
    assert decide(parse(_resp(_bucket("stable", 300, 0, 40.0), _bucket("canary", 100, 0, 110.0))))["verdict"] == "pass"


@pytest.mark.safety
def test_too_little_traffic_fails_closed():
    r = decide(parse(_resp(_bucket("stable", 300, 0, 40.0), _bucket("canary", 29, 0, 40.0))))
    assert r["verdict"] == "fail" and r["failed_checks"] == ["requests"]
    assert decide({})["verdict"] == "fail"


def test_no_stable_traffic_uses_absolute_budget():
    assert decide(parse(_resp(_bucket("canary", 50, 0, 40.0))))["verdict"] == "pass"
    assert decide(parse(_resp(_bucket("canary", 50, 1, 40.0))))["verdict"] == "fail"


def test_run_extends_once_then_decides():
    calls, slept = [], []
    responses = [_resp(_bucket("stable", 100, 0, 40.0), _bucket("canary", 10, 0, 40.0)),
                 _resp(_bucket("stable", 200, 0, 40.0), _bucket("canary", 40, 0, 40.0))]

    def fetch(url, body):
        calls.append(body)
        return responses[len(calls) - 1]

    r = run("http://es", "2026-01-01T00:00:00Z", 60, fetch=fetch, sleep=slept.append)
    assert r["verdict"] == "pass" and r["extended"] is True and slept == [60] and len(calls) == 2


def test_run_still_short_after_extension_fails():
    def fetch(url, body):
        return _resp(_bucket("stable", 100, 0, 40.0), _bucket("canary", 5, 0, 40.0))

    r = run("http://es", "t", 60, fetch=fetch, sleep=lambda s: None)
    assert r["verdict"] == "fail" and r["failed_checks"] == ["requests"]


@pytest.mark.safety
def test_es_error_fails_closed():
    def fetch(url, body):
        raise ConnectionError("es down")

    r = run("http://es", "t", 60, fetch=fetch, sleep=lambda s: None)
    assert r["verdict"] == "fail" and r["failed_checks"] == ["es_query"]


def _stats(c_p95, buckets):
    return {"stable": {"requests": 2000, "errors_5xx": 0, "error_rate": 0.0, "p95_ms": 9.0},
            "canary": {"requests": 270, "errors_5xx": 0, "error_rate": 0.0, "p95_ms": c_p95, "p95_buckets": buckets}}


def test_p95_transient_spike_passes_but_persistent_regression_fails():
    from ci.scripts.api_canary_check import decide
    spiky = decide(_stats(102.6, [1, 73, 1, 242, 0, 0]))  # build #28: two stalled buckets out of six
    assert spiky["verdict"] == "pass" and spiky["checks"]["p95"]["note"] == "transient spike"
    slow = decide(_stats(120.0, [110, 95, 130, 140, 88, 3]))  # slower code: most buckets breach
    assert slow["verdict"] == "fail" and slow["checks"]["p95"]["note"] == "persistent regression"
    assert decide(_stats(102.6, []))["verdict"] == "fail"  # no bucket evidence: the window p95 decides
