# SPDX-License-Identifier: AGPL-3.0-only
"""A dependency-free Prometheus text exposition (version 0.0.4).

`prometheus_client` is in none of the services' lock files; adding it would mean regenerating
every lock for what is, here, a handful of gauges and counters. This renders them: names, help,
type, labels. Counts and states only: never a user id, a path with an id, a token or a text.
"""
from __future__ import annotations

import re
from typing import Iterable, Mapping, Optional, Tuple

_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
Sample = Tuple[Optional[Mapping[str, str]], float]


def _esc(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render(metrics: Iterable[Tuple[str, str, str, Iterable[Sample]]]) -> str:
    """metrics: (name, type 'gauge'|'counter', help, [(labels or None, value), ...])."""
    out = []
    for name, kind, help_, samples in metrics:
        if not _NAME.match(name):
            raise ValueError(f"bad metric name {name!r}")
        out.append(f"# HELP {name} {help_}")
        out.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            lab = ""
            if labels:
                lab = "{" + ",".join(f'{k}="{_esc(v)}"' for k, v in sorted(labels.items())) + "}"
            out.append(f"{name}{lab} {float(value):g}")
    return "\n".join(out) + "\n"


CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
