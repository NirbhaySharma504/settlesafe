"""Runtime configuration read from environment variables (PLAN §3.1).

Everything is read lazily through small helpers so tests can monkeypatch os.environ.
"""

from __future__ import annotations

import os

DEFAULT_DSN_FILE = "/vault/secrets/db"


def env_str(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    return default if value is None or value == "" else value


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"environment variable {name} must be an integer, got {raw!r}") from exc


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def service_name(default: str = "settlesafe") -> str:
    return env_str("SERVICE_NAME", default)


def git_sha() -> str:
    return env_str("GIT_SHA", "dev")


def build_number() -> str:
    return env_str("BUILD_NUMBER", "0")


def image_tag() -> str:
    return env_str("IMAGE_TAG", "local")


def window_minutes() -> int:
    return env_int("WINDOW_MINUTES", 2)


def lookback_minutes() -> int:
    return env_int("LOOKBACK_MINUTES", 60)


def page_size() -> int:
    return env_int("PAGE_SIZE", 200)


def dsn_file() -> str:
    return env_str("DATABASE_DSN_FILE", DEFAULT_DSN_FILE)
