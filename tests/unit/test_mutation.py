import ast
import random
from datetime import timedelta

import pytest

from ml.mutation import operators, oracle, refactors
from ml.mutation.operators import Edit, Source, apply, candidates

SAMPLE = '''"""Doc."""
from __future__ import annotations

import os
import sys

LIMIT = 200


def pages(rows: list[int], size: int = 3) -> list[list[int]]:
    """Split into pages."""
    out = []
    i = 0
    while i < len(rows):
        out.append(rows[i : i + size])
        i = i + size
    return out


def fee(gross: int) -> int:
    total = gross * 5
    if not gross >= 0:
        raise ValueError("neg")
    return (total + 999) // 1000


def label(x: int) -> str:
    name = "rupee"
    for _ in range(2):
        name = name + "s"
    return f"{x} {name}"

SQL = """SELECT 1 FROM transactions t WHERE t.merchant_id = 'm1' AND t.status = 'SUCCESS'
         AND t.settled_batch_id IS NULL"""
'''


def _run(src: str, fn: str, *args):
    ns: dict = {}
    exec(compile(src, "<m>", "exec"), ns)  # noqa: S102 (test-only, our own sample)
    return ns[fn](*args)


def test_apply_edits_in_any_order():
    assert apply("abcdef", [Edit(0, 1, "X"), Edit(4, 6, "YZ!")]) == "XbcdYZ!"
    assert apply("abc", [Edit(3, 3, "d")]) == "abcd"


def test_source_offsets_handle_multibyte():
    s = Source('x = "₹"\ny = 1\n')
    node = s.tree.body[1].value
    assert s.seg(*s.span(node)) == "1"


def test_candidates_cover_operators_and_all_parse():
    ms = candidates("app/common/money.py", SAMPLE)
    ops = {m.operator for m in ms}
    assert {"compare_flip", "arith_flip", "int_pm1", "drop_not", "early_break", "early_return",
            "float_coerce", "sql_clause"} <= ops
    for m in ms:
        ast.parse(apply(SAMPLE, m.edits))
    # docstrings, annotations and the default in a signature are never mutated
    assert all(m.line != 1 for m in ms)


def test_mutants_change_behaviour():
    ms = candidates("x.py", SAMPLE)
    flips = [m for m in ms if m.operator == "compare_flip" and "while" in SAMPLE.splitlines()[m.line - 1]]
    assert len(flips) == 1
    mutated = apply(SAMPLE, flips[0].edits)
    assert "while i <= len(rows)" in mutated
    assert _run(SAMPLE, "pages", [1, 2, 3]) == [[1, 2, 3]]
    assert _run(mutated, "pages", [1, 2, 3]) == [[1, 2, 3], []]  # off-by-one at the page boundary


def test_sql_clause_removal():
    ms = [m for m in candidates("x.py", SAMPLE) if m.operator == "sql_clause"]
    texts = {m.description: apply(SAMPLE, m.edits) for m in ms}
    assert "settled_batch_id IS NULL" not in texts["drop_unsettled_filter"]
    assert "'SUCCESS'" not in texts["drop_success_filter"]


def test_mutant_roundtrip():
    m = candidates("x.py", SAMPLE)[0]
    assert operators.Mutant.from_dict(m.to_dict()) == m


@pytest.mark.parametrize("kind", sorted(refactors.REFACTORS))
def test_refactors_preserve_behaviour(kind):
    path = {"add_test": "tests/unit/test_money.py"}.get(kind, "app/x.py")
    src = SAMPLE + ("\nBANNER_TEXT = 'SettleSafe — every paisa reconciled'\n" if kind == "banner_edit" else "")
    src = src.replace("import sys\n", "import sys\nfrom app.common.logging import log\n") if kind == "add_log_line" else src
    hits = 0
    for seed in range(5):
        m = refactors.REFACTORS[kind](path, Source(src), random.Random(seed))
        if m is None:
            continue
        hits += 1
        new = apply(src, m.edits)
        ast.parse(new)
        if kind not in ("add_log_line", "add_test", "banner_edit"):
            assert _run(new, "fee", 1234) == _run(src, "fee", 1234)
            assert _run(new, "pages", [1, 2, 3, 4]) == _run(src, "pages", [1, 2, 3, 4])
            assert _run(new, "label", 3) == _run(src, "label", 3)
    assert hits, f"{kind} found nothing to do"


def test_oracle_dataset_is_deterministic_and_realistic():
    a, b = oracle.dataset(), oracle.dataset()
    assert a == b and len(a) == oracle.N_TXNS + 60
    in_scope = [r for r in a if r[5] < oracle.SCOPE_END and r[5] >= oracle.SCOPE_END - timedelta(minutes=6)]
    assert len(in_scope) == oracle.N_TXNS  # > PAGE_SIZE: pagination is exercised
    assert any(r[3] % 200 for r in a)  # unlike test fixtures, amounts are not multiples of 200


def test_oracle_compare():
    ref = {"payouts": [("m1", "a"), ("m2", "b")], "settled_txns": 10}
    same = {"rcs": [0, 0], "snapshot": {"payouts": [("m2", "b"), ("m1", "a")], "settled_txns": 10}}
    assert oracle.compare(same, ref)["oracle_bad"] is False
    diff = {"rcs": [0, 0], "snapshot": {"payouts": [("m1", "a")], "settled_txns": 5}}
    r = oracle.compare(diff, ref)
    assert r["oracle_bad"] and r["detail"]["missing"] == 1 and not r["crashed"]
    crash = {"rcs": [1, 0], "snapshot": ref}
    assert oracle.compare(crash, ref)["crashed"] is True


def test_summary_counts():
    from ml.mutation.summary import summarise

    rows = [{"kind": "mutant", "operator": "a", "tests_all_pass": True, "oracle_bad": True},
            {"kind": "mutant", "operator": "a", "tests_all_pass": False, "oracle_bad": True},
            {"kind": "refactor", "operator": "b", "tests_all_pass": True, "oracle_bad": False},
            {"kind": "mutant", "operator": "a", "error": "boom"}]
    s = summarise(rows)
    a = s["by_operator"]["mutant:a"]
    assert (a["n"], a["silent"], a["tests_fail"], a["errors"]) == (3, 1, 1, 1)
    assert s["by_operator"]["refactor:b"]["clean"] == 1 and s["total"]["n"] == 4


def test_materialize_is_deterministic(tmp_path):
    import subprocess

    from ml.mutation.materialize import materialize
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "m.py").write_text("def f(a, b):\n    return a < b\n")
    for cmd in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True)
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    src = (repo / "m.py").read_text()
    i = src.index("<")
    cand = {"id": "mut-x", "kind": "mutant", "operator": "compare_flip", "file": "m.py", "line": 2,
            "description": "< → <=", "edits": [{"start": i, "end": i + 1, "text": "<="}]}
    materialize(cand, base, tmp_path / "w1", repo)
    assert (tmp_path / "w1" / "m.py").read_text() == "def f(a, b):\n    return a <= b\n"
