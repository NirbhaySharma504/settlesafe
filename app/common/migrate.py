"""Apply the schema, seed merchants and (optionally) create/rotate the app login.

Run by the ``db-migrate`` Job with superuser credentials:

    python -m app.common.migrate

If ``APP_DB_USER`` and ``APP_DB_PASSWORD`` are set, a LOGIN role is created (or its
password updated) and made a member of ``settlesafe_rw``.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import psycopg
from psycopg import sql

from app.common import config, db
from app.common.logging import log
from app.common.seed import seed_merchants

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def apply_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))


def ensure_app_user(conn: psycopg.Connection, user: str, password: str) -> None:
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,)).fetchone()
    if exists:
        conn.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
            sql.Identifier(user), sql.Literal(password)))
    else:
        conn.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {} IN ROLE settlesafe_rw").format(
            sql.Identifier(user), sql.Literal(password)))
    conn.execute(sql.SQL("GRANT settlesafe_rw TO {}").format(sql.Identifier(user)))


def migrate(conn: psycopg.Connection) -> dict:
    apply_schema(conn)
    seeded = seed_merchants(conn)
    user, password = config.env_str("APP_DB_USER"), config.env_str("APP_DB_PASSWORD")
    if user and password:
        ensure_app_user(conn, user, password)
    return {"merchants": seeded, "app_user": user or None}


def main() -> int:
    deadline = time.monotonic() + config.env_int("MIGRATE_WAIT_SECONDS", 120)
    while True:
        try:
            conn = db.connect(autocommit=True)
            break
        except psycopg.OperationalError as exc:
            if time.monotonic() > deadline:
                log("app.migrate", "database not reachable", level="error", error=str(exc))
                return 1
            time.sleep(2)
    with conn:
        info = migrate(conn)
    log("app.migrate", "schema applied", **info)
    return 0


if __name__ == "__main__":
    sys.exit(main())
