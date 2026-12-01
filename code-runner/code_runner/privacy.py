# SPDX-License-Identifier: AGPL-3.0-only
"""privacy-guard before every push of a Code session (docs/dev/privacy-guard.md).

The git hooks of the host do not run here: the runner calls git with
`core.hooksPath=/dev/null` (#380), on purpose — a hook in a sandbox-writable
repository is code chosen by the sandbox. So the runner runs the engine itself,
on what the push would send, before the push:

- every commit reachable from HEAD and not on any remote-tracking branch
  (contents, file names and commit messages), and
- the title and body of a draft PR, before it is opened.

The engine is `scripts/privacy-guard/privacy_guard.py`, copied into the image
as `code_runner/privacy_guard.py` (loaded from the repository in tests).
The owner's personal blocklist comes from a READ-ONLY mount:

    PRIVACY_GUARD_FINGERPRINTS   default /run/privacy/fingerprints.txt
    PRIVACY_GUARD_SALT_FILE      default /run/privacy/salt

Without them only the generic rules run (and the runner logs it once).
The repository's own `.privacy-guard.json` is read as committed at the
session's BASE, not from the workspace: the sandbox cannot widen it.
"""
from __future__ import annotations

import functools
import importlib.util
import logging
import os
import sys
from typing import Any, Callable, List, Optional, Sequence

log = logging.getLogger("code_runner.privacy")

DEFAULT_FINGERPRINTS = "/run/privacy/fingerprints.txt"
DEFAULT_SALT = "/run/privacy/salt"
_warned = False


@functools.lru_cache(maxsize=1)
def engine() -> Any:
    try:
        from . import privacy_guard  # type: ignore[attr-defined]  # the image's copy
        return privacy_guard
    except ImportError:
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "..", "..", "scripts", "privacy-guard", "privacy_guard.py")
        name = "code_runner_privacy_guard"
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise RuntimeError("privacy-guard engine not found") from None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod             # dataclasses resolve annotations through it
        spec.loader.exec_module(mod)
        return mod


class PrivacyBlocked(RuntimeError):
    pass


def blocklist() -> Any:
    global _warned
    pg = engine()
    fp = os.environ.get(pg.ENV_FINGERPRINTS) or DEFAULT_FINGERPRINTS
    salt = os.environ.get(pg.ENV_SALT_FILE) or DEFAULT_SALT
    bl, warn = pg.load_blocklist(fp, salt, env={})
    if warn and not _warned:
        _warned = True
        log.warning("privacy-guard: %s", warn)
    return bl


def config_at(read_blob: Callable[[str], Optional[str]], base: Optional[str]) -> Any:
    """The repository config as committed at `base` (defaults if absent)."""
    pg = engine()
    text = read_blob(f"{base}:{pg.CONFIG_NAME}") if base else None
    try:
        return pg.Config.from_text(text or "")
    except (ValueError, AttributeError, TypeError):
        return pg.Config.from_text("")          # unreadable: the defaults (stricter)


def _message(findings: Sequence[Any], what: str) -> str:
    pg = engine()
    lines = [f"{f.path}{':' + str(f.line) if f.line else ''} {f.rule}" for f in findings[:10]]
    more = f" (+{len(findings) - 10} more)" if len(findings) > 10 else ""
    return (f"{what} refused by privacy-guard: {len(findings)} finding(s): " + "; ".join(lines) + more
            + ". The values are not shown. " + pg.ADVICE)


def check_patch(patch: str, cfg: Any, what: str = "push") -> None:
    pg = engine()
    found = pg.scan_patch(patch, cfg, blocklist())
    if found:
        raise PrivacyBlocked(_message(found, what))


def check_text(label: str, text: str, cfg: Any, what: str = "pull request") -> None:
    pg = engine()
    found = pg.scan_text(label, text or "", cfg, blocklist())
    if found:
        raise PrivacyBlocked(_message(found, what))


def push_log_args() -> List[str]:
    """`git log` arguments for what a push of HEAD would send."""
    pg = engine()
    return ["log", "-p", "--diff-merges=remerge", pg.COMMIT_FORMAT, *pg.DIFF_OPTS,
            "HEAD", "--not", "--remotes", "--"]
