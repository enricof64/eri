# SPDX-License-Identifier: MPL-2.0
"""The ONLY tools a mail profile's model may call, and the code that enforces it (SPEC §845.4).

Three read-only retrieval tools over public repository material. The guard, not the prompt, decides:

- the model is OFFERED only the schemas of the profile's allowlist; a call to any other name (a tool of the agent, `create_task`,
  `send_mail`, `add_memory`, a tool the mail invented) is REFUSED, audited and never reaches a backend;
- the arguments are reduced to one `query` string; whatever else the model (or the mail behind it) passes is dropped;
- the PROJECT SCOPE comes from the profile (`project_id`), never from the arguments: a profile bound to a project reaches that
  project's material only, and the backend is handed the scope as a keyword the model cannot set;
- results are capped and wrapped as untrusted data;
- there is no tool for memories, Brain documents, tasks, notes or mail: nothing personal is reachable from a mail run.

Backends are adapters: `RepoCheckoutBackend` (default, stdlib, a read-only checkout named by `MAIL_PROFILES_REPO_ROOT`, or per project by
`MAIL_PROFILES_PROJECT_ROOTS`) or any object with `async run(tool, query, *, project_id)`.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Protocol

from . import mail_profiles
from .untrusted import wrap_untrusted

log = logging.getLogger("brain-assist.mail-profile-tools")
MAX_ROUNDS = 4
MAX_CALLS = 6
MAX_RESULT = 3000
MAX_QUERY = 300

SCHEMAS: Dict[str, Dict[str, Any]] = {
    name: {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": {"query": {"type": "string", "maxLength": MAX_QUERY}},
                       "required": ["query"], "additionalProperties": False}}}
    for name, desc in mail_profiles.TOOLS.items()}


class ToolBackend(Protocol):
    async def run(self, tool: str, query: str, *, project_id: Optional[str]) -> str: ...


class UnavailableBackend:
    async def run(self, tool: str, query: str, *, project_id: Optional[str]) -> str:
        return "This tool is not configured on this install."


_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "secrets", ".github"}
_SKIP_FILES = re.compile(r"(^\.env|\.pem$|\.key$|\.p12$|id_rsa|credentials|secret)", re.I)
_TEXT = {".py", ".js", ".mjs", ".ts", ".kt", ".swift", ".go", ".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".sh", ".html", ".css"}
_DEF = r"^\s*(?:async\s+)?(?:def|class|function|func|fun|struct|interface|export\s+(?:async\s+)?function|const)\s+{q}\b"


class RepoCheckoutBackend:
    """Reads a local checkout. Never writes, never follows a symlink out of the root, skips secrets and VCS folders."""

    def __init__(self, root: str = "", project_roots: Optional[Dict[str, str]] = None):
        self.root = root
        self.project_roots = project_roots or {}

    @classmethod
    def from_env(cls) -> "RepoCheckoutBackend":
        try:
            pr = json.loads(os.getenv("MAIL_PROFILES_PROJECT_ROOTS", "") or "{}")
        except ValueError:
            pr = {}
        return cls(os.getenv("MAIL_PROFILES_REPO_ROOT", "").strip(), pr if isinstance(pr, dict) else {})

    def _root_for(self, project_id: Optional[str]) -> str:
        if project_id:                                   # a bound profile: ONLY its own project's checkout
            return str(self.project_roots.get(project_id) or "")
        return self.root

    def _files(self, root: str, only_docs: bool):
        base = os.path.realpath(root)
        for dp, dns, fns in os.walk(base, followlinks=False):
            dns[:] = [d for d in dns if d not in _SKIP_DIRS and not os.path.islink(os.path.join(dp, d))]
            for fn in fns:
                full = os.path.join(dp, fn)
                if (os.path.islink(full) or _SKIP_FILES.search(fn) or os.path.splitext(fn)[1].lower() not in _TEXT
                        or not os.path.realpath(full).startswith(base + os.sep)):
                    continue
                rel = os.path.relpath(full, base)
                if only_docs and not (rel.startswith("docs" + os.sep) or fn.lower().startswith(("readme", "faq"))):
                    continue
                yield rel, full

    async def run(self, tool: str, query: str, *, project_id: Optional[str]) -> str:
        root = self._root_for(project_id)
        if not root or not os.path.isdir(root):
            return "No repository is available for this address."
        q = query.strip()[:MAX_QUERY]
        if len(q) < 2:
            return "The query is too short."
        pat = re.compile(_DEF.format(q=re.escape(q)), re.I) if tool == "code_graph" else re.compile(re.escape(q), re.I)
        out: List[str] = []
        for rel, full in self._files(root, only_docs=(tool == "faq_spec")):
            try:
                if os.path.getsize(full) > 400_000:
                    continue
                with open(full, encoding="utf-8", errors="replace") as f:
                    for n, line in enumerate(f, 1):
                        if pat.search(line):
                            out.append(f"{rel}:{n}: {line.strip()[:160]}")
                            if len(out) >= 25:
                                return "\n".join(out)
            except OSError:
                continue
        return "\n".join(out) or self._fuzzy(root, q, only_docs=(tool == "faq_spec"), code=(tool == "code_graph"))

    _STOP = {"the", "and", "for", "how", "what", "which", "where", "does", "that", "this", "with", "from", "into", "can", "you", "your",
             "are", "not", "any", "have", "has", "use", "used", "about", "when", "why", "who", "come", "dove", "che", "per", "con", "una"}

    def _fuzzy(self, root: str, q: str, *, only_docs: bool, code: bool) -> str:
        """No exact phrase: rank files by how many DIFFERENT words of the query they hold (a word in the path counts triple)
        and show the best lines of the best files. Words are matched whole, so `mail` does not light up `email` noise."""
        words = sorted({w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", q.replace("/", " ")) if w.lower() not in self._STOP})[:8]
        if not words:
            return "No match."
        pats = {w: re.compile(r"(?<![A-Za-z0-9])" + re.escape(w) + r"(?![A-Za-z0-9])|" + re.escape(w.replace("_", "-")), re.I) for w in words}
        scored: List[Any] = []
        for rel, full in self._files(root, only_docs=only_docs):
            try:
                if os.path.getsize(full) > 400_000:
                    continue
                hit_words, lines = set(), []
                low_rel = rel.lower().replace("-", "_")
                for w in words:
                    if w.replace("-", "_") in low_rel:
                        hit_words.add(w)
                path_bonus = 3 * len(hit_words)
                with open(full, encoding="utf-8", errors="replace") as f:
                    for n, line in enumerate(f, 1):
                        got = [w for w, pt in pats.items() if pt.search(line)]
                        if got:
                            hit_words.update(got)
                            lines.append((len(got), n, line.strip()[:160]))
                if hit_words:
                    lines.sort(key=lambda t: (-t[0], t[1]))
                    scored.append((len(hit_words) + path_bonus, rel, lines[:3]))
            except OSError:
                continue
        scored.sort(key=lambda t: (-t[0], t[1]))
        out: List[str] = []
        for _, rel, lines in scored[:6]:
            for _c, n, text in lines:
                out.append(f"{rel}:{n}: {text}")
            if not lines:
                out.append(f"{rel}: (name matches)")
        return "\n".join(out[:25]) or "No match."


_DEFAULT: Dict[str, Any] = {}


def default_backend() -> ToolBackend:
    if "b" not in _DEFAULT:
        b = RepoCheckoutBackend.from_env()
        _DEFAULT["b"] = b if (b.root or b.project_roots) else UnavailableBackend()
    return _DEFAULT["b"]


class ToolGuard:
    def __init__(self, profile: Dict[str, Any], backend: Optional[ToolBackend] = None, actor: str = "mail-run"):
        pr = mail_profiles.PRESETS[profile["preset"]]
        # effective allowlist = the profile's list ∩ the preset's ceiling ∩ the in-code catalog
        self.allowed = frozenset(t for t in profile.get("tools") or [] if t in pr.tools_max and t in mail_profiles.TOOLS)
        self.pid = profile["id"]
        self.project_id = profile.get("project_id") or None
        self.backend = backend or default_backend()
        self.calls = 0
        self.denied = 0
        self.used: List[str] = []                  # the NAMES of the tools that ran, for the owner's timeline (SPEC §941.5F)

    def schemas(self) -> List[Dict[str, Any]]:
        return [SCHEMAS[t] for t in mail_profiles.TOOLS if t in self.allowed]

    async def call(self, name: str, raw_args: Any) -> str:
        name = str(name or "")[:64]
        if name not in self.allowed:
            self.denied += 1
            mail_profiles.audit("mail-run", "tool.denied", profile=self.pid, tool=name)
            return "Tool not available."
        if self.calls >= MAX_CALLS:
            return "Tool call limit reached for this mail."
        self.calls += 1
        self.used.append(name)
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
        except ValueError:
            args = {}
        q = args.get("query") if isinstance(args, dict) else None
        if not isinstance(q, str) or not q.strip():
            return "A `query` string is required."
        try:
            res = await self.backend.run(name, q.strip()[:MAX_QUERY], project_id=self.project_id)
        except Exception:  # noqa: BLE001 - a tool failing is a normal answer to the model
            log.exception("mail tool %s failed", name)
            res = "The tool failed."
        mail_profiles.audit("mail-run", "tool.call", profile=self.pid, tool=name, project=self.project_id, chars=len(res))
        return wrap_untrusted(f"repository ({name})", str(res)[:MAX_RESULT])
