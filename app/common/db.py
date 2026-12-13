"""Database access: DSN resolution, pooled and one-off connections.

The DSN comes from the Vault-injected file (``/vault/secrets/db``) when it exists,
otherwise from ``DATABASE_URL``. ``FileDsnConnection`` re-reads the file for every
new physical connection, so rotated (dynamic) credentials are picked up without a
restart; the pool's ``max_lifetime`` makes sure old connections get replaced.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.common import config


class DsnNotConfigured(RuntimeError):
    pass


def resolve_dsn() -> str:
    path = config.dsn_file()
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            content = fh.read().strip()
        if content:
            return content
    dsn = config.env_str("DATABASE_URL")
    if not dsn:
        raise DsnNotConfigured(f"no database DSN: {path} missing/empty and DATABASE_URL unset")
    return dsn


class FileDsnConnection(psycopg.Connection):
    """Connection class that ignores the pool's conninfo and resolves the DSN every time."""

    @classmethod
    def connect(cls, conninfo: str = "", **kwargs):  # type: ignore[override]
        return super().connect(resolve_dsn(), **kwargs)


_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


def get_pool() -> ConnectionPool:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ConnectionPool(
                conninfo="",
                connection_class=FileDsnConnection,
                kwargs={"row_factory": dict_row, "autocommit": False},
                min_size=config.env_int("POOL_MIN", 1),
                max_size=config.env_int("POOL_MAX", 10),
                max_lifetime=config.env_float("POOL_MAX_LIFETIME", 1800.0),
                timeout=config.env_float("POOL_TIMEOUT", 10.0),
                name="settlesafe",
                open=True,
            )
        return _pool


def close_pool() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def pooled() -> Iterator[psycopg.Connection]:
    with get_pool().connection() as conn:
        yield conn


def connect(autocommit: bool = False) -> psycopg.Connection:
    """One-off connection for batch jobs (settlement, recon, gate, migrate)."""
    return psycopg.connect(resolve_dsn(), row_factory=dict_row, autocommit=autocommit)
