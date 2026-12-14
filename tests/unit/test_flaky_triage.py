import os
import subprocess
import sys
from pathlib import Path

import pytest

from ci.scripts import flaky, ship_junit, triage

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- triage

@pytest.mark.parametrize("log, label", [
    ("Get https://registry-1.docker.io/v2/: net/http: TLS handshake timeout", "infra"),
    ("toomanyrequests: You have reached your pull rate limit", "infra"),
    ("Cannot connect to the Docker daemon at unix:///var/run/docker.sock", "infra"),
    ("The connection to the server 127.0.0.1:6443 was refused", "infra"),
    ("container ci-1-postgres-1 exited (137): OOMKilled", "infra"),
    ("FAILED tests/unit/test_money.py::test_fee - assert 5 == 6\n=== 1 failed, 200 passed in 9s ===", "test"),
    ("app/x.py:3:1: F401 `os` imported but unused\nFound 1 error.", "code"),
    ("", "code"),
])
def test_triage_labels(log, label):
    assert triage.classify(log)[0] == label


def test_failing_test_whose_output_mentions_a_timeout_is_still_a_test_failure():
    log = "E   AssertionError: 'TLS handshake timeout' not retried\nFAILED tests/unit/test_x.py::test_retry - Asser"
    assert triage.classify(log)[0] == "test"


def test_crashed_worker_is_infra_even_with_failed_lines():
    log = "[gw1] node down: Not properly terminated\nFAILED tests/unit/test_x.py::test_a - worker 'gw1' crashed"
    assert triage.classify(log)[0] == "infra"


def test_triage_cli_prints_only_the_label(tmp_path, capsys):
    f = tmp_path / "push-1.log"
    f.write_text("unexpected EOF\n")
    assert triage.main([str(f)]) == 0
    assert capsys.readouterr().out == "infra\n"
    assert triage.main([str(tmp_path / "missing.log")]) == 0
    assert capsys.readouterr().out == "code\n"


# --------------------------------------------------------------------------- flaky detection + quarantine

def _runs(test, pattern):
    return [{"test_id": test, "flaky": c == "F"} for c in pattern]


def test_flip_rate_rule():
    runs = _runs("a", "F" + "." * 10 + "F") + _runs("b", "F" + "." * 40) + _runs("c", "." * 30 + "FFFF")
    found = flaky.detect(runs)
    assert set(found) == {"a"}  # b flaked once; c's flakes are older than its last 30 runs
    assert found["a"] == {"flakes": 2, "runs": 12, "flip_rate": 0.167}


def test_rate_threshold():
    assert flaky.detect(_runs("a", "FF" + "." * 28)) == {"a": {"flakes": 2, "runs": 30, "flip_rate": 0.067}}
    assert flaky.detect(_runs("a", "FF" + "." * 28), threshold=0.1) == {}


def test_manual_list_parsing(tmp_path):
    f = tmp_path / "q.yml"
    f.write_text("# comment\nquarantine:\n  - tests/unit/test_x.py::test_a  # slow network\n"
                 "#  - tests/unit/test_x.py::test_off\n  - tests/unit/test_x.py::test_b\n")
    assert flaky.load_manual(f) == {"tests/unit/test_x.py::test_a": "slow network",
                                    "tests/unit/test_x.py::test_b": "manual"}
    assert flaky.load_manual(tmp_path / "missing.yml") == {}
    assert flaky.load_manual(ROOT / "ci/quarantine.yml") == {}  # the committed list starts empty


def test_safety_tests_are_never_quarantined():
    out = flaky.quarantine({"m": "manual"}, {"auto": {"flakes": 3, "runs": 9}, "safe": {"flakes": 5, "runs": 9}},
                           safety={"safe"})
    assert list(out["quarantined"]) == ["auto", "m"]
    assert out["kept_blocking_safety"] == ["safe"]


def test_es_down_falls_back_to_the_manual_list(tmp_path, monkeypatch):
    monkeypatch.setattr("ci.select_tests.collect", lambda marker=None: [])
    manual = tmp_path / "q.yml"
    manual.write_text("quarantine:\n  - tests/unit/test_x.py::test_a\n")
    out = tmp_path / "quarantine.txt"
    assert flaky.main(["--es", "http://127.0.0.1:1", "--manual", str(manual), "--out", str(out)]) == 0
    assert out.read_text() == "tests/unit/test_x.py::test_a\n"


# --------------------------------------------------------------------------- shipping + the conftest hooks

def test_ship_junit_marks_rerun_passes_as_flaky(tmp_path, monkeypatch):
    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuites><testsuite><testcase classname="tests.unit.test_x" name="test_a" time="1"/>'
                     '<testcase classname="tests.unit.test_x" name="test_b" time="1"><failure/></testcase>'
                     '<testcase classname="tests.unit.test_x" name="test_c" time="1"/></testsuite></testsuites>')
    log = tmp_path / "reruns.txt"
    log.write_text("tests/unit/test_x.py::test_a\ntests/unit/test_x.py::test_b\n")
    sent = []
    monkeypatch.setattr(ship_junit, "post", lambda events: sent.extend(events) or len(events))
    ship_junit.main([str(junit), "--flaky-log", str(log), "--quarantined"])
    assert [(e["flaky"], e["quarantined"]) for e in sent] == [(True, True), (False, True), (False, True)]


SEED = "tests/flaky_seed/test_cold_cache.py"


def _pytest(tmp_path, **env):
    # the CI sets these for the outer run; the inner run must only see what the test passes
    base = {k: v for k, v in os.environ.items()
            if k not in ("FLAKY_SEED", "FLAKY_LOG", "QUARANTINE_FILE", "QUARANTINE_MODE")}
    return subprocess.run([sys.executable, "-m", "pytest", SEED, "-q", "-p", "no:cacheprovider", "--reruns", "1",
                           "--junitxml", str(tmp_path / "j.xml")],
                          cwd=ROOT, capture_output=True, text=True, env={**base, **env})


def test_seeded_flaky_tests_fail_then_pass_and_are_logged(tmp_path):
    log = tmp_path / "reruns.txt"
    r = _pytest(tmp_path, FLAKY_SEED="1", FLAKY_LOG=str(log))
    assert r.returncode == 0, r.stdout
    assert "3 rerun" in r.stdout
    assert sorted(set(log.read_text().split())) == sorted(
        f"{SEED}::{n}" for n in ("test_fee_table_cache_lookup_is_fast", "test_merchant_cache_lookup_is_fast",
                                 "test_vpa_cache_lookup_is_fast"))


def test_quarantine_file_excludes_or_selects(tmp_path):
    q = tmp_path / "q.txt"
    q.write_text(f"{SEED}::test_vpa_cache_lookup_is_fast\n")
    excluded = _pytest(tmp_path, QUARANTINE_FILE=str(q), QUARANTINE_MODE="exclude")
    assert "2 passed, 1 deselected" in excluded.stdout
    only = _pytest(tmp_path, QUARANTINE_FILE=str(q), QUARANTINE_MODE="only")
    assert "1 passed, 2 deselected" in only.stdout
