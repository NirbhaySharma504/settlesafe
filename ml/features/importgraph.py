"""Static import graph of the repository (ast only, no imports executed)."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGES = ("app", "ci", "ml", "tests")


def module_name(path: Path, root: Path) -> str:
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: Path, modules: set[str]) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return set()
    found: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
        for n in names:
            # keep the longest prefix that is one of our modules (from a.b import c → a.b.c or a.b)
            while n and n not in modules:
                n = n.rpartition(".")[0]
            if n:
                found.add(n)
    return found


class ImportGraph:
    def __init__(self, root: Path):
        self.root = root
        files = [p for pkg in PACKAGES for p in (root / pkg).rglob("*.py") if ".venv" not in p.parts]
        self.path_of = {module_name(p, root): p for p in files}
        modules = set(self.path_of)
        self.edges = {m: _imports(p, modules) for m, p in self.path_of.items()}
        self._closure: dict[str, frozenset[str]] = {}
        # a package's __init__ is imported implicitly by its children
        for m in modules:
            parent = m.rpartition(".")[0]
            if parent in modules:
                self.edges[m].add(parent)

    def closure(self, module: str) -> frozenset[str]:
        if module in self._closure:
            return self._closure[module]
        seen, stack = set(), [module]
        while stack:
            m = stack.pop()
            if m in seen:
                continue
            seen.add(m)
            stack.extend(self.edges.get(m, ()))
        self._closure[module] = frozenset(seen)
        return self._closure[module]

    def module_for_file(self, rel_path: str) -> str | None:
        p = self.root / rel_path
        if p.suffix != ".py":
            return None
        try:
            return module_name(p, self.root)
        except ValueError:
            return None
