# SPDX-License-Identifier: MPL-2.0
"""Host platform profile (ERI_HOST_PLATFORM): the host-specific paths of the rules.

The data lives in ONE file, `apps/eri-cli/core/policy/platforms.json`, shared with
code-docker-proxy and the runner gate (eri-pi). This module only loads it:

- effective rules = `core` (valid on any Linux/macOS host) + the selected profile;
- `ERI_HOST_PLATFORM` unset or empty → the file's `default` (`generic`);
- an unknown value → `strict`: core + EVERY profile, i.e. never fewer rules than
  any real profile (fail closed), with a warning on stderr;
- the file missing or unreadable → ImportError-time RuntimeError: the service
  refuses to start rather than run without its denylists.

Lookup of the file: `ERI_PLATFORMS_FILE`, then `platforms.json` next to this
module (the image copies it there), then the repository copy (tests).
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

ENV = "ERI_HOST_PLATFORM"
STRICT = "strict"
_LIST_KEYS = ("read_deny_trees", "walk_deny_roots", "workspace_forbidden_roots", "bind_forbidden")


def _candidates() -> Tuple[Path, ...]:
    here = Path(__file__).resolve().parent
    out = []
    if os.environ.get("ERI_PLATFORMS_FILE"):
        out.append(Path(os.environ["ERI_PLATFORMS_FILE"]))
    out.append(here / "platforms.json")
    out.append(here.parents[1] / "apps" / "eri-cli" / "core" / "policy" / "platforms.json")
    return tuple(out)


def load_data() -> dict:
    for p in _candidates():
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise RuntimeError(f"platform profiles unreadable: {p}: {e}") from e
    raise RuntimeError("platform profiles not found (platforms.json); "
                       "set ERI_PLATFORMS_FILE or rebuild the image")


@dataclass(frozen=True)
class Profile:
    name: str                          # generic | unraid | … | strict
    requested: str                     # the raw value of ERI_HOST_PLATFORM
    read_deny_trees: Tuple[str, ...]   # host_ls/host_read denylist (whole trees)
    walk_deny_roots: Tuple[str, ...]   # regexes: a host walker may not start here
    workspace_forbidden_roots: Tuple[str, ...]  # CODE_ROOT / extra repos never here
    bind_forbidden: Tuple[str, ...]    # host paths never bind-mounted (proxy)
    share_views_roots: Tuple[str, ...]  # "/mnt": /mnt/<pool>/x are views of one share


def resolve(value: Optional[str], data: Optional[dict] = None) -> Profile:
    """The effective profile for an ERI_HOST_PLATFORM value."""
    data = load_data() if data is None else data
    profiles: Dict[str, dict] = data["profiles"]
    core = data["core"]
    raw = (value or "").strip()
    name = raw.lower() or data["default"]
    chosen = [profiles[name]] if name in profiles else list(profiles.values())
    if name not in profiles:
        name = STRICT
    lists = {k: tuple(dict.fromkeys(
        list(core.get(k, [])) + [x for p in chosen for x in p.get(k, [])])) for k in _LIST_KEYS}
    views = tuple(dict.fromkeys(p["share_views_root"] for p in chosen if p.get("share_views_root")))
    return Profile(name=name, requested=raw, share_views_roots=views, **lists)


def current() -> Profile:
    prof = resolve(os.environ.get(ENV))
    if prof.name == STRICT:
        print(f"warning: {ENV}={prof.requested!r} is not a known platform profile; "
              f"using '{STRICT}' (the rules of every profile together)", file=sys.stderr)
    return prof


PROFILE = current()
