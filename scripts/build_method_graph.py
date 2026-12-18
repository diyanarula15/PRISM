"""Build a method-level reference graph for the backend (Python AST) and frontend (ES import scan).

Usage:
    .venv/bin/python scripts/build_method_graph.py            # writes docs/graph/*.json + .md
    .venv/bin/python scripts/build_method_graph.py --who planning._Planner.ripple

Outputs:
    docs/graph/method_graph.json   every def + every resolved reference (caller -> callee, file:line)
    docs/graph/METHOD_GRAPH.md     per-module index: def line, callers, callees

Resolution rules (deterministic, no execution):
    * `from x import y [as z]` and `import x [as y]` (incl. relative imports) resolve names to defs.
    * `self.m(...)` / `cls.m(...)` resolve to the enclosing class (then its bases in the same module).
    * `mod.f(...)` resolves when `mod` is an imported module alias.
    * Any other `obj.m(...)` is recorded as an unresolved attribute call `?.m` and also
      attached to every def named `m` as a "weak" reference, so nothing is silently dropped.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND_SRC = ROOT / "frontend" / "src"
OUT_DIR = ROOT / "docs" / "graph"


def module_name(path: Path) -> str:
    rel = path.relative_to(BACKEND).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def resolve_relative(current: str, is_pkg: bool, level: int, module: str | None) -> str:
    base = current.split(".")
    if not is_pkg:
        base = base[:-1]
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join(base + ([module] if module else []))


class ModuleScan(ast.NodeVisitor):
    def __init__(self, mod: str, path: Path, is_pkg: bool):
        self.mod = mod
        self.path = path
        self.is_pkg = is_pkg
        self.defs: dict[str, dict] = {}
        self.class_bases: dict[str, list[str]] = {}
        self.aliases: dict[str, tuple[str, str | None]] = {}  # local -> (module, name|None)
        self.refs: list[dict] = []
        self.stack: list[str] = []
        self.class_stack: list[str] = []

    # ---- imports -------------------------------------------------------
    def visit_Import(self, node: ast.Import) -> None:
        for a in node.names:
            local = a.asname or a.name.split(".")[0]
            target = a.name if a.asname else a.name.split(".")[0]
            self.aliases[local] = (target, None)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        base = resolve_relative(self.mod, self.is_pkg, node.level, node.module) if node.level else (node.module or "")
        for a in node.names:
            if a.name == "*":
                continue
            self.aliases[a.asname or a.name] = (base, a.name)

    # ---- defs ----------------------------------------------------------
    def _qual(self, name: str) -> str:
        return ".".join(self.stack + [name]) if self.stack else name

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        q = self._qual(node.name)
        self.defs[q] = {"kind": "class", "line": node.lineno, "end": node.end_lineno}
        self.class_bases[q] = [b.id for b in node.bases if isinstance(b, ast.Name)]
        for d in node.decorator_list:
            self.visit(d)
        self.stack.append(node.name)
        self.class_stack.append(q)
        for stmt in node.body:
            self.visit(stmt)
        self.class_stack.pop()
        self.stack.pop()

    def _visit_func(self, node) -> None:
        q = self._qual(node.name)
        kind = "method" if self.class_stack and self.stack and self.stack[-1] == self.class_stack[-1].split(".")[-1] else "function"
        self.defs[q] = {"kind": kind, "line": node.lineno, "end": node.end_lineno}
        for d in node.decorator_list:
            self.visit(d)
        self.stack.append(node.name)
        for stmt in node.body:
            self.visit(stmt)
        for default in node.args.defaults + node.args.kw_defaults:
            if default is not None:
                self.visit(default)
        self.stack.pop()

    visit_FunctionDef = _visit_func
    visit_AsyncFunctionDef = _visit_func

    # ---- references ----------------------------------------------------
    def _caller(self) -> str:
        return ".".join(self.stack) if self.stack else "<module>"

    def _record(self, target: str, node: ast.AST, is_call: bool, weak: bool = False) -> None:
        self.refs.append(
            {
                "caller": f"{self.mod}:{self._caller()}",
                "target": target,
                "line": getattr(node, "lineno", 0),
                "call": is_call,
                "weak": weak,
            }
        )

    def _resolve_expr(self, func: ast.AST) -> tuple[str | None, bool]:
        if isinstance(func, ast.Name):
            name = func.id
            if name in self.aliases:
                m, n = self.aliases[name]
                return (f"{m}:{n}" if n else f"{m}:"), False
            return f"{self.mod}:{name}", False  # resolved later against defs; unknown ones dropped
        if isinstance(func, ast.Attribute):
            val = func.value
            if isinstance(val, ast.Name):
                if val.id in ("self", "cls") and self.class_stack:
                    return f"{self.mod}:{self.class_stack[-1]}.{func.attr}", False
                if val.id in self.aliases:
                    m, n = self.aliases[val.id]
                    if n is None:
                        return f"{m}:{func.attr}", False
                    # from pkg import module -> module.attr
                    return f"{m}.{n}:{func.attr}", False
                if f"{self.mod}:{val.id}" and val.id[:1].isupper():
                    return f"{self.mod}:{val.id}.{func.attr}", False
            return f"?:{func.attr}", True
        return None, False

    def visit_Call(self, node: ast.Call) -> None:
        target, weak = self._resolve_expr(node.func)
        if target:
            self._record(target, node, True, weak)
        # visit args / nested calls but not node.func twice for Name refs
        if isinstance(node.func, ast.Attribute):
            self.visit(node.func.value)
        for a in node.args:
            self.visit(a)
        for k in node.keywords:
            self.visit(k.value)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load) and node.id in self.aliases:
            m, n = self.aliases[node.id]
            if n:
                self._record(f"{m}:{n}", node, False)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name) and node.value.id in self.aliases:
            m, n = self.aliases[node.value.id]
            self._record(f"{m}:{node.attr}" if n is None else f"{m}.{n}:{node.attr}", node, False)
        self.generic_visit(node)


# container/builtin/sqlite method names that would create false weak edges
WEAK_STOPLIST = set(
    "get append items keys values pop copy extend setdefault sort join split strip "
    "format read write close execute executemany fetchone fetchall encode decode lower upper replace startswith "
    "endswith count index remove clear discard group match sub findall finditer isoformat timestamp hexdigest "
    "digest json dict model_dump model_copy commit rollback cursor put send open exists mkdir"
    .split()
)


def scan_backend() -> tuple[dict, list]:
    defs: dict[str, dict] = {}
    refs: list[dict] = []
    bases: dict[str, list[str]] = {}
    files = sorted(p for p in BACKEND.rglob("*.py") if "__pycache__" not in p.parts and ".venv" not in p.parts)
    for p in files:
        mod = module_name(p)
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        except SyntaxError as exc:  # pragma: no cover
            print(f"skip {p}: {exc}", file=sys.stderr)
            continue
        s = ModuleScan(mod, p, p.name == "__init__.py")
        s.visit(tree)
        rel = str(p.relative_to(ROOT))
        for q, d in s.defs.items():
            defs[f"{mod}:{q}"] = {**d, "file": rel}
        for q, b in s.class_bases.items():
            bases[f"{mod}:{q}"] = [f"{mod}:{x}" for x in b]
        for r in refs_with_file(s.refs, rel):
            refs.append(r)

    # resolve: exact def, class-method via bases, re-exported names, weak attr fan-out
    by_short: dict[str, list[str]] = defaultdict(list)
    for key in defs:
        by_short[key.rsplit(".", 1)[-1].split(":")[-1]].append(key)

    resolved = []
    for r in refs:
        t = r["target"]
        if t.startswith("?:"):
            attr = t[2:]
            if attr in WEAK_STOPLIST or attr.startswith("__"):
                continue
            cands = [k for k in by_short.get(attr, []) if defs[k]["kind"] == "method" and not k.startswith("tests.")]
            for c in cands:
                resolved.append({**r, "target": c, "weak": True})
            continue
        if t in defs:
            resolved.append(r)
            continue
        mod, _, name = t.partition(":")
        # self.method defined on a base class
        if "." in name:
            cls, meth = name.rsplit(".", 1)
            for base in bases.get(f"{mod}:{cls}", []):
                if f"{base}.{meth}" in defs:
                    resolved.append({**r, "target": f"{base}.{meth}"})
                    break
            continue
        # package re-export: app.prism:foo -> app.prism.<sub>:foo
        hits = [k for k in defs if k.startswith(mod + ".") and k.endswith(":" + name)]
        if len(hits) == 1:
            resolved.append({**r, "target": hits[0]})
    return defs, resolved


def refs_with_file(refs: list[dict], rel: str) -> list[dict]:
    return [{**r, "file": rel} for r in refs]


# ---------------------------------------------------------------- frontend
EXPORT_RE = re.compile(r"^export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|const|let|class)\s+([A-Za-z0-9_$]+)", re.M)
IMPORT_RE = re.compile(r"import\s+(?:([A-Za-z0-9_$]+)\s*,?\s*)?(?:\{([^}]*)\})?\s*from\s*['\"]([^'\"]+)['\"]", re.M)
LAZY_RE = re.compile(r"import\(\s*['\"]([^'\"]+)['\"]\s*\)")
FUNC_RE = re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s+([A-Za-z0-9_$]+)|(?:const|let)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?(?:\(|[A-Za-z0-9_$]+\s*=>|function))", re.M)


def _resolve_js(src: Path, spec: str) -> Path | None:
    if not spec.startswith("."):
        return None
    base = (src.parent / spec).resolve()
    for cand in [base, *(base.with_suffix(s) for s in (".js", ".jsx", ".ts", ".tsx")), *(base / f"index{s}" for s in (".js", ".jsx"))]:
        if cand.is_file():
            return cand
    return None


def scan_frontend() -> tuple[dict, list]:
    defs: dict[str, dict] = {}
    refs: list[dict] = []
    files = sorted(p for p in FRONTEND_SRC.rglob("*") if p.suffix in (".js", ".jsx") and "node_modules" not in p.parts)
    texts = {p: p.read_text(encoding="utf-8") for p in files}
    for p, text in texts.items():
        rel = str(p.relative_to(ROOT))
        exported = set(EXPORT_RE.findall(text))
        for m in FUNC_RE.finditer(text):
            name = m.group(1) or m.group(2)
            line = text.count("\n", 0, m.start()) + 1
            defs[f"{rel}:{name}"] = {"kind": "export" if name in exported else "local", "line": line, "file": rel}
    for p, text in texts.items():
        rel = str(p.relative_to(ROOT))
        lines = text.splitlines()
        for m in IMPORT_RE.finditer(text):
            default, named, spec = m.group(1), m.group(2), m.group(3)
            target = _resolve_js(p, spec)
            if not target:
                continue
            trel = str(target.relative_to(ROOT))
            names: list[tuple[str, str]] = []
            if default:
                tt = texts.get(target, "")
                dm = re.search(r"export\s+default\s+(?:async\s+)?(?:function\s+)?([A-Za-z0-9_$]+)", tt)
                names.append((default, dm.group(1) if dm else "default"))
            if named:
                for part in named.split(","):
                    part = part.strip()
                    if not part:
                        continue
                    orig, _, local = part.partition(" as ")
                    names.append(((local or orig).strip(), orig.strip()))
            for local, orig in names:
                word = re.compile(rf"(?<![A-Za-z0-9_$.]){re.escape(local)}(?![A-Za-z0-9_$])")
                for i, ln in enumerate(lines, 1):
                    if ln.lstrip().startswith("import "):
                        continue
                    if word.search(ln):
                        refs.append({"caller": f"{rel}", "target": f"{trel}:{orig}", "line": i, "file": rel, "call": True, "weak": False})
        for m in LAZY_RE.finditer(text):
            target = _resolve_js(p, m.group(1))
            if target:
                line = text.count("\n", 0, m.start()) + 1
                refs.append({"caller": rel, "target": f"{target.relative_to(ROOT)}:default", "line": line, "file": rel, "call": True, "weak": False})
    return defs, refs


def build() -> dict:
    bdefs, brefs = scan_backend()
    fdefs, frefs = scan_frontend()
    return {"backend": {"defs": bdefs, "refs": brefs}, "frontend": {"defs": fdefs, "refs": frefs}}


def index(graph: dict) -> tuple[dict, dict]:
    callers: dict[str, list] = defaultdict(list)
    callees: dict[str, list] = defaultdict(list)
    for side in ("backend", "frontend"):
        for r in graph[side]["refs"]:
            callers[r["target"]].append(r)
            callees[r["caller"]].append(r)
    return callers, callees


def write_markdown(graph: dict) -> None:
    callers, callees = index(graph)
    out = [
        "# Method-Level Reference Graph",
        "",
        "> Generated by `scripts/build_method_graph.py` (Python AST + ES import scan). Do not edit by hand; rerun the script.",
        "> `callers` = every resolved reference to the def (`file:line in function`). `~` marks weak (name-only attribute) matches.",
        "> Query one symbol: `.venv/bin/python scripts/build_method_graph.py --who planning._Planner.ripple`.",
        "",
    ]
    bdefs = graph["backend"]["defs"]
    by_file: dict[str, list] = defaultdict(list)
    for k, d in bdefs.items():
        by_file[d["file"]].append((d["line"], k, d))
    out.append("## Backend (`backend/`)\n")
    for f in sorted(by_file):
        if "/tests/" in f:
            continue
        out.append(f"### `{f}`\n")
        out.append("| Def | Line | Kind | Callers (file:line · function) |")
        out.append("|---|---:|---|---|")
        for line, key, d in sorted(by_file[f]):
            q = key.split(":", 1)[1]
            cs = callers.get(key, [])
            seen = []
            for r in cs:
                tag = f"{'~' if r['weak'] else ''}{Path(r['file']).name}:{r['line']} · {r['caller'].split(':', 1)[1]}"
                if tag not in seen:
                    seen.append(tag)
            cell = "<br>".join(seen[:25]) + (f"<br>… +{len(seen) - 25} more" if len(seen) > 25 else "")
            out.append(f"| `{q}` | {line} | {d['kind']} | {cell or '—'} |")
        out.append("")
    out.append("## Frontend (`frontend/src/`)\n")
    fdefs = graph["frontend"]["defs"]
    by_ffile: dict[str, list] = defaultdict(list)
    for k, d in fdefs.items():
        if d["kind"] == "export":
            by_ffile[d["file"]].append((d["line"], k))
    for f in sorted(by_ffile):
        out.append(f"### `{f}`\n")
        out.append("| Export | Line | Used in (file:line) |")
        out.append("|---|---:|---|")
        for line, key in sorted(by_ffile[f]):
            name = key.rsplit(":", 1)[1]
            users = callers.get(key, [])
            cell = "<br>".join(sorted({f"{Path(r['file']).name}:{r['line']}" for r in users})[:25])
            out.append(f"| `{name}` | {line} | {cell or '—'} |")
        out.append("")
    (OUT_DIR / "METHOD_GRAPH.md").write_text("\n".join(out), encoding="utf-8")


def who(graph: dict, query: str) -> None:
    callers, callees = index(graph)
    keys = [k for k in {**graph["backend"]["defs"], **graph["frontend"]["defs"]} if k.endswith(query) or k.split(":", 1)[-1] == query or query in k]
    for k in keys[:20]:
        d = graph["backend"]["defs"].get(k) or graph["frontend"]["defs"].get(k)
        print(f"== {k}  ({d['file']}:{d['line']})")
        for r in sorted(callers.get(k, []), key=lambda r: (r["file"], r["line"])):
            print(f"   <- {'~' if r['weak'] else ' '}{r['file']}:{r['line']}  in {r['caller'].split(':', 1)[-1]}")
        caller_key = k
        outs = sorted({(r["target"], r["line"]) for r in callees.get(caller_key, [])}, key=lambda x: x[1])
        weak = {(r["target"], r["line"]) for r in callees.get(caller_key, []) if r["weak"]}
        for t, ln in outs[:60]:
            print(f"   -> {'~' if (t, ln) in weak else ' '}{t}  (line {ln})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--who", help="print callers/callees of a symbol suffix, e.g. planning._Planner.ripple")
    args = ap.parse_args()
    graph = build()
    if args.who:
        who(graph, args.who)
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "method_graph.json").write_text(json.dumps(graph, indent=1, sort_keys=True), encoding="utf-8")
    write_markdown(graph)
    b, f = graph["backend"], graph["frontend"]
    print(f"backend defs={len(b['defs'])} refs={len(b['refs'])}; frontend defs={len(f['defs'])} refs={len(f['refs'])}")


if __name__ == "__main__":
    main()
