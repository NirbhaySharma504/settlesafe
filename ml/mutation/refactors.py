"""Behaviour-preserving refactors (PLAN §4.10): the "good" commits of the corpus."""

from __future__ import annotations

import ast
import random

from ml.mutation.operators import Edit, Mutant, Source

COMMENTS = ("# keep this step separate: it is easier to read in the logs",
            "# note: amounts are integer paise throughout",
            "# see PLAN for the contract this follows",
            "# order matters here")
BANNERS = ("SettleSafe — every paisa reconciled", "SettleSafe — settlements you can trust",
           "SettleSafe — reconciled, every window", "SettleSafe — money that adds up")


def _functions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]


def rename_local(path: str, src: Source, rng: random.Random) -> Mutant | None:
    funcs = _functions(src.tree)
    rng.shuffle(funcs)
    for fn in funcs:
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs + fn.args.posonlyargs}
        declared = {n for s in ast.walk(fn) if isinstance(s, ast.Global | ast.Nonlocal) for n in s.names}
        stores = sorted({n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
                        - params - declared)
        if not stores:
            continue
        name = rng.choice(stores)
        new = f"{name}_value" if not name.endswith("_value") else f"{name}2"
        used = {n.id for n in ast.walk(src.tree) if isinstance(n, ast.Name)}
        if new in used:
            continue
        edits = [Edit(*src.span(n), new) for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == name]
        return Mutant(path, "rename_local", fn.lineno, tuple(edits), f"rename {name} -> {new} in {fn.name}")
    return None


def add_comment(path: str, src: Source, rng: random.Random) -> Mutant | None:
    stmts = [s for f in _functions(src.tree) for s in f.body if not isinstance(s, ast.Expr)]
    if not stmts:
        return None
    s = rng.choice(stmts)
    pos = src.starts[s.lineno - 1]
    return Mutant(path, "add_comment", s.lineno, (Edit(pos, pos, f"{src.indent_of(s)}{rng.choice(COMMENTS)}\n"),),
                  "add a comment")


def add_docstring(path: str, src: Source, rng: random.Random) -> Mutant | None:
    funcs = [f for f in _functions(src.tree) if not (isinstance(f.body[0], ast.Expr)
                                                     and isinstance(getattr(f.body[0], "value", None), ast.Constant))]
    if not funcs:
        return None
    f = rng.choice(funcs)
    pos = src.starts[f.body[0].lineno - 1]
    words = f.name.strip("_").replace("_", " ")
    return Mutant(path, "add_docstring", f.lineno, (Edit(pos, pos, f'{src.indent_of(f.body[0])}"""{words.capitalize()}."""\n'),),
                  f"docstring for {f.name}")


def extract_constant(path: str, src: Source, rng: random.Random) -> Mutant | None:
    consts = [n for f in _functions(src.tree) for n in ast.walk(f)
              if isinstance(n, ast.Constant) and type(n.value) is int and n.value not in (0, 1, -1)]
    if not consts:
        return None
    c = rng.choice(consts)
    name = f"_N_{abs(c.value)}"
    if name in src.text:
        return None
    body = src.tree.body
    last_import = max((s.end_lineno for s in body if isinstance(s, ast.Import | ast.ImportFrom)), default=0)
    pos = src.starts[last_import] if last_import else 0
    return Mutant(path, "extract_constant", c.lineno,
                  (Edit(pos, pos, f"\n{name} = {c.value}\n"), Edit(*src.span(c), name)), f"extract {c.value} -> {name}")


def reorder_imports(path: str, src: Source, rng: random.Random) -> Mutant | None:
    body = src.tree.body
    pairs = [(a, b) for a, b in zip(body, body[1:], strict=False)
             if isinstance(a, ast.Import | ast.ImportFrom) and isinstance(b, ast.Import | ast.ImportFrom)
             and a.lineno == a.end_lineno and b.lineno == b.end_lineno and b.lineno == a.lineno + 1
             and not (isinstance(a, ast.ImportFrom) and a.module == "__future__")]
    if not pairs:
        return None
    a, b = rng.choice(pairs)
    la, lb = src.lines[a.lineno - 1], src.lines[b.lineno - 1]
    return Mutant(path, "reorder_imports", a.lineno,
                  (Edit(src.starts[a.lineno - 1], src.starts[b.lineno], lb + la),), "swap two imports")


def add_log_line(path: str, src: Source, rng: random.Random) -> Mutant | None:
    if "from app.common.logging import log" not in src.text:
        return None
    funcs = [f for f in _functions(src.tree) if f.body and not f.name.startswith("_")]
    if not funcs:
        return None
    f = rng.choice(funcs)
    first = f.body[0]
    if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant):
        if len(f.body) < 2:
            return None
        first = f.body[1]
    pos = src.starts[first.lineno - 1]
    line = f'{src.indent_of(first)}log("debug.trace", "{f.name} called", level="debug")\n'
    return Mutant(path, "add_log_line", first.lineno, (Edit(pos, pos, line),), f"debug log in {f.name}")


def banner_edit(path: str, src: Source, rng: random.Random) -> Mutant | None:
    for n in ast.walk(src.tree):
        if (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "BANNER_TEXT" for t in n.targets)
                and isinstance(n.value, ast.Constant)):
            new = rng.choice([b for b in BANNERS if b != n.value.value])
            return Mutant(path, "banner_edit", n.lineno, (Edit(*src.span(n.value), repr(new)),), "banner text")
    return None


TEST_SNIPPETS = {
    "tests/unit/test_money.py": "\n\ndef test_refactor_fee_of_zero_{i}():\n    assert money.fee_for(0) == 0\n",
    "tests/unit/test_gate_logic.py": "\n\ndef test_refactor_median_single_{i}():\n    assert baseline.median([7]) == 7.0\n",
}


def add_test(path: str, src: Source, rng: random.Random) -> Mutant | None:
    snippet = TEST_SNIPPETS.get(path)
    if snippet is None:
        return None
    pos = len(src.text)
    return Mutant(path, "add_test", len(src.lines), (Edit(pos, pos, snippet.format(i=rng.randint(1000, 9999))),),
                  "add a test")


REFACTORS = {"rename_local": rename_local, "add_comment": add_comment, "add_docstring": add_docstring,
             "extract_constant": extract_constant, "reorder_imports": reorder_imports,
             "add_log_line": add_log_line, "banner_edit": banner_edit, "add_test": add_test}
