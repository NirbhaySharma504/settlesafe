"""Change features for a commit range (PLAN §4.8), computed from git.

    python -m ml.features.change --base <sha> --head HEAD --out change.json

Kamei/ApacheJIT metrics (approximations of the ApacheJIT definitions, computed the same way for every commit):
  la, ld   lines added / deleted            nf  files changed      nd  directories    ns  subsystems (top dir)
  ent      entropy of the change over files (bits)
  ndev     distinct earlier authors of the changed files     nuc  distinct earlier commits touching them
  age      mean days since each changed file was last touched   aexp  earlier commits by this author
SettleSafe flags (used by the guardrails, and as extra model features later):
  money_path, schema_change, deps_change, infra_change, test_ratio, n_funcs_changed
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath

MONEY_PATHS = ("app/settlement_job/", "app/recon_job/", "app/gate/", "app/common/money.py",
               "app/common/windows.py", "app/common/checksum.py")
SCHEMA_PATHS = ("app/common/schema.sql",)
DEPS_PATHS = ("requirements.txt", "requirements-dev.txt", "requirements-ml.txt", "pyproject.toml", "Dockerfile")
INFRA_PATHS = ("deploy/k8s/", "ansible/", "ci/Jenkinsfile")
BATCH_PATHS = ("app/common/", "app/settlement_job/", "app/recon_job/", "app/gate/")
JIT_FEATURES = ("la", "ld", "nf", "nd", "ns", "ent", "ndev", "age", "nuc", "aexp")
_FUNC_RE = re.compile(r"^[+-]\s*(async\s+def|def|class)\s+\w+", re.M)


@dataclass
class ChangeFeatures:
    base: str
    head: str
    files: list[str] = field(default_factory=list)
    la: int = 0
    ld: int = 0
    nf: int = 0
    nd: int = 0
    ns: int = 0
    ent: float = 0.0
    ndev: int = 0
    age: float = 0.0
    nuc: int = 0
    aexp: int = 0
    money_path: bool = False
    schema_change: bool = False
    deps_change: bool = False
    infra_change: bool = False
    batch_code: bool = False
    test_ratio: float = 0.0
    n_funcs_changed: int = 0

    def jit_vector(self) -> dict[str, float]:
        return {k: float(getattr(self, k)) for k in JIT_FEATURES}


def git(*args: str, cwd: str | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _matches(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p) for p in prefixes)


def entropy(changed_lines: list[int]) -> float:
    total = sum(changed_lines)
    if total <= 0:
        return 0.0
    return -sum((n / total) * math.log2(n / total) for n in changed_lines if n > 0)


def numstat(base: str, head: str, cwd: str | None = None) -> list[tuple[int, int, str]]:
    rows = []
    for line in git("diff", "--numstat", "-M", base, head, cwd=cwd).splitlines():
        added, deleted, path = line.split("\t", 2)
        if " => " in path:  # rename: keep the new path
            path = re.sub(r"\{[^}]* => ([^}]*)\}", r"\1", path).split(" => ")[-1].replace("//", "/")
        rows.append((0 if added == "-" else int(added), 0 if deleted == "-" else int(deleted), path))
    return rows


def history_metrics(files: list[str], base: str, author: str, head_time: int, cwd: str | None = None) -> dict:
    """ndev / nuc / age over the changed files' history before `base`, aexp for the author."""
    authors, commits, ages = set(), set(), []
    for f in files:
        log = git("log", "--format=%H|%ae|%ct", base, "--", f, cwd=cwd).splitlines()
        for i, entry in enumerate(log):
            sha, email, ts = entry.split("|")
            authors.add(email)
            commits.add(sha)
            if i == 0:
                ages.append(max(0.0, (head_time - int(ts)) / 86400))
    aexp = len(git("log", "--format=%H", f"--author={author}", base, cwd=cwd).splitlines()) if author else 0
    return {"ndev": len(authors), "nuc": len(commits), "age": sum(ages) / len(ages) if ages else 0.0, "aexp": aexp}


def compute(base: str, head: str = "HEAD", cwd: str | None = None) -> ChangeFeatures:
    rows = numstat(base, head, cwd)
    files = [p for _, _, p in rows]
    feats = ChangeFeatures(base=base, head=head, files=files)
    feats.la = sum(a for a, _, _ in rows)
    feats.ld = sum(d for _, d, _ in rows)
    feats.nf = len(files)
    feats.nd = len({str(PurePosixPath(p).parent) for p in files})
    feats.ns = len({p.split("/", 1)[0] for p in files})
    feats.ent = round(entropy([a + d for a, d, _ in rows]), 4)
    feats.money_path = any(_matches(p, MONEY_PATHS) for p in files)
    feats.schema_change = any(_matches(p, SCHEMA_PATHS) for p in files)
    feats.deps_change = any(_matches(p, DEPS_PATHS) for p in files)
    feats.infra_change = any(_matches(p, INFRA_PATHS) for p in files)
    feats.batch_code = any(_matches(p, BATCH_PATHS) for p in files)
    feats.test_ratio = round(sum(p.startswith("tests/") for p in files) / len(files), 4) if files else 0.0
    py_diff = git("diff", "-U0", base, head, "--", "*.py", cwd=cwd) if files else ""
    feats.n_funcs_changed = len(_FUNC_RE.findall(py_diff))
    author = git("log", "-1", "--format=%ae", head, cwd=cwd).strip()
    head_time = int(git("log", "-1", "--format=%ct", head, cwd=cwd).strip())
    for k, v in history_metrics(files, base, author, head_time, cwd).items():
        setattr(feats, k, round(v, 4) if isinstance(v, float) else v)
    return feats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    feats = asdict(compute(args.base, args.head))
    text = json.dumps(feats, indent=2)
    if args.out:
        with open(args.out, "w") as fh:
            fh.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
