"""Rebuild one corpus candidate as a real commit (for E7: silent mutants through the settlement canary).

    python -m ml.mutation.materialize --id mut-0011 --dest /tmp/wt-mut-0011 \
        --candidates ml/data/mutation/candidates.jsonl --corpus ml/data/mutation/corpus.jsonl

Creates a detached worktree at the candidate's recorded base commit, applies its edits, commits, and prints the
new commit sha. Deterministic: the same id always yields the same source change.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from ml.mutation.operators import Mutant, apply

ROOT = Path(__file__).resolve().parents[2]


def find(path: Path, cid: str) -> dict:
    for ln in path.read_text().splitlines():
        if ln.strip():
            row = json.loads(ln)
            if row["id"] == cid:
                return row
    raise LookupError(f"{cid} not in {path}")


def materialize(cand: dict, base: str, dest: Path, repo: Path = ROOT) -> str:
    def git(*a: str, cwd: Path) -> str:
        return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    git("worktree", "add", "-q", "--force", "--detach", str(dest), base, cwd=repo)
    m = Mutant.from_dict(cand)
    target = dest / m.file
    target.write_text(apply(target.read_text(encoding="utf-8"), m.edits), encoding="utf-8")
    git("-c", "user.name=SettleSafe mutation", "-c", "user.email=mutation@settlesafe.invalid", "commit", "-qam",
        f"{cand['kind']} {cand['id']}: {m.operator} in {m.file} ({m.description})", cwd=dest)
    return git("rev-parse", "HEAD", cwd=dest)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--dest", required=True)
    ap.add_argument("--candidates", default=str(ROOT / "ml/data/mutation/candidates.jsonl"))
    ap.add_argument("--corpus", default=str(ROOT / "ml/data/mutation/corpus.jsonl"))
    ap.add_argument("--repo", default=str(ROOT))
    args = ap.parse_args(argv)
    cand = find(Path(args.candidates), args.id)
    base = find(Path(args.corpus), args.id)["base"]
    print(materialize(cand, base, Path(args.dest), Path(args.repo)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
