import io
import json

import pytest

from app.common import config, db
from app.common.logging import log


def test_env_helpers(monkeypatch):
    monkeypatch.setenv("X_INT", "42")
    monkeypatch.setenv("X_BOOL", "Yes")
    monkeypatch.setenv("X_EMPTY", "")
    assert config.env_int("X_INT", 1) == 42
    assert config.env_int("X_MISSING", 7) == 7
    assert config.env_bool("X_BOOL") is True
    assert config.env_bool("X_EMPTY", True) is True
    assert config.env_str("X_EMPTY", "d") == "d"
    monkeypatch.setenv("X_INT", "nope")
    with pytest.raises(ValueError):
        config.env_int("X_INT", 1)


def test_defaults_match_plan(monkeypatch):
    for name in ("WINDOW_MINUTES", "LOOKBACK_MINUTES", "PAGE_SIZE"):
        monkeypatch.delenv(name, raising=False)
    assert (config.window_minutes(), config.lookback_minutes(), config.page_size()) == (2, 60, 200)


def test_dsn_file_wins_over_env(tmp_path, monkeypatch):
    f = tmp_path / "db"
    f.write_text("postgresql://vault-user:pw@postgres:5432/settlesafe\n")
    monkeypatch.setenv("DATABASE_DSN_FILE", str(f))
    monkeypatch.setenv("DATABASE_URL", "postgresql://env/settlesafe")
    assert db.resolve_dsn() == "postgresql://vault-user:pw@postgres:5432/settlesafe"


def test_dsn_file_is_reread_each_time(tmp_path, monkeypatch):
    f = tmp_path / "db"
    monkeypatch.setenv("DATABASE_DSN_FILE", str(f))
    f.write_text("postgresql://user-v1@h/d")
    assert db.resolve_dsn().endswith("user-v1@h/d")
    f.write_text("postgresql://user-v2@h/d")  # Vault agent rotated the credentials
    assert db.resolve_dsn().endswith("user-v2@h/d")


def test_empty_dsn_file_falls_back_to_env(tmp_path, monkeypatch):
    f = tmp_path / "db"
    f.write_text("  \n")
    monkeypatch.setenv("DATABASE_DSN_FILE", str(f))
    monkeypatch.setenv("DATABASE_URL", "postgresql://env/settlesafe")
    assert db.resolve_dsn() == "postgresql://env/settlesafe"


def test_missing_dsn_raises(monkeypatch):
    monkeypatch.setenv("DATABASE_DSN_FILE", "/nonexistent/file")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(db.DsnNotConfigured):
        db.resolve_dsn()


def test_log_record_shape(monkeypatch):
    monkeypatch.setenv("SERVICE_NAME", "settlement")
    monkeypatch.setenv("GIT_SHA", "abc1234")
    monkeypatch.setenv("BUILD_NUMBER", "17")
    buf = io.StringIO()
    log("settlement.result", "done", stream=buf, records_expected=3, event="ignored")
    rec = json.loads(buf.getvalue())
    assert rec["event"] == {"dataset": "settlement.result"}
    assert rec["service"] == "settlement" and rec["git_sha"] == "abc1234" and rec["build_number"] == "17"
    assert rec["records_expected"] == 3 and rec["level"] == "info"
    assert rec["@timestamp"].endswith("Z")
    assert buf.getvalue().count("\n") == 1
