import pytest

from app.gate import baseline, checks


def good_result(**over):
    r = {"records_expected": 10, "records_processed": 10, "amount_expected_paise": 5000,
         "amount_settled_paise": 5000, "checksum_expected": "abc", "checksum_actual": "abc",
         "duplicate_payouts": 0}
    r.update(over)
    return r


def all_pass_checks(**extra):
    c = checks.self_checks(good_result())
    c["recon"] = checks.recon_check({"passed": True, "result": {"mismatch_count": 0}})
    c["shadow_diff"] = checks.shadow_check([])
    c["volume_baseline"] = baseline.evaluate(240, [240] * 12)
    c.update(extra)
    return c


def test_all_good_passes():
    assert checks.verdict(all_pass_checks()) == "pass"


@pytest.mark.parametrize(
    "over",
    [{"records_processed": 5}, {"amount_settled_paise": 4999}, {"checksum_actual": "zzz"},
     {"duplicate_payouts": 1}, {"records_expected": None}],
)
def test_self_check_failures_block(over):
    c = all_pass_checks()
    c.update(checks.self_checks(good_result(**over)))
    assert checks.verdict(c) == "fail"


def test_missing_result_fails_closed():
    assert all(not v["pass"] for v in checks.self_checks(None).values() if v["expected"] is not None)
    assert checks.verdict(checks.self_checks(None)) == "fail"


def test_missing_recon_fails_closed():
    c = all_pass_checks(recon=checks.recon_check(None))
    assert checks.verdict(c) == "fail"
    assert "recon" in checks.failed_checks(c)


def test_shadow_diff_blocks_unless_allowed():
    diff = [{"merchant_id": "m001"}]
    assert checks.verdict(all_pass_checks(shadow_diff=checks.shadow_check(diff))) == "fail"
    assert checks.verdict(all_pass_checks(shadow_diff=checks.shadow_check(diff, allow_diff=True))) == "needs_approval"


def test_skipped_shadow_does_not_fail():
    assert checks.shadow_check(None)["pass"] is True


def test_baseline_flag_needs_approval_not_fail():
    c = all_pass_checks(volume_baseline=baseline.evaluate(0, [240] * 12))
    assert checks.verdict(c) == "needs_approval"


def test_blocking_beats_needs_approval():
    c = all_pass_checks(volume_baseline=baseline.evaluate(0, [240] * 12), recon=checks.recon_check(None))
    assert checks.verdict(c) == "fail"


def test_median_and_mad():
    assert baseline.median([3, 1, 2]) == 2
    assert baseline.median([4, 1, 2, 3]) == 2.5
    assert baseline.mad([1, 1, 2, 2, 4, 6, 9]) == 1
    with pytest.raises(ValueError):
        baseline.median([])


def test_band_uses_relative_floor_when_traffic_is_steady():
    lo, hi, med, n = baseline.band([240] * 15)
    assert (lo, hi, med, n) == (192.0, 288.0, 240.0, 15)


def test_band_widens_with_dispersion():
    hist = [200, 300, 250, 180, 320, 260, 240, 210, 290, 230, 270]
    lo, hi, med, _ = baseline.band(hist)
    assert med == 250 and hi - lo > 2 * 0.2 * med


def test_band_ignores_zero_windows_and_needs_history():
    assert baseline.band([0] * 20 + [240] * 9) is None
    assert baseline.band([0] * 20 + [240] * 10) is not None


@pytest.mark.parametrize(("value", "status"), [(240, "ok"), (200, "ok"), (150, "flag"), (0, "flag"), (400, "flag")])
def test_evaluate(value, status):
    r = baseline.evaluate(value, [240] * 12)
    assert r["status"] == status and r["pass"] is (status == "ok") and r["blocking"] is False


def test_evaluate_skipped():
    r = baseline.evaluate(0, [240] * 3)
    assert r["status"] == "skipped" and r["pass"] is True


def test_baseline_judges_each_settled_window():
    hist = [240] * 12
    two_full = baseline.evaluate_windows({"w1": 236, "w2": 251}, hist)  # catch-up batch: fine
    assert two_full["status"] == "ok" and two_full["total"] == 487 and two_full["windows_settled"] == 2
    extra_partial = baseline.evaluate_windows({"w1": 240, "w2": 25}, hist)  # one window too far
    assert extra_partial["status"] == "flag" and extra_partial["value"] == 25
    nothing = baseline.evaluate_windows({}, hist)
    assert nothing["status"] == "flag" and nothing["value"] == 0 and nothing["windows_settled"] == 0
    assert baseline.evaluate_windows({"w1": 5}, [240] * 3)["status"] == "skipped"
