from ci.scripts.collect_results import e1, e5, since


def test_e1_aggregates_layers_and_outcomes():
    rows = [{"branch": "skip-half", "verdict": "fail", "batch_status": "voided", "canary_job": "Complete",
             "failed_checks": ["count", "recon"], "live_duplicate_keys": 0, "bucket0_unsettled_before_scope_end": "0",
             "seconds": 120},
            {"branch": "clean", "verdict": "pass", "batch_status": "released", "canary_job": "Complete",
             "failed_checks": [], "live_duplicate_keys": 0, "bucket0_unsettled_before_scope_end": "0", "seconds": 110}]
    r = e1(rows)
    assert r["skip-half"]["caught"] == 1 and r["skip-half"]["layers"] == {"count": 1, "recon": 1}
    assert r["clean"]["released"] == 1 and r["clean"]["caught"] == 0


def test_e5_reads_zero_downtime():
    assert e5([{"build_number": "32", "zero_downtime": {"probes": 119, "errors": 0}}])[0]["errors"] == 0


def test_since_keeps_only_the_main_batch():
    rows = [{"scope_end": "2026-12-13T18:26:00Z"}, {"scope_end": "2026-12-13T20:40:00Z"}, {"scope_end": None}]
    assert since(rows, "2026-12-13T20:40:00Z") == [{"scope_end": "2026-12-13T20:40:00Z"}]
    assert since(rows, "") == rows
