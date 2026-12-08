# SPDX-License-Identifier: AGPL-3.0-only
"""Write (and remove) the hook configuration of a CLI: merge, diff, backup, confirm (SPEC §810.5).

Only the file named by `--target` is ever touched. Existing hooks (privacy-guard...) are kept.
The old `log-coding-session.py` SessionEnd hook, which would double-write the same
session, is removed in the same diff.
"""
from __future__ import annotations

import difflib
import json
import os
import shlex
import shutil
import stat
import sys
import tempfile
import time

MARK = "ERI_CAPTURE_HOOK=1"
LEGACY = "log-coding-session.py"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: event -> (matcher or None, timeout seconds)
CLAUDE_EVENTS = {"SessionStart": (None, 3), "UserPromptSubmit": (None, 2),
                 "PostToolUse": ("Edit|Write|MultiEdit|NotebookEdit|Bash", 2), "Stop": (None, 2), "SessionEnd": (None, 2)}
CODEX_EVENTS = {"SessionStart": ("startup|resume", 3), "UserPromptSubmit": (None, 2),
                "PostToolUse": ("^(Bash|apply_patch)$", 2), "Stop": (None, 2), "SessionEnd": (None, 1)}


def python_for_hooks() -> str:
    """The interpreter a hook will run. `sys.executable` can be the real binary behind a wrapper that sets
    LD_LIBRARY_PATH (the persistent runtime of the reference server): it then dies with a missing libpython and
    every hook fails silently. Use it only if it starts in a clean environment, else the `python3` of the PATH."""
    import subprocess
    try:
        if subprocess.run([sys.executable, "-c", "pass"], env={"PATH": os.environ.get("PATH", "")},
                          capture_output=True, timeout=10).returncode == 0:
            return sys.executable
    except (OSError, subprocess.SubprocessError):
        pass
    return shutil.which("python3") or sys.executable


def hook_command(client: str, command: str = "") -> str:
    exe = " ".join(shlex.quote(x) for x in shlex.split(command)) if command else \
        f"{shlex.quote(python_for_hooks())} {shlex.quote(os.path.join(HERE, 'bin', 'eri-capture'))}"
    return f"{MARK} {exe} hook {client}"


def _is_ours(entry: dict) -> bool:
    return any(MARK in str(h.get("command", "")) for h in entry.get("hooks", []))


def _is_legacy(entry: dict) -> bool:
    return any(LEGACY in str(h.get("command", "")) for h in entry.get("hooks", []))


def merge_hooks(cfg: dict, client: str, events: dict, command: str = "", remove: bool = False) -> dict:
    cfg = json.loads(json.dumps(cfg))
    hooks = cfg.setdefault("hooks", {})
    cmd = hook_command(client, command)
    for ev in events:
        entries = [e for e in hooks.get(ev, []) if not _is_ours(e)]
        if ev == "SessionEnd" and not remove:
            entries = [e for e in entries if not _is_legacy(e)]        # would double-write
        if not remove:
            matcher, timeout = events[ev]
            entry = {"hooks": [{"type": "command", "command": cmd, "timeout": timeout}]}
            if matcher:
                entry = {"matcher": matcher, **entry}
            entries.append(entry)
        if entries:
            hooks[ev] = entries
        else:
            hooks.pop(ev, None)
    if not hooks:
        cfg.pop("hooks", None)
    return cfg


def _dumps(d: dict) -> str:
    return json.dumps(d, indent=2, ensure_ascii=False) + "\n"


def diff(old: str, new: str, name: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"{name} (current)", f"{name} (new)"))


def _confirm(yes: bool, out) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        out.write("Not a terminal and no --yes: nothing written.\n")
        return False
    return input("Write this change? [y/N] ").strip().lower() in ("y", "yes")


def write_with_backup(target: str, new_text: str) -> str:
    """Backup with the original's permissions, then an atomic replace through an unpredictable temp file in the
    same folder (`mkstemp`: O_EXCL, 0600) that gets the original's mode. A symlink target is written where it points."""
    target = os.path.realpath(target)
    folder = os.path.dirname(target)
    os.makedirs(folder, exist_ok=True)
    bak, mode = "", 0o600
    if os.path.exists(target):
        mode = stat.S_IMODE(os.stat(target).st_mode)
        bak = f"{target}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(target, bak)
        os.chmod(bak, mode)
    fd, tmp = tempfile.mkstemp(prefix=".eri-capture-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new_text)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return bak


def run(action: str, client: str, target: str, yes: bool, command: str = "", out=None) -> int:
    out = out or sys.stdout
    remove = action == "uninstall"
    if client == "pi":
        return _pi(target, yes, remove, out)
    events = CLAUDE_EVENTS if client == "claude" else CODEX_EVENTS
    old_text = ""
    cfg: dict = {}
    if os.path.exists(target):
        with open(target, encoding="utf-8") as f:
            old_text = f.read()
        try:
            cfg = json.loads(old_text or "{}")
        except ValueError:
            out.write(f"{target} is not valid JSON: nothing written.\n")
            return 2
    new_text = _dumps(merge_hooks(cfg, client, events, command, remove))
    if new_text == old_text:
        out.write("Nothing to change.\n")
        return 0
    out.write(diff(old_text, new_text, os.path.basename(target)) + "\n")
    if not _confirm(yes, out):
        return 1
    bak = write_with_backup(target, new_text)
    out.write(f"Written {target}" + (f" (backup {bak})" if bak else "") + "\n")
    if client == "codex":
        out.write("Codex asks you to trust new hooks once: run /hooks in Codex.\n")
    return 0


def _pi(target: str, yes: bool, remove: bool, out) -> int:
    """Pi: copy the extension file to `--target` (a path like <pi home>/agent/extensions/eri-capture.ts)."""
    src = os.path.join(HERE, "pi", "eri-capture.ts")
    if remove:
        if not os.path.exists(target):
            out.write("Nothing to remove.\n")
            return 0
        with open(target, encoding="utf-8", errors="replace") as f:
            if "eri-capture for Pi" not in f.read(2000):
                out.write(f"{target} is not an eri-capture extension: not deleted.\n")
                return 2
        out.write(f"Would delete {target}\n")
        if not _confirm(yes, out):
            return 1
        os.remove(target)
        return 0
    with open(src, encoding="utf-8") as f:
        new_text = f.read().replace('"__ERI_CAPTURE_BIN__"', json.dumps(os.path.join(HERE, "bin", "eri-capture")))
    old_text = open(target, encoding="utf-8").read() if os.path.exists(target) else ""
    if old_text == new_text:
        out.write("Nothing to change.\n")
        return 0
    out.write(diff(old_text, new_text, os.path.basename(target)) + "\n")
    if not _confirm(yes, out):
        return 1
    bak = write_with_backup(target, new_text)
    out.write(f"Written {target}" + (f" (backup {bak})" if bak else "") + "\n")
    return 0
