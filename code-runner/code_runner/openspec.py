# SPDX-License-Identifier: MPL-2.0
"""OpenSpec in a Code session: the CLI operations the RUNNER performs and the
plan documents it reads back (SPEC §25.16).

The CLI (`@fission-ai/openspec`, pinned in the code-sandbox image) runs in a
throwaway sandbox with NO network, mounted on the session workspace only —
like the check command. The agent never runs `init`, `new change` or
`archive`: the runner does, so the read-only policy of the planning phase can
stay exact (the agent writes only `openspec/changes/<change>/`).

`openspec init` creates `openspec/` in the project: only with the owner's
consent (`openspec_init: true` on the session), never in classic/auto mode.
"""
from __future__ import annotations

import json
import os
import shlex
from typing import Any, Dict, List, Optional

from . import modes, paths

DOC_CHARS = 60_000          # per document returned to the clients
SPEC_FILES = 30

INIT = ["init", "--tools", "none", "--no-animation", "."]


def has_root(path: str) -> bool:
    """The project already uses OpenSpec (an `openspec/` folder with a config
    or specs/changes)."""
    base = os.path.join(path, "openspec")
    return os.path.isdir(base) and any(os.path.exists(os.path.join(base, x))
                                       for x in ("config.yaml", "config.yml", "specs", "changes"))


def changes_taken(path: str) -> List[str]:
    """Names of active and archived changes (archived ones as `YYYY-MM-DD-name`)."""
    out: List[str] = []
    base = os.path.join(path, "openspec", "changes")
    for d in (base, os.path.join(base, "archive")):
        try:
            out += [x for x in os.listdir(d) if not x.startswith(".") and x != "archive"]
        except OSError:
            pass
    return out


def command(args: List[str]) -> str:
    """The shell command run in the sandbox (arguments quoted; change names are
    validated by `modes.CHANGE_RX` anyway)."""
    return "openspec " + " ".join(shlex.quote(a) for a in args)


def _read(path: str, n: int = DOC_CHARS, root: Optional[str] = None) -> Optional[str]:
    try:
        if root is None:
            f = open(path, encoding="utf-8", errors="replace")
        else:
            f = open(paths.open_inside(root, path), encoding="utf-8", errors="replace")
        with f:
            text = f.read(n + 1)
    except OSError:
        return None
    return text if len(text) <= n else text[:n] + "\n…"


def change_dir(ws_path: str, plan: Dict[str, Any]) -> str:
    if plan.get("archived_as"):
        return os.path.join(ws_path, "openspec", "changes", "archive", plan["archived_as"])
    return os.path.join(ws_path, "openspec", "changes", plan.get("change") or "_")


def docs(ws_path: str, plan: Dict[str, Any]) -> Dict[str, Any]:
    """The plan documents of a session: proposal, design, tasks (raw + parsed)
    and the delta specs. Missing files are None."""
    d = change_dir(ws_path, plan)
    out: Dict[str, Any] = {"change": plan.get("change"), "path": os.path.relpath(d, ws_path)
                           if os.path.isdir(d) else None}
    for name in ("proposal", "design", "tasks"):
        out[name] = _read(os.path.join(d, f"{name}.md"), root=ws_path)
    specs: List[Dict[str, str]] = []
    base = os.path.join(d, "specs")
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for fn in sorted(filenames):
            if fn.endswith(".md") and len(specs) < SPEC_FILES:
                specs.append({"path": os.path.relpath(os.path.join(dirpath, fn), base),
                              "text": _read(os.path.join(dirpath, fn), 20_000, root=ws_path) or ""})
    out["specs"] = specs
    meta = _read(os.path.join(d, ".openspec.yaml"), 4000, root=ws_path) or ""
    out["skip_specs"] = any(line.strip().replace(" ", "") == "skip_specs:true" for line in meta.splitlines())
    out["tasks_list"] = modes.parse_tasks(out["tasks"] or "")
    return out


def tasks_path(ws_path: str, plan: Dict[str, Any]) -> str:
    return os.path.join(change_dir(ws_path, plan), "tasks.md")


def tick(ws_path: str, plan: Dict[str, Any], line_no: int) -> None:
    """The runner ticks a task the agent completed but forgot to mark (same
    owner as before: the file belongs to the share's uid)."""
    p = tasks_path(ws_path, plan)
    with open(paths.open_inside(ws_path, p), encoding="utf-8") as f:
        text = f.read()
        st = os.fstat(f.fileno())
    fd = paths.open_inside(ws_path, p, os.O_WRONLY | os.O_TRUNC)   # never through a symlink
    with open(fd, "w", encoding="utf-8") as f:
        f.write(modes.mark_done(text, line_no))
        f.flush()
        if os.geteuid() == 0:
            try:
                os.fchown(f.fileno(), st.st_uid, st.st_gid)
            except OSError:
                pass


def archived_as(ws_path: str, change: str) -> Optional[str]:
    """The archive folder of `change` when it has been archived (its active
    folder is gone and `archive/<date>-<change>` exists). The filesystem is the
    truth: the CLI's stdout can be lost when a short container exits."""
    base = os.path.join(ws_path, "openspec", "changes")
    if os.path.isdir(os.path.join(base, change)):
        return None
    try:
        hits = sorted(x for x in os.listdir(os.path.join(base, "archive")) if x.endswith("-" + change))
    except OSError:
        return None
    return hits[-1] if hits else None


NOISE = ("WARNING: Your kernel does not support swap limit",)


def clean_output(text: str) -> str:
    """CLI output without the Docker daemon's own warnings."""
    return "\n".join(line for line in (text or "").splitlines() if not line.startswith(NOISE)).strip()


def parse_json_tail(out: str) -> Optional[Dict[str, Any]]:
    """The JSON document an `--json` command printed (after any banner)."""
    s = (out or "").strip()
    dec = json.JSONDecoder()
    i = s.find("{")
    while i != -1:
        try:
            obj, _end = dec.raw_decode(s, i)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        i = s.find("{", i + 1)
    return None
