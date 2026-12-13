"""Safety set: invariants that run on every build, whatever the risk tier."""

import ast
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.common import money
from app.common.checksum import idempotency_key
from app.gate import baseline, checks
from app.recon_job import compute

pytestmark = pytest.mark.safety
ROOT = Path(__file__).resolve().parents[2]


def test_money_ledger_balances_for_random_grosses():
    rng = random.Random(816)
    for _ in range(2000):
        gross = rng.randint(0, 10**12)
        _, fee, net = money.split(gross)
        assert fee + net == gross and 0 <= fee <= gross and net >= 0


def test_fee_is_monotonic():
    prev = -1
    for gross in range(0, 10_000):
        fee = money.fee_for(gross)
        assert fee >= prev
        prev = fee


def test_two_fee_implementations_agree():
    rng = random.Random(42)
    for _ in range(5000):
        g = rng.randint(0, 10**9)
        assert money.fee_for(g) == compute.fee_paise(g)


def test_idempotency_key_stable_across_calls():
    s = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    assert idempotency_key("m001", s, s + timedelta(minutes=2)) == idempotency_key("m001", s, s + timedelta(minutes=2))


def test_gate_fails_when_processed_less_than_expected():
    r = {"records_expected": 240, "records_processed": 200, "amount_expected_paise": 1,
         "amount_settled_paise": 1, "checksum_expected": "a", "checksum_actual": "a", "duplicate_payouts": 0}
    c = checks.self_checks(r)
    c["recon"] = checks.recon_check({"passed": True, "result": {}})
    assert checks.verdict(c) == "fail"


def test_gate_never_passes_without_recon():
    r = {"records_expected": 1, "records_processed": 1, "amount_expected_paise": 1,
         "amount_settled_paise": 1, "checksum_expected": "a", "checksum_actual": "a", "duplicate_payouts": 0}
    c = checks.self_checks(r)
    c["recon"] = checks.recon_check(None)
    assert checks.verdict(c) == "fail"


def test_zero_volume_is_never_silently_ok():
    assert baseline.evaluate(0, [240] * 30)["pass"] is False


FORBIDDEN_FOR_RECON = {"app.settlement_job", "app.common.money", "app.common.windows"}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names)
    return found


def test_recon_is_independent_of_settlement_code():
    for path in (ROOT / "app" / "recon_job").glob("*.py"):
        bad = {m for m in _imports(path) if any(m == f or m.startswith(f + ".") for f in FORBIDDEN_FOR_RECON)}
        assert not bad, f"{path.name} imports {bad}: recon must recompute independently"


def test_money_paths_use_no_float_literals():
    for rel in ("app/common/money.py", "app/settlement_job/main.py", "app/recon_job/compute.py"):
        tree = ast.parse((ROOT / rel).read_text())
        floats = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, float)]
        assert not floats, f"float literal(s) {floats} in money path {rel}"
