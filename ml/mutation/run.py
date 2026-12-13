"""Evaluate candidates as real commits (PLAN §4.10): full test suite + payout oracle per candidate.

    python -m ml.mutation.run --candidates ml/data/mutation/candidates.jsonl --out ml/data/mutation/corpus.jsonl \
        --pg postgresql://postgres:ci@127.0.0.1:55499/postgres --jobs 2

Each candidate is applied in its own git worktree at the base commit and committed, so its change features
are computed exactly like a pipeline build's. Resumable: ids already in the corpus are skipped.
"""

from __future__ import annotations

import argparse
import ast
import json
import queue
import shutil
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from ml.features.change import compute
from ml.mutation import oracle
from ml.mutation.operators import Mutant, apply

ROOT = Path(__file__).resolve().parents[2]
_lock = threading.Lock()


def git(*args: str, cwd: Path | str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def failing_tests(junit: Path) -> tuple[list[str], int, int]:
    """(failed test ids, total, skipped)."""
    if not junit.exists():
        return [], 0, 0
    root = ET.parse(junit).getroot()
    failed, total, skipped = [], 0, 0
    for case in root.iter("testcase"):
        total += 1
        tags = {ch.tag for ch in case}
        if tags & {"failure", "error"}:
            cls = case.get("classname", "")
            failed.append(f"{cls.replace('.', '/')}.py::{case.get('name')}" if cls else case.get("name", ""))
        elif "skipped" in tags:
            skipped += 1
    return failed, total, skipped


def run_tests(wt: Path, test_db_url: str, timeout: float) -> tuple[int | str, list[str], int, int]:
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(wt), "TEST_DATABASE_URL": test_db_url,
           "PYTHONDONTWRITEBYTECODE": "1"}
    junit = wt / "junit.xml"
    rc, _ = oracle._run([sys.executable, "-m", "pytest", "-n", "2", "-q", "-p", "no:cacheprovider",
                         f"--junitxml={junit}", "tests"], str(wt), env, timeout)
    failed, total, skipped = failing_tests(junit)
    return rc, failed, total, skipped


def evaluate(cand: dict, base: str, work: Path, admin_url: str, slot: str, reference: dict,
             test_timeout: float) -> dict:
    t0 = time.monotonic()
    m = Mutant.from_dict(cand)
    wt = work / "wt" / cand["id"]
    if wt.exists():
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=ROOT, capture_output=True)
        shutil.rmtree(wt, ignore_errors=True)
    rec = {"id": cand["id"], "kind": cand["kind"], "operator": m.operator, "file": m.file, "line": m.line,
           "description": m.description, "base": base}
    try:
        with _lock:  # stale registrations (e.g. after a killed run) would make `worktree add` fail
            subprocess.run(["git", "worktree", "prune"], cwd=ROOT, capture_output=True)
            git("worktree", "add", "-q", "--force", "--detach", str(wt), base, cwd=ROOT)
        target = wt / m.file
        new = apply(target.read_text(encoding="utf-8"), m.edits)
        ast.parse(new)
        target.write_text(new, encoding="utf-8")
        git("-c", "user.name=SettleSafe mutation", "-c", "user.email=mutation@settlesafe.invalid", "commit", "-qam",
            f"{cand['kind']} {cand['id']}: {m.operator} in {m.file} ({m.description})", cwd=wt)
        feats = asdict(compute("HEAD~1", "HEAD", cwd=str(wt)))
        rec["change_features"] = {k: v for k, v in feats.items() if k not in ("base", "head")}
        test_db = oracle.recreate(admin_url, f"settlesafe_mut{slot}")  # conftest connects here to make worker DBs
        rc, failed, total, skipped = run_tests(wt, test_db, test_timeout)
        if skipped:  # integration tests must run: a skip would silently label a bad change "tests pass"
            raise RuntimeError(f"{skipped} tests skipped (test database unreachable?)")
        rec.update(pytest_rc=rc, failing_tests=failed, n_tests=total, tests_all_pass=(rc == 0))
        res = oracle.compare(oracle.evaluate(str(wt), admin_url, slot), reference)
        rec.update(oracle_bad=res["oracle_bad"], crashed=res["crashed"], oracle_detail=res["detail"])
    except Exception as exc:  # record and move on: one broken candidate must not stop the corpus
        rec.update(error=f"{type(exc).__name__}: {str(exc)[:300]}")
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=ROOT, capture_output=True)
        shutil.rmtree(wt, ignore_errors=True)
    rec["seconds"] = round(time.monotonic() - t0, 1)
    return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", default=str(ROOT / "ml/data/mutation/candidates.jsonl"))
    ap.add_argument("--out", default=str(ROOT / "ml/data/mutation/corpus.jsonl"))
    ap.add_argument("--pg", required=True, help="admin DSN (superuser) of a scratch PostgreSQL")
    ap.add_argument("--work", default=str(ROOT / "ml/data/mutation"))
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--test-timeout", type=float, default=300)
    args = ap.parse_args(argv)

    work, out = Path(args.work), Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    base = git("rev-parse", "HEAD", cwd=ROOT).strip()
    if git("status", "--porcelain", "--untracked-files=no", cwd=ROOT).strip():
        print("run: the base checkout has uncommitted changes; commit them first", file=sys.stderr)
        return 2
    cands = [json.loads(ln) for ln in open(args.candidates)]
    done = {json.loads(ln)["id"] for ln in open(out)} if out.exists() else set()
    todo = [c for c in cands if c["id"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"run: base {base[:7]}, {len(cands)} candidates, {len(done)} done, {len(todo)} to go", flush=True)

    oracle.build_template(args.pg)
    reference = oracle.evaluate(str(ROOT), args.pg, "ref")
    if any(rc != 0 for rc in reference["rcs"]) or reference["snapshot"] is None:
        print(f"run: the clean code fails the oracle: {reference}", file=sys.stderr)
        return 2
    ref = reference["snapshot"]
    print(f"run: reference = {len(ref['payouts'])} payouts, {ref['settled_txns']} txns settled", flush=True)

    slots: queue.Queue[str] = queue.Queue()
    for j in range(args.jobs):
        slots.put(str(j))
    counter = {"n": 0}

    def job(c: dict) -> None:
        slot = slots.get()
        try:
            rec = evaluate(c, base, work, args.pg, slot, ref, args.test_timeout)
        finally:
            slots.put(slot)
        with _lock:
            with open(out, "a") as fh:
                fh.write(json.dumps(rec) + "\n")
            counter["n"] += 1
            flag = ("ERROR " + rec["error"]) if "error" in rec else (
                f"tests {'pass' if rec['tests_all_pass'] else 'FAIL(' + str(len(rec['failing_tests'])) + ')'}"
                f" oracle {'BAD' if rec['oracle_bad'] else 'ok'}")
            print(f"[{counter['n']}/{len(todo)}] {rec['id']} {rec['operator']} {rec['file']}: {flag} "
                  f"({rec['seconds']}s)", flush=True)

    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        list(ex.map(job, todo))
    subprocess.run(["git", "worktree", "prune"], cwd=ROOT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
