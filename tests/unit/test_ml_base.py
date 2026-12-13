import json
import subprocess
from pathlib import Path

import pytest

from ci.select_tests import plan
from ml.features.change import compute, entropy
from ml.features.importgraph import ImportGraph
from ml.risk.guardrails import guardrail_tier, max_tier, tier_for
from ml.risk.score import DEFAULT_MODEL, score_change

ROOT = Path(__file__).resolve().parents[2]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "dev@example.com")
    _git(tmp_path, "config", "user.name", "Dev")
    (tmp_path / "app/settlement_job").mkdir(parents=True)
    (tmp_path / "app/settlement_job/main.py").write_text("def a():\n    return 1\n")
    (tmp_path / "README.md").write_text("hi\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def test_change_features_from_git(repo):
    base = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "app/settlement_job/main.py").write_text("def a():\n    return 2\n\n\ndef b():\n    return 3\n")
    (repo / "tests").mkdir()
    (repo / "tests/test_x.py").write_text("def test_x():\n    assert True\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    f = compute(base, "HEAD", cwd=str(repo))
    assert (f.nf, f.la, f.ld, f.nd, f.ns) == (2, 7, 1, 2, 2)  # main.py +5/-1, test +2
    assert f.money_path and f.batch_code and not f.schema_change and not f.infra_change
    assert f.test_ratio == 0.5 and f.n_funcs_changed == 2  # def b, def test_x (def a is unchanged)
    assert f.ndev == 1 and f.nuc == 1 and f.aexp == 1 and f.ent > 0


def test_entropy():
    assert entropy([]) == 0 and entropy([5]) == 0
    assert entropy([1, 1]) == pytest.approx(1.0) and entropy([1, 1, 1, 1]) == pytest.approx(2.0)


@pytest.mark.parametrize(("score", "tier"), [(0.0, "low"), (0.2999, "low"), (0.30, "medium"), (0.70, "medium"),
                                             (0.7001, "high")])
def test_tier_thresholds(score, tier):
    assert tier_for(score) == tier


@pytest.mark.safety
@pytest.mark.parametrize(
    ("flags", "tier"),
    [({}, "low"), ({"money_path": True}, "medium"), ({"schema_change": True}, "medium"),
     ({"infra_change": True}, "medium"), ({"money_path": True, "schema_change": True}, "high")],
)
def test_guardrails_only_raise(flags, tier):
    g, reasons = guardrail_tier(flags)
    assert g == tier and (bool(reasons) == (tier != "low"))
    assert max_tier("high", g) == "high"


def _change(**over):
    c = {"la": 10, "ld": 2, "nf": 1, "nd": 1, "ns": 1, "ent": 0.0, "ndev": 1, "age": 3.0, "nuc": 4, "aexp": 50}
    c.update(over)
    return c


def test_score_small_change_is_low_with_reasons():
    r = score_change(_change())
    assert r["fallback"] is False and r["model_version"] == "risk_lr_v1"
    assert r["final_tier"] == "low" and 0 <= r["score"] < 0.3 and len(r["reasons"]) == 3


def test_score_big_change_is_riskier():
    small = score_change(_change())["score"]
    big = score_change(_change(la=2500, ld=900, nf=40, nd=12, ns=4, ent=4.5, ndev=8, nuc=200))["score"]
    assert big > small


def test_guardrail_raises_final_tier():
    r = score_change(_change(money_path=True, schema_change=True))
    assert r["model_tier"] == "low" and r["final_tier"] == "high"


@pytest.mark.safety
def test_corrupt_or_missing_model_means_high(tmp_path):
    bad = tmp_path / "bad.joblib"
    bad.write_bytes(b"not a model")
    for path in (bad, tmp_path / "missing.joblib"):
        r = score_change(_change(), path)
        assert r["final_tier"] == "high" and r["fallback"] is True and r["score"] is None


@pytest.mark.safety
def test_missing_features_means_high():
    r = score_change({})
    assert r["final_tier"] == "high" and r["fallback"] is True


def test_committed_model_metrics_beat_random():
    m = json.loads((DEFAULT_MODEL.with_suffix("").with_suffix(".metrics.json")).read_text())
    assert m["lr"]["auc"] > 0.7 and m["lr"]["recall_at_20pct_effort"] > 0.4


@pytest.fixture(scope="module")
def graph():
    return ImportGraph(ROOT)


def test_import_graph_closure(graph):
    c = graph.closure("tests.integration.test_settlement_flow")
    assert {"app.settlement_job.main", "app.common.money", "app.recon_job.compute", "app.gate.main"} <= c
    assert "app.payments_api.main" not in graph.closure("tests.unit.test_recon_compute")
    assert graph.module_for_file("app/gate/checks.py") == "app.gate.checks"
    assert graph.module_for_file("docs/PLAN.md") is None


TESTS = ["tests/unit/test_recon_compute.py::test_a", "tests/unit/test_money.py::test_b",
         "tests/integration/test_api.py::test_c", "tests/smoke/test_invariants.py::test_d"]


def test_plan_full_suite_rules(graph):
    assert plan([], "high", TESTS, [], graph)["mode"] == "full"
    assert plan(["app/common/money.py"], "low", TESTS, [], graph)["mode"] == "full"
    assert plan(["requirements.txt"], "medium", TESTS, [], graph)["mode"] == "full"


def test_plan_selects_impacted_and_safety_within_budget(graph):
    hist = {t: {"duration_s": 1.0, "outcome": "passed"} for t in TESTS}
    p = plan(["app/recon_job/compute.py"], "low", TESTS, [TESTS[3]], graph, hist)
    assert p["mode"] == "heuristic"
    assert TESTS[0] in p["selected"] and TESTS[3] in p["selected"] and TESTS[2] not in p["selected"]


def test_plan_prefers_recent_failures_when_filling(graph):
    hist = {t: {"duration_s": 1.0, "outcome": "passed"} for t in TESTS}
    hist[TESTS[2]]["outcome"] = "failed"
    p = plan(["docs/PROGRESS.md"], "medium", TESTS * 1, [], graph, hist)  # budget 60% of 4 s → 2 tests
    assert TESTS[2] in p["selected"]
