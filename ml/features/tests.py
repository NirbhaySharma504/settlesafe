"""Per-(change, test) features for the test-failure model (PLAN §4.9)."""

from __future__ import annotations

from collections import deque

from ml.features.importgraph import ImportGraph

FAR = 99
FEATURES = ("import_distance", "direct_import", "same_package", "test_unit", "test_integration", "test_smoke",
            "duration_s", "fail_rate_50", "runs_since_last_fail", "cofail_rate", "la", "ld", "nf")


def test_module(test_id: str) -> str:
    return test_id.split("::", 1)[0].removesuffix(".py").replace("/", ".")


def distance(graph: ImportGraph, src: str, targets: set[str]) -> int:
    """Shortest import-path length from module `src` to any module in `targets` (FAR if unreachable)."""
    if not targets:
        return FAR
    seen, q = {src}, deque([(src, 0)])
    while q:
        m, d = q.popleft()
        if m in targets:
            return d
        for n in graph.edges.get(m, ()):
            if n not in seen:
                seen.add(n)
                q.append((n, d + 1))
    return FAR


def package(module: str) -> str:
    parts = module.split(".")
    return parts[1] if parts[0] == "tests" and len(parts) > 2 else (parts[1] if parts[0] == "app" and len(parts) > 1
                                                                    else parts[0])


def rows_for_change(graph: ImportGraph, changed_files: list[str], tests: list[str], change: dict,
                    history: dict[str, dict] | None = None,
                    cofail: dict[tuple[str, str], float] | None = None) -> list[dict]:
    history, cofail = history or {}, cofail or {}
    changed = {m for m in (graph.module_for_file(f) for f in changed_files) if m}
    changed_pkgs = {package(m) for m in changed}
    out = []
    for t in tests:
        tm = test_module(t)
        h = history.get(t, {})
        kind = t.split("/")[1] if t.startswith("tests/") else "unit"
        d = distance(graph, tm, changed)
        test_pkg_hint = tm.split(".")[-1].removeprefix("test_")
        out.append({
            "test_id": t,
            "import_distance": d,
            "direct_import": int(d == 1),
            "same_package": int(any(p in test_pkg_hint or test_pkg_hint in p for p in changed_pkgs)),
            "test_unit": int(kind == "unit"), "test_integration": int(kind == "integration"),
            "test_smoke": int(kind == "smoke"),
            "duration_s": float(h.get("duration_s", 1.0)),
            "fail_rate_50": float(h.get("fail_rate_50", 0.0)),
            "runs_since_last_fail": float(h.get("runs_since_last_fail", 50)),
            "cofail_rate": max((cofail.get((m, t), 0.0) for m in changed), default=0.0),
            "la": float(change.get("la", 0)), "ld": float(change.get("ld", 0)), "nf": float(change.get("nf", 0)),
        })
    return out
