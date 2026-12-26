# SPDX-License-Identifier: MPL-2.0
"""«Safe python»: is this snippet a read-only query on a SQLite file? (SPEC §744)

Used by the host read-only classifier (`readonly.classify(host=True)`) for
`python3 - <<'EOF' … EOF` and `python3 -c '…'`: a snippet that passes runs on
the server without a phone tap, so this is an ALLOWLIST over the `ast`, never a
denylist. The snippet is parsed, never run; it passes only if every node, name
and attribute is on the lists below:

- statements: expression, assignment, `for`, `if`, `try`, `with`, imports of a
  few pure modules; no `def`/`class`/`while`/`lambda`-free loops of unknown size;
- names: builtins of a short list, names the snippet assigns, the imported
  modules; nothing starting with `_`; never `exec eval compile open getattr
  __import__ type globals vars input …`;
- attributes: a short list of method names (cursor, fetchall, strip, …); nothing
  starting with `_`; `connect` and `execute` ONLY directly called (never `f =
  conn.execute`), so no alias can dodge their check;
- `sqlite3.connect(<literal URI>, uri=True)` and nothing else: the URI is
  `file:/abs/path?mode=ro` (optionally `immutable`/`nolock`), no `%`, no `..`,
  the path not on the secrets denylist;
- `execute(<literal SQL>[, params])`: the first argument is a string LITERAL
  (no concatenation, f-string, `%`, variable), one statement, SELECT / WITH /
  one of a few `PRAGMA` introspections; no DML/DDL/ATTACH/extension words; no
  `SELECT *` (it prints every column, tokens and hashes included) and no
  identifier that looks like a secret (token, password, hash, salt, key, …):
  those stay a question for the owner;
- no `**`, `<<`, repetition of a literal sequence by more than 200, no
  `print(file=…)`.

The same text is run by the server's python, not by this one: a coding
cookie (`# coding: utf-7`) would make them differ, so it is refused. Known
limits (SPEC §744.4): a memory bomb through a name multiplied by a name, and a
difference in the parser version between the runner and the server.
Pure: no I/O; raises `Reject`.
"""
from __future__ import annotations

import ast
import posixpath
import re
from typing import List

from . import hostops

MAX_CODE = 8000
MAX_NODES = 4000


class Reject(Exception):
    """The snippet is not provably a read-only query; the message says why."""


MODULES = {"sqlite3", "json", "re", "datetime", "collections", "itertools", "statistics", "math", "sys"}
FROM_OK = {
    "datetime": {"datetime", "date", "timedelta", "timezone"},
    "collections": {"Counter", "defaultdict", "OrderedDict"},
    "json": {"load", "loads", "dumps"},
    "itertools": {"chain", "islice", "groupby", "zip_longest"},
    "statistics": {"mean", "median", "stdev"},
    "math": {"floor", "ceil", "sqrt", "log"},
}
BUILTINS = {"print", "len", "range", "enumerate", "zip", "sorted", "sum", "min", "max", "abs", "round", "str",
            "int", "float", "bool", "list", "dict", "set", "tuple", "repr", "reversed", "any", "all",
            "isinstance", "map", "filter", "bytes", "ord", "chr", "hex", "divmod", "exit", "quit",
            "Exception", "ValueError", "KeyError", "TypeError", "IndexError"}
BANNED_NAMES = {"exec", "eval", "compile", "open", "__import__", "getattr", "setattr", "delattr", "hasattr",
                "globals", "locals", "vars", "dir", "input", "breakpoint", "help", "memoryview", "classmethod",
                "staticmethod", "property", "super", "object", "type", "id", "callable", "format", "bytearray",
                "frozenset", "slice", "iter", "next", "copyright", "credits", "license", "os", "subprocess",
                "socket", "shutil", "importlib", "builtins", "pathlib", "ctypes", "pickle", "marshal"}
# method / attribute names (an allowlist; `connect` and `execute` are special)
ATTRS = {
    "sqlite3": {"Row", "Error", "OperationalError", "DatabaseError", "DatabaseError"},
    "conn": {"connect", "execute", "cursor", "fetchone", "fetchall", "fetchmany", "close", "description", "row_factory"},
    "text": {"keys", "values", "items", "get", "append", "extend", "join", "split", "rsplit", "strip", "lstrip",
             "rstrip", "lower", "upper", "title", "startswith", "endswith", "replace", "find", "count", "index",
             "sort", "reverse", "zfill", "ljust", "rjust", "center", "isdigit", "isalpha", "splitlines",
             "encode", "decode", "copy", "pop", "setdefault", "update", "add", "discard", "union",
             "intersection", "difference", "most_common", "elements"},
    "time": {"now", "utcnow", "today", "fromtimestamp", "utcfromtimestamp", "fromisoformat", "strptime",
             "strftime", "isoformat", "timestamp", "date", "time", "total_seconds", "days", "seconds", "year",
             "month", "day", "hour", "minute", "second", "weekday", "utc", "UTC"},
    "file": {"read", "readlines", "readline"},
    "mods": {"load", "loads", "dumps", "compile", "match", "search", "findall", "finditer", "sub", "fullmatch", "group",
             "groups", "groupdict", "start", "end", "IGNORECASE", "I", "M", "MULTILINE", "S", "DOTALL",
             "escape", "floor", "ceil", "sqrt", "log", "mean", "median", "stdev", "chain", "islice", "groupby",
             "zip_longest", "Counter", "defaultdict", "OrderedDict", "datetime", "timedelta", "timezone",
             "exit"},
}
ATTR_OK = set().union(*ATTRS.values())
SPECIAL_CALLS = {"connect", "execute"}
CALL_ONLY_OK = SPECIAL_CALLS
BAD_KW = {"file"}
EXCEPT_OK = {"Exception", "ValueError", "KeyError", "TypeError", "IndexError"}
ASSIGN_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod)
BIN_OPS = ASSIGN_OPS + (ast.BitAnd, ast.BitOr, ast.BitXor)
SEQ_NODES = (ast.List, ast.Tuple, ast.JoinedStr)

_CODING = re.compile(r"coding\s*[:=]")
_URI = re.compile(r"file:(/[A-Za-z0-9_./ +@:,=~-]*)\?([A-Za-z0-9_=&.-]*)")
_OPEN_PATH = re.compile(r"/[A-Za-z0-9_./ +@:,=~-]*")
_WORDS = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_STRINGS = re.compile(r"'(?:[^']|'')*'")
_COUNT_STAR = re.compile(r"(?i)\bcount\s*\(\s*\*\s*\)")
# columns and tables that hold secrets: what they print goes to the model
_SENSITIVE = re.compile(r"(?i)token|passw|passwd|secret|api_?key|apikey|hash|salt|credential|cookie|private|"
                        r"\bpw\b|session_?id|authoriz|auth_?key|jwt|bearer|mnemonic")
_BAD_WORDS = {"insert", "update", "delete", "drop", "alter", "create", "attach", "detach", "vacuum", "reindex",
              "analyze", "begin", "commit", "rollback", "savepoint", "release", "pragma", "load_extension",
              "readfile", "writefile", "edit", "fts3_tokenizer", "truncate", "grant", "revoke", "trigger"}
_PRAGMA = re.compile(r"(?i)pragma\s+(?:table_info|table_xinfo|table_list|index_list|index_info|index_xinfo|"
                     r"foreign_key_list|database_list|user_version|integrity_check|quick_check|page_count|"
                     r"page_size|freelist_count)\s*(?:\(\s*['\"]?[A-Za-z0-9_.]+['\"]?\s*\))?")


def check_sql(sql: str) -> None:
    """Raise Reject unless `sql` is ONE read-only statement that prints no secret column."""
    s = sql.strip()
    if not s or len(s) > 4000 or "\x00" in s:
        raise Reject("sql: empty or too long")
    if s.endswith(";"):
        s = s[:-1].rstrip()
    if ";" in s or "--" in s or "/*" in s:
        raise Reject("sql: more than one statement or comments")
    if _SENSITIVE.search(s):
        raise Reject("sql names a column that may hold a secret (ask the owner)")
    first = _WORDS.match(s)
    head = first.group(0).lower() if first else ""
    if head == "pragma":
        if not _PRAGMA.fullmatch(s):
            raise Reject("sql: only introspection PRAGMAs")
        return
    if head not in ("select", "with"):
        raise Reject(f"sql: {head or 'a statement'} is not a SELECT")
    bare = _STRINGS.sub("''", s)
    words = {w.lower() for w in _WORDS.findall(bare)}
    bad = words & _BAD_WORDS
    if bad:
        raise Reject(f"sql: {sorted(bad)[0]} is not a read")
    if re.search(r"(?i)\breplace\s+into\b", bare):
        raise Reject("sql: replace into")
    if "*" in _COUNT_STAR.sub("", bare):
        raise Reject("sql: SELECT * prints every column (name them)")


def check_uri(uri: str) -> str:
    """The path of a `file:/…?mode=ro` URI; Reject on anything else."""
    m = _URI.fullmatch(uri)
    if not m:
        raise Reject("sqlite3.connect: only a literal file:/abs/path?mode=ro URI")
    path, query = m.group(1), m.group(2)
    params = {}
    for part in query.split("&"):
        k, _, v = part.partition("=")
        if not k or k in params:
            raise Reject("sqlite3.connect: bad or repeated URI parameter")
        params[k] = v
    if params.get("mode") != "ro" or any(k not in ("mode", "immutable", "nolock") for k in params) \
            or any(params.get(k, "0") not in ("0", "1") for k in ("immutable", "nolock")):
        raise Reject("sqlite3.connect: the URI must be mode=ro")
    if posixpath.normpath(path) != path or path.endswith("/") or "//" in path:
        raise Reject("sqlite3.connect: path is not normalised")
    if hostops.deny_reason(path):
        raise Reject("sqlite3.connect: the path matches the secrets denylist")
    return path


class _Checker:
    def __init__(self) -> None:
        self.nodes = 0
        self.paths: List[str] = []
        self.modules: set = set()

    # -- helpers ----------------------------------------------------------
    def fail(self, why: str):
        raise Reject(why)

    def expr(self, n: ast.AST) -> None:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            self.fail("snippet too large")
        m = getattr(self, "e_" + type(n).__name__, None)
        if m is None:
            self.fail(f"{type(n).__name__} is not allowed")
        m(n)

    def many(self, ns) -> None:
        for n in ns:
            self.expr(n)

    # -- expressions ------------------------------------------------------
    def e_Constant(self, n: ast.Constant) -> None:
        if not isinstance(n.value, (str, bytes, int, float, bool, type(None))):
            self.fail("constant")

    def e_Name(self, n: ast.Name) -> None:
        if n.id in BANNED_NAMES or n.id.startswith("_"):
            self.fail(f"name {n.id!r} is not allowed")

    def e_Attribute(self, n: ast.Attribute, as_call: bool = False) -> None:
        a = n.attr
        if a.startswith("_") or a not in ATTR_OK:
            self.fail(f"attribute .{a} is not allowed")
        if a in SPECIAL_CALLS and not as_call:
            self.fail(f".{a} may only be called directly")
        self.expr(n.value)

    def e_Call(self, n: ast.Call) -> None:
        f = n.func
        for k in n.keywords:
            if k.arg is None or k.arg in BAD_KW:
                self.fail("keyword argument not allowed")
        if isinstance(f, ast.Attribute):
            self.nodes += 1
            self.e_Attribute(f, as_call=True)
            if f.attr == "connect":
                self.connect(n)
                return
            if f.attr == "execute":
                self.execute(n)
                return
        elif isinstance(f, ast.Name) and f.id == "open":
            self.nodes += 1
            self.open_call(n)
            return
        elif isinstance(f, ast.Name):
            self.e_Name(f)
            if f.id not in BUILTINS and f.id not in self.bound:
                self.fail(f"call of {f.id!r}")
        else:
            self.fail("call of an expression")
        self.many(n.args)
        self.many(k.value for k in n.keywords)

    def open_call(self, n: ast.Call) -> None:
        """`open("/abs/file")` / `open("/abs/file", "r"|"rb"|"rt"[, encoding=…])`: a READ of a file the denylist does not
        cover, nothing else (no write mode, no other keyword, no variable path)."""
        if not 1 <= len(n.args) <= 2:
            self.fail("open: (literal path[, 'r'])")
        a0 = n.args[0]
        if not (isinstance(a0, ast.Constant) and isinstance(a0.value, str)):
            self.fail("open: the path must be a string literal")
        if len(n.args) == 2:
            m = n.args[1]
            if not (isinstance(m, ast.Constant) and m.value in ("r", "rb", "rt")):
                self.fail("open: only mode 'r' / 'rb' / 'rt' (a read)")
        for k in n.keywords:
            if k.arg not in ("encoding", "errors") or not (isinstance(k.value, ast.Constant)
                                                          and isinstance(k.value.value, str)):
                self.fail("open: only encoding= / errors= literals")
        p = a0.value
        if not _OPEN_PATH.fullmatch(p) or posixpath.normpath(p) != p or p.endswith("/") or ".." in p.split("/"):
            self.fail("open: an absolute, normalised file path")
        if hostops.read_deny_reason(p):
            self.fail("open: the path matches the secrets denylist")
        self.paths.append(p)

    def connect(self, n: ast.Call) -> None:
        if len(n.args) != 1 or not isinstance(n.args[0], ast.Constant) or not isinstance(n.args[0].value, str):
            self.fail("sqlite3.connect: the URI must be a string literal")
        kws = {k.arg: k.value for k in n.keywords}
        uri = kws.pop("uri", None)
        if not (isinstance(uri, ast.Constant) and uri.value is True):
            self.fail("sqlite3.connect: uri=True is required")
        for k, v in kws.items():
            if k != "timeout" or not (isinstance(v, ast.Constant) and isinstance(v.value, (int, float))):
                self.fail(f"sqlite3.connect: argument {k} not allowed")
        self.paths.append(check_uri(n.args[0].value))

    def execute(self, n: ast.Call) -> None:
        if not 1 <= len(n.args) <= 2 or n.keywords:
            self.fail("execute: (SQL literal[, parameters])")
        q = n.args[0]
        if not (isinstance(q, ast.Constant) and isinstance(q.value, str)):
            self.fail("execute: the SQL must be a string literal (no concatenation, f-string or variable)")
        check_sql(q.value)
        if len(n.args) == 2:
            self.expr(n.args[1])

    def e_BinOp(self, n: ast.BinOp) -> None:
        if not isinstance(n.op, BIN_OPS):
            self.fail("operator not allowed")
        if isinstance(n.op, ast.Mult):
            for a, b in ((n.left, n.right), (n.right, n.left)):
                if (isinstance(a, SEQ_NODES) or (isinstance(a, ast.Constant) and isinstance(a.value, (str, bytes)))) \
                        and not (isinstance(b, ast.Constant) and isinstance(b.value, int) and 0 <= b.value <= 200):
                    self.fail("repetition of a literal by more than 200")
        self.expr(n.left)
        self.expr(n.right)

    def e_UnaryOp(self, n: ast.UnaryOp) -> None:
        if not isinstance(n.op, (ast.Not, ast.USub, ast.UAdd)):
            self.fail("operator not allowed")
        self.expr(n.operand)

    def e_BoolOp(self, n: ast.BoolOp) -> None:
        self.many(n.values)

    def e_Compare(self, n: ast.Compare) -> None:
        self.expr(n.left)
        self.many(n.comparators)

    def e_IfExp(self, n: ast.IfExp) -> None:
        self.many((n.test, n.body, n.orelse))

    def e_Subscript(self, n: ast.Subscript) -> None:
        self.expr(n.value)
        self.expr(n.slice)

    def e_Slice(self, n: ast.Slice) -> None:
        self.many(x for x in (n.lower, n.upper, n.step) if x is not None)

    def e_Tuple(self, n) -> None:
        self.many(n.elts)

    e_List = e_Set = e_Tuple

    def e_Starred(self, n: ast.Starred) -> None:
        self.expr(n.value)

    def e_Dict(self, n: ast.Dict) -> None:
        if any(k is None for k in n.keys):
            self.fail("dict unpacking")
        self.many(n.keys)
        self.many(n.values)

    def e_JoinedStr(self, n: ast.JoinedStr) -> None:
        self.many(n.values)

    def e_FormattedValue(self, n: ast.FormattedValue) -> None:
        self.expr(n.value)
        if n.format_spec is not None:
            self.expr(n.format_spec)

    def e_Lambda(self, n: ast.Lambda) -> None:
        a = n.args
        if a.vararg or a.kwarg or a.kwonlyargs or a.defaults or a.kw_defaults or getattr(a, "posonlyargs", None):
            self.fail("lambda arguments")
        for x in a.args:
            self.bound.add(x.arg)
            if x.arg.startswith("_") or x.arg in BANNED_NAMES:
                self.fail("lambda argument name")
        self.expr(n.body)

    def _comp(self, n, elts) -> None:
        for g in n.generators:
            if g.is_async:
                self.fail("async comprehension")
            self.target(g.target)
            self.expr(g.iter)
            self.many(g.ifs)
        self.many(elts)

    def e_ListComp(self, n) -> None:
        self._comp(n, [n.elt])

    e_SetComp = e_GeneratorExp = e_ListComp

    def e_DictComp(self, n) -> None:
        self._comp(n, [n.key, n.value])

    # -- targets and statements ------------------------------------------
    def target(self, t: ast.AST) -> None:
        self.nodes += 1
        if isinstance(t, ast.Name):
            self.e_Name(t)
            self.bound.add(t.id)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for x in t.elts:
                self.target(x)
        elif isinstance(t, ast.Starred):
            self.target(t.value)
        elif isinstance(t, ast.Subscript):
            self.expr(t.value)
            self.expr(t.slice)
        elif (isinstance(t, ast.Attribute) and t.attr == "row_factory"):
            self.expr(t.value)                       # `conn.row_factory = sqlite3.Row` (the value is checked)
        else:
            self.fail("assignment target not allowed")

    def stmts(self, body) -> None:
        for s in body:
            self.stmt(s)

    def stmt(self, s: ast.stmt) -> None:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            self.fail("snippet too large")
        k = type(s)
        if k is ast.Expr:
            self.expr(s.value)
        elif k is ast.Assign:
            self.expr(s.value)
            for t in s.targets:
                self.target(t)
                if isinstance(t, ast.Attribute):
                    v = s.value
                    if not (isinstance(v, ast.Attribute) and v.attr == "Row"):
                        self.fail("row_factory must be sqlite3.Row")
        elif k is ast.AugAssign:
            if not isinstance(s.op, ASSIGN_OPS) or not isinstance(s.target, (ast.Name, ast.Subscript)):
                self.fail("augmented assignment")
            self.expr(s.value)
            self.target(s.target)
        elif k is ast.For:
            if s.type_comment:
                self.fail("type comment")
            self.expr(s.iter)
            self.target(s.target)
            self.stmts(s.body)
            self.stmts(s.orelse)
        elif k is ast.If:
            self.expr(s.test)
            self.stmts(s.body)
            self.stmts(s.orelse)
        elif k is ast.With:
            for it in s.items:
                self.expr(it.context_expr)
                if it.optional_vars is not None:
                    self.target(it.optional_vars)
            self.stmts(s.body)
        elif k is ast.Try:
            self.stmts(s.body)
            for h in s.handlers:
                t = h.type
                names = [t] if t is not None and not isinstance(t, ast.Tuple) else list(getattr(t, "elts", []))
                for x in names:
                    ok = (isinstance(x, ast.Name) and x.id in EXCEPT_OK) or \
                         (isinstance(x, ast.Attribute) and x.attr in ATTRS["sqlite3"])
                    if not ok:
                        self.fail("except clause")
                if h.name:
                    self.bound.add(h.name)
                self.stmts(h.body)
            self.stmts(s.orelse)
            self.stmts(s.finalbody)
        elif k is ast.Import:
            for a in s.names:
                if a.name not in MODULES:
                    self.fail(f"import {a.name} is not allowed")
                self.bound.add((a.asname or a.name).split(".")[0])
        elif k is ast.ImportFrom:
            if s.level or s.module not in FROM_OK or any(a.name not in FROM_OK[s.module] for a in s.names):
                self.fail("from-import not allowed")
            for a in s.names:
                self.bound.add(a.asname or a.name)
        elif k in (ast.Pass, ast.Break, ast.Continue):
            pass
        else:
            self.fail(f"{k.__name__} is not allowed")

    def run(self, tree: ast.Module) -> List[str]:
        self.bound: set = set()
        self.stmts(tree.body)
        return self.paths


def check(code: str) -> List[str]:
    """The database paths a snippet opens (all `mode=ro`), or Reject."""
    if not isinstance(code, str) or not code.strip():
        raise Reject("empty snippet")
    if len(code) > MAX_CODE or "\x00" in code or code.startswith("﻿"):
        raise Reject("snippet too long, or a NUL / byte-order mark")
    try:
        code.encode("utf-8")
    except UnicodeEncodeError:
        raise Reject("not valid UTF-8") from None
    if any(_CODING.search(line) for line in code.split("\n")[:2]):
        raise Reject("a source-encoding declaration (the server's python could read another text)")
    try:
        tree = ast.parse(code, mode="exec")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise Reject(f"does not parse ({type(e).__name__})") from None
    try:
        return _Checker().run(tree)
    except RecursionError:
        raise Reject("nested too deeply") from None
