"""Mutation operators (PLAN §4.10): find nodes with `ast`, splice the source text at exact offsets.

Every candidate is an `Edit(start, end, text)` on the file's text (character offsets), so a mutant is a
one- or two-line diff like a real commit. `apply` checks the result still parses.
"""

from __future__ import annotations

import ast
import re
from dataclasses import asdict, dataclass

MONEY_FILES = ("app/common/money.py", "app/settlement_job/main.py", "app/recon_job/compute.py",
               "app/recon_job/main.py")
COMPARE_FLIP = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "=="}
ARITH_FLIP = {"+": "-", "-": "+", "//": "/", "/": "//"}
_COMPARE_RE = re.compile(r"<=|>=|==|!=|<|>")
_ARITH_RE = re.compile(r"//|/|\+|-")
SQL_CLAUSES = (
    ("drop_unsettled_filter", re.compile(r"\s+AND\s+[\w.]*settled_batch_id IS NULL")),
    ("drop_on_conflict", re.compile(r"\s+ON CONFLICT \(idempotency_key\)[^\n]*?DO NOTHING")),
    ("drop_voided_filter", re.compile(r"\s+(?:WHERE|AND)\s+[\w.]*status\s*<>\s*'voided'")),
    ("drop_success_filter", re.compile(r"\s+AND\s+[\w.]*status\s*=\s*'SUCCESS'")),
)


@dataclass(frozen=True)
class Edit:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Mutant:
    file: str
    operator: str
    line: int
    edits: tuple[Edit, ...]
    description: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["edits"] = [asdict(e) for e in self.edits]
        return d

    @staticmethod
    def from_dict(d: dict) -> Mutant:
        return Mutant(d["file"], d["operator"], d["line"], tuple(Edit(**e) for e in d["edits"]), d["description"])


class Source:
    """Text plus a converter from ast (line, utf-8 byte col) to character offsets."""

    def __init__(self, text: str):
        self.text = text
        self.lines = text.splitlines(keepends=True)
        self.starts = [0]
        for ln in self.lines:
            self.starts.append(self.starts[-1] + len(ln))
        self.tree = ast.parse(text)

    def offset(self, lineno: int, col_bytes: int) -> int:
        line = self.lines[lineno - 1]
        return self.starts[lineno - 1] + len(line.encode("utf-8")[:col_bytes].decode("utf-8", "ignore"))

    def span(self, node: ast.AST) -> tuple[int, int]:
        return (self.offset(node.lineno, node.col_offset), self.offset(node.end_lineno, node.end_col_offset))

    def seg(self, start: int, end: int) -> str:
        return self.text[start:end]

    def indent_of(self, node: ast.AST) -> str:
        line = self.lines[node.lineno - 1]
        return line[: len(line) - len(line.lstrip())]

    def line_end(self, lineno: int) -> int:
        return self.starts[lineno]


def apply(text: str, edits: tuple[Edit, ...] | list[Edit]) -> str:
    for e in sorted(edits, key=lambda e: e.start, reverse=True):
        text = text[: e.start] + e.text + text[e.end:]
    return text


def _is_str(node: ast.AST) -> bool:
    return isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str))


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                ids.add(id(first.value))
    return ids


def _in_annotation_or_decorator(tree: ast.AST) -> set[int]:
    skip = set()
    for n in ast.walk(tree):
        parts = []
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef):
            parts = [*n.decorator_list, n.returns] + [a.annotation for a in n.args.args + n.args.kwonlyargs]
        elif isinstance(n, ast.AnnAssign):
            parts = [n.annotation]
        for p in parts:
            if p is not None:
                skip.update(id(x) for x in ast.walk(p))
    return skip


def candidates(path: str, text: str) -> list[Mutant]:
    src = Source(text)
    out: list[Mutant] = []
    skip = _in_annotation_or_decorator(src.tree)
    docstrings = _docstring_nodes(src.tree)
    money = path in MONEY_FILES

    def add(op: str, node: ast.AST, edits: list[Edit], desc: str) -> None:
        out.append(Mutant(path, op, node.lineno, tuple(edits), desc))

    for node in ast.walk(src.tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, b = src.span(node.left)[1], src.span(node.comparators[0])[0]
            m = _COMPARE_RE.search(src.seg(a, b))
            if m and m.group() in COMPARE_FLIP:
                new = COMPARE_FLIP[m.group()]
                add("compare_flip", node, [Edit(a + m.start(), a + m.end(), new)], f"{m.group()} -> {new}")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Sub | ast.Div | ast.FloorDiv):
            if _is_str(node.left) or _is_str(node.right):
                continue
            a, b = src.span(node.left)[1], src.span(node.right)[0]
            m = _ARITH_RE.search(src.seg(a, b))
            if m:
                new = ARITH_FLIP[m.group()]
                add("arith_flip", node, [Edit(a + m.start(), a + m.end(), new)], f"{m.group()} -> {new}")
            if money and isinstance(node.op, ast.Add | ast.Sub | ast.FloorDiv):
                s, e = src.span(node.left)
                add("float_coerce", node, [Edit(s, e, f"float({src.seg(s, e)})")], "money operand coerced to float")
        elif isinstance(node, ast.Constant) and type(node.value) is int and id(node) not in docstrings:
            s, e = src.span(node)
            for delta in (1, -1):
                v = node.value + delta
                if v < 0:
                    continue
                add("int_pm1", node, [Edit(s, e, str(v))], f"{node.value} -> {v}")
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            s, e = src.span(node)
            os_, oe = src.span(node.operand)
            add("drop_not", node, [Edit(s, e, src.seg(os_, oe))], "drop `not`")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            s, e = src.span(node)
            seg = src.seg(s, e)
            for name, rx in SQL_CLAUSES:
                m = rx.search(seg)
                if m:
                    add("sql_clause", node, [Edit(s + m.start(), s + m.end(), "")], name)
        if isinstance(node, ast.For | ast.AsyncFor | ast.While) and node.body:
            last = node.body[-1]
            if not isinstance(last, ast.Return | ast.Continue | ast.Break | ast.Raise):
                pos = src.line_end(last.end_lineno)
                add("early_break", node, [Edit(pos, pos, f"{src.indent_of(node.body[0])}break\n")],
                    "loop stops after its first iteration")
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            body = [s for s in node.body if id(getattr(s, "value", None)) not in docstrings]
            if len(body) >= 2 and not isinstance(body[0], ast.Return | ast.Raise) and body[0].end_lineno < body[-1].lineno:
                first = body[0]
                pos = src.line_end(first.end_lineno)
                ret = "return" if node.returns is None or (isinstance(node.returns, ast.Constant)
                                                          and node.returns.value is None) else "return None"
                add("early_return", node, [Edit(pos, pos, f"{src.indent_of(first)}{ret}\n")],
                    f"{node.name} returns after its first statement")
    valid = []
    for m in out:
        try:
            ast.parse(apply(text, m.edits))
        except SyntaxError:
            continue
        valid.append(m)
    return valid
