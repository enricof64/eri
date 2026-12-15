#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Generated catalog of connectors.

    python3 scripts/connectors-catalog.py            # Markdown table on stdout
    python3 scripts/connectors-catalog.py --write    # refresh the block in the README
    python3 scripts/connectors-catalog.py --check    # exit 1 when the block is stale

The connector modules are parsed with `ast` and never imported, so the scan
needs no dependency, no network and no database. The table is written between
the `connectors-catalog:start` / `connectors-catalog:end` markers of
`packages/brain_core/connectors/README.md`; everything outside is hand-written.
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "packages" / "brain_core" / "connectors"
README = DIR / "README.md"
START = "<!-- connectors-catalog:start -->"
END = "<!-- connectors-catalog:end -->"
SKIP = {"base", "registry", "__init__"}

HEADER = ("| Connector | What it provides | Kind | Scope | Auth | Status |\n"
          "| --- | --- | --- | --- | --- | --- |")


def _literal(node, consts):
    """Constant value of a node: a literal, or a module-level name."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    if isinstance(node, (ast.List, ast.Tuple)):
        vals = [_literal(e, consts) for e in node.elts]
        return vals if all(isinstance(v, str) for v in vals) else None
    if isinstance(node, ast.JoinedStr):
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _literal(node.left, consts), _literal(node.right, consts)
        return a + b if isinstance(a, str) and isinstance(b, str) else None
    return None


def _fields(node, funcs, consts, depth=0):
    """(key, type) for every field(...) reachable from a `fields` expression."""
    out = []
    if depth > 3:
        return out
    if isinstance(node, (ast.List, ast.Tuple)):
        for el in node.elts:
            out += _fields(el, funcs, consts, depth)
    elif isinstance(node, ast.Starred):
        out += _fields(node.value, funcs, consts, depth)
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id == "field":
            key = _literal(node.args[0], consts) if node.args else None
            typ = _literal(node.args[2], consts) if len(node.args) > 2 else "text"
            for kw in node.keywords:
                if kw.arg == "type_":
                    typ = _literal(kw.value, consts)
            out.append((key or "", typ or "text"))
        elif node.func.id in funcs:
            for sub in ast.walk(funcs[node.func.id]):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    out += _fields(sub.value, funcs, consts, depth + 1)
    return out


def _class_attrs(cls, funcs, consts):
    attrs = {}
    for st in cls.body:
        if isinstance(st, ast.Assign) and len(st.targets) == 1 \
                and isinstance(st.targets[0], ast.Name):
            name, value = st.targets[0].id, st.value
        elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.value:
            name, value = st.target.id, st.value
        else:
            continue
        if name == "fields":
            attrs["fields"] = _fields(value, funcs, consts)
        else:
            attrs[name] = _literal(value, consts)
    attrs["_doc"] = ast.get_docstring(cls) or ""
    # list() that only raises NotImplementedError: nothing is imported.
    for st in cls.body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)) and st.name == "list":
            msg = ""
            for sub in ast.walk(st):
                if isinstance(sub, ast.Raise) and isinstance(sub.exc, ast.Call) \
                        and getattr(sub.exc.func, "id", "") == "NotImplementedError":
                    attrs["_no_ingest"] = True
                    if sub.exc.args:
                        msg = str(_literal(sub.exc.args[0], consts) or "")
            attrs["_raise_msg"] = msg
    return attrs


def scan(directory=DIR):
    """One dict per concrete Connector subclass found in the folder."""
    rows = []
    for path in sorted(directory.glob("*.py")):
        if path.stem in SKIP or path.stem.startswith(("_", "test_")):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        consts, funcs, classes = {}, {}, {}
        for st in tree.body:
            if isinstance(st, ast.Assign) and len(st.targets) == 1 \
                    and isinstance(st.targets[0], ast.Name) \
                    and isinstance(st.value, ast.Constant):
                consts[st.targets[0].id] = st.value.value
            elif isinstance(st, ast.FunctionDef):
                funcs[st.name] = st
            elif isinstance(st, ast.ClassDef):
                classes[st.name] = st
        # SCOPE_* live in base.py; mirror them so scope resolves without import.
        consts.setdefault("SCOPE_PER_USER", "per_user")
        consts.setdefault("SCOPE_SHARED", "shared")

        def resolve(cls, seen=()):
            merged = {}
            for b in cls.bases:
                if isinstance(b, ast.Name) and b.id in classes and b.id not in seen:
                    merged.update(resolve(classes[b.id], seen + (b.id,)))
            own = _class_attrs(cls, funcs, consts)
            doc = own.pop("_doc")
            merged.update(own)
            merged["_doc"] = doc or ""
            return merged

        for name, cls in classes.items():
            if not any(isinstance(b, (ast.Name, ast.Attribute)) for b in cls.bases):
                continue
            attrs = resolve(cls)
            if not attrs.get("key"):
                continue
            attrs["_file"] = path.name
            rows.append(attrs)
    rows.sort(key=lambda a: (a.get("order") if isinstance(a.get("order"), int) else 1000,
                             a["key"]))
    return rows


def _kind(a):
    """source = the brain reads it; account = the assistant acts with it;
    outbound = the stack pushes to it."""
    msg = (a.get("_raise_msg") or "").lower()
    if a.get("_no_ingest") and ("uscita" in msg or "outbound" in msg):
        return "outbound"
    if a.get("category") == "ai":
        return "account"
    # Some sources keep their ingest in the pipeline service and only declare
    # metadata here: `eri-brain-ingest` among the consumers marks those.
    if not a.get("_no_ingest") or "eri-brain-ingest" in (a.get("consumers") or []):
        return "source"
    return "account"


def _auth(a):
    fields = a.get("fields") or []
    secrets = [k for k, t in fields if t == "secret"]
    parts = []
    if any("oauth" in k.lower() for k, _ in fields):
        parts.append("OAuth")
    if any("pass" in k.lower() for k in secrets):
        parts.append("password")
    if any("pass" not in k.lower() for k in secrets):
        parts.append("token")
    if not parts:
        parts.append("URL only" if any(t == "url" for _, t in fields) else "none")
    return " + ".join(parts)


def _what(a):
    text = a.get("unlocks") or a.get("summary") or a["_doc"].splitlines()[0:1] and a["_doc"].splitlines()[0]
    text = (text or "").strip().replace("|", "/").replace("\n", " ")
    return text


def _status(a):
    st = str(a.get("status") or "").strip().lower()
    if st in ("stable", "experimental"):
        return st
    return "experimental" if a.get("experimental") is True else ""


def render(rows=None):
    rows = scan() if rows is None else rows
    lines = [HEADER]
    for a in rows:
        scope = "shared" if a.get("scope") == "shared" else "per person"
        lines.append("| [`{key}`]({file}) | {what} | {kind} | {scope} | {auth} | {status} |".format(
            key=a["key"], file=a["_file"], what=_what(a), kind=_kind(a), scope=scope,
            auth=_auth(a), status=_status(a)))
    return "\n".join(lines) + "\n"


def _splice(text, block):
    if START not in text or END not in text:
        raise SystemExit(f"{README}: markers {START} / {END} not found")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{START}\n{block}{END}{tail}"


def is_fresh(readme=README):
    text = readme.read_text(encoding="utf-8")
    return _splice(text, render()) == text


def main(argv):
    if "--check" in argv:
        if is_fresh():
            return 0
        print("connectors catalog is stale: run python3 scripts/connectors-catalog.py --write",
              file=sys.stderr)
        return 1
    if "--write" in argv:
        text = README.read_text(encoding="utf-8")
        README.write_text(_splice(text, render()), encoding="utf-8")
        return 0
    sys.stdout.write(render())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
