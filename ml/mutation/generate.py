"""Generate mutation + refactor candidates (PLAN §4.10).

    python -m ml.mutation.generate --mutants 300 --refactors 150 --out ml/data/mutation/candidates.jsonl
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

from ml.mutation import operators
from ml.mutation.refactors import REFACTORS, TEST_SNIPPETS

ROOT = Path(__file__).resolve().parents[2]
# share of the mutant budget per file: weighted to the money path, where silent bugs cost money
MUTANT_SHARE = {
    "app/settlement_job/main.py": 0.30, "app/common/money.py": 0.07, "app/common/windows.py": 0.06,
    "app/common/checksum.py": 0.03, "app/recon_job/compute.py": 0.08, "app/recon_job/main.py": 0.07,
    "app/gate/main.py": 0.08, "app/gate/checks.py": 0.05, "app/gate/baseline.py": 0.04,
    "app/payments_api/main.py": 0.08, "app/txn_generator/main.py": 0.04, "app/common/config.py": 0.03,
    "app/common/db.py": 0.02, "app/common/seed.py": 0.02, "app/common/migrate.py": 0.01, "app/common/logging.py": 0.02,
}
REFACTOR_FILES = [*MUTANT_SHARE, *TEST_SNIPPETS]


def _round_robin(cands: list[operators.Mutant], k: int, rng: random.Random) -> list[operators.Mutant]:
    by_op: dict[str, list] = defaultdict(list)
    for c in cands:
        by_op[c.operator].append(c)
    for lst in by_op.values():
        rng.shuffle(lst)
    out, ops = [], sorted(by_op)
    while len(out) < k and any(by_op.values()):
        for op in ops:
            if by_op[op] and len(out) < k:
                out.append(by_op[op].pop())
    return out


def generate(root: Path, n_mutants: int, n_refactors: int, seed: int = 816) -> list[dict]:
    rng = random.Random(seed)
    rows: list[dict] = []
    for path, share in MUTANT_SHARE.items():
        text = (root / path).read_text(encoding="utf-8")
        picked = _round_robin(operators.candidates(path, text), max(1, round(share * n_mutants)), rng)
        rows += [{"kind": "mutant", **m.to_dict()} for m in picked]
    seen = set()
    kinds = sorted(REFACTORS)
    tries = 0
    refs: list[dict] = []
    while len(refs) < n_refactors and tries < n_refactors * 40:
        tries += 1
        kind = kinds[len(refs) % len(kinds)] if tries % 7 else rng.choice(kinds)
        path = rng.choice(REFACTOR_FILES)
        text = (root / path).read_text(encoding="utf-8")
        m = REFACTORS[kind](path, operators.Source(text), rng)
        if m is None:
            continue
        key = (m.file, m.edits)
        if key in seen:
            continue
        seen.add(key)
        refs.append({"kind": "refactor", **m.to_dict()})
    rows += refs
    for i, r in enumerate(rows):
        r["id"] = f"{'mut' if r['kind'] == 'mutant' else 'ref'}-{i:04d}"
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mutants", type=int, default=300)
    ap.add_argument("--refactors", type=int, default=150)
    ap.add_argument("--seed", type=int, default=816)
    ap.add_argument("--out", default=str(ROOT / "ml/data/mutation/candidates.jsonl"))
    args = ap.parse_args(argv)
    rows = generate(ROOT, args.mutants, args.refactors, args.seed)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    counts: dict[str, int] = defaultdict(int)
    for r in rows:
        counts[f"{r['kind']}:{r['operator']}"] += 1
    print(json.dumps({"total": len(rows), **dict(sorted(counts.items()))}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
