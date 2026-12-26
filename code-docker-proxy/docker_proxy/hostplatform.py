# SPDX-License-Identifier: MPL-2.0
"""Host platform profile (ERI_HOST_PLATFORM) for the bind-mount checks.

Same data and semantics as code-runner's `code_runner/hostplatform.py`: the one
file `apps/eri-cli/core/policy/platforms.json`; forbidden paths = `core` + the
selected profile; unset → the file's default (`generic`); an unknown value →
`strict` (core + every profile: never fewer forbidden paths); file missing or
unreadable → RuntimeError at import, so the proxy does not start.
Lookup: `ERI_PLATFORMS_FILE`, `platforms.json` next to this module (the image
copies it there), the repository copy (tests).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

ENV = "ERI_HOST_PLATFORM"
STRICT = "strict"


def load_data() -> dict:
    here = Path(__file__).resolve().parent
    cands = [Path(os.environ["ERI_PLATFORMS_FILE"])] if os.environ.get("ERI_PLATFORMS_FILE") else []
    cands += [here / "platforms.json", here.parents[1] / "apps" / "eri-cli" / "core" / "policy" / "platforms.json"]
    for p in cands:
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise RuntimeError(f"platform profiles unreadable: {p}: {e}") from e
    raise RuntimeError("platform profiles not found (platforms.json); "
                       "set ERI_PLATFORMS_FILE or rebuild the image")


def resolve(value: Optional[str], data: Optional[dict] = None) -> Tuple[str, Tuple[str, ...]]:
    """(profile name, forbidden bind paths) for an ERI_HOST_PLATFORM value."""
    data = load_data() if data is None else data
    profiles = data["profiles"]
    name = (value or "").strip().lower() or data["default"]
    chosen = [profiles[name]] if name in profiles else list(profiles.values())
    if name not in profiles:
        name = STRICT
    paths = list(data["core"]["bind_forbidden"]) + [x for p in chosen for x in p.get("bind_forbidden", [])]
    return name, tuple(dict.fromkeys(paths))


NAME, BIND_FORBIDDEN = resolve(os.environ.get(ENV))
if NAME == STRICT:
    print(f"warning: {ENV}={os.environ.get(ENV)!r} is not a known platform profile; "
          f"using '{STRICT}' (the rules of every profile together)", file=sys.stderr)
