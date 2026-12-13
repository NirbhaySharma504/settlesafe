import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ci.scripts import post_event, ship_junit, zero_downtime_check

JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.unit.test_money" name="test_a" time="0.012"/>
  <testcase classname="tests.unit.test_money" name="test_b" time="0.5"><failure message="x"/></testcase>
  <testcase classname="tests.smoke.test_invariants" name="test_c" time="0"><skipped/></testcase>
</testsuite></testsuites>"""


@pytest.fixture
def server():
    """Tiny HTTP server: records POST bodies and serves /version with a sha that switches after N calls."""
    state = {"posts": [], "calls": 0, "switch_after": 3}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            state["posts"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def do_GET(self):
            state["calls"] += 1
            sha = "new1234" if state["calls"] > state["switch_after"] else "old1234"
            body = json.dumps({"git_sha": sha}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", state
    srv.shutdown()


def test_build_event_shape():
    ev = post_event.build_event("ci.build", {"build_number": "7", "event": "x"})
    assert ev["event"] == {"dataset": "ci.build"} and ev["service"] == "jenkins"
    assert ev["build_number"] == "7" and ev["@timestamp"].endswith("Z")


def test_post_sends_and_never_raises(server):
    url, state = server
    assert post_event.post([{"a": 1}, {"b": 2}], url=url) == 2
    assert state["posts"] == [{"a": 1}, {"b": 2}]
    assert post_event.post([{"a": 1}], url="http://127.0.0.1:1", timeout=0.5) == 0


def test_post_event_cli_parses_values(server, monkeypatch, capsys):
    url, state = server
    monkeypatch.setenv("LOGSTASH_HTTP", url)
    post_event.main(["ci.deploy", "build_number=5", "verdict=pass", 'checks={"x": 1}'])
    sent = state["posts"][0]
    assert sent["build_number"] == 5 and sent["verdict"] == "pass" and sent["checks"] == {"x": 1}


def test_parse_junit(tmp_path):
    f = tmp_path / "junit.xml"
    f.write_text(JUNIT)
    rows = ship_junit.parse_junit(str(f))
    assert [r["outcome"] for r in rows] == ["passed", "failed", "skipped"]
    assert rows[0]["test_id"] == "tests/unit/test_money.py::test_a" and rows[1]["duration_s"] == 0.5


def test_ship_junit_missing_file_is_not_an_error(tmp_path):
    assert ship_junit.main([str(tmp_path / "nope.xml")]) == 0


def test_zero_downtime_reaches_target(server):
    url, _ = server
    r = zero_downtime_check.run(url, "new1234", timeout_s=10, interval=0.01, settle_s=0.1)
    assert r["reached"] and r["errors"] == 0 and set(r["versions_seen"]) == {"old1234", "new1234"}


def test_zero_downtime_counts_errors():
    r = zero_downtime_check.run("http://127.0.0.1:1", "x", timeout_s=0.3, interval=0.05)
    assert not r["reached"] and r["errors"] >= 1


def test_zero_downtime_stop_file(server, tmp_path):
    url, _ = server
    stop = tmp_path / "stop"
    import threading

    threading.Timer(0.3, stop.touch).start()
    r = zero_downtime_check.run(url, "new1234", timeout_s=10, interval=0.01, settle_s=0.01, stop_file=str(stop))
    assert r["reached"] and r["errors"] == 0 and r["duration_s"] >= 0.3
