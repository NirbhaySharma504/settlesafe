"""Seed data: 50 merchants, 5 per settlement bucket (bucket = (n - 1) % 10)."""

from __future__ import annotations

import psycopg

MERCHANT_COUNT = 50

_SHOPS = [
    "Kirana Store", "Chai Point", "Medical Hall", "Book Depot", "Sweet House",
    "Mobile Hub", "Fresh Mart", "Tailors", "Auto Works", "Dhaba",
]
_CITIES = ["Bengaluru", "Pune", "Jaipur", "Kochi", "Indore"]


def merchant_rows(count: int = MERCHANT_COUNT) -> list[tuple[str, str, str, int]]:
    rows = []
    for n in range(1, count + 1):
        mid = f"m{n:03d}"
        name = f"{_CITIES[(n - 1) // 10 % len(_CITIES)]} {_SHOPS[(n - 1) % len(_SHOPS)]}"
        rows.append((mid, name, f"{mid}@settlesafe", (n - 1) % 10))
    return rows


def merchant_ids(count: int = MERCHANT_COUNT) -> list[str]:
    return [r[0] for r in merchant_rows(count)]


def seed_merchants(conn: psycopg.Connection, count: int = MERCHANT_COUNT) -> int:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO merchants (merchant_id, name, vpa, bucket) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (merchant_id) DO NOTHING",
            merchant_rows(count),
        )
    return count
