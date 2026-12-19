# SPDX-License-Identifier: MPL-2.0
"""The connector catalogue as one JSON file, for consumers that are not Python (the future Rust ingest worker).

    python -m brain_core.connectors.export_catalog            # print
    python -m brain_core.connectors.export_catalog --write    # rewrite shared/ingest-golden/connectors.catalog.json
    python -m brain_core.connectors.export_catalog --check    # exit 1 when the committed file is stale (CI test)

The connectors stay in Python (their cards are served by eri-brain-api); another engine reads this export
instead of a second copy of the catalogue. Only the built-in connectors (`brain_core/connectors/*.py`) are
exported, never add-ons from CONNECTORS_EXTRA_DIRS: the file is committed and must not depend on the machine.

Per connector: the catalogue entry exactly as the API serves it (`Connector.meta()`: fields with their `secret`
flag, env names, scope, routing...), plus what an ingest engine needs and the API does not show: the
`source` name recorded in `ingest_source_status` and the declared `ingest_sources` with their cycle order.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

FORMAT = 1
OUT = Path(__file__).resolve().parents[3] / "shared" / "ingest-golden" / "connectors.catalog.json"


def build() -> dict:
    from brain_core.connectors import registry
    # built-ins only: an add-on found through ERI_EXTRA_CONNECTORS lives in another module tree
    classes = {k: c for k, c in registry._discover().items() if c.__module__.startswith("brain_core.connectors.")}
    connectors = {}
    for key in sorted(classes):
        cls = classes[key]
        entry = cls.meta()
        entry["source"] = cls.source_name()
        entry["ingest_sources"] = [{"id": sid, "target": target, "order": int(order)}
                                   for sid, target, order in (getattr(cls, "ingest_sources", ()) or ())]
        connectors[key] = entry
    sources = sorted(((s["order"], s["id"], key, s["target"]) for key, e in connectors.items()
                      for s in e["ingest_sources"]))
    return {"format": FORMAT,
            "connectors": connectors,
            "ingest_cycle": [{"order": o, "source": sid, "connector": key, "target": t} for o, sid, key, t in sources]}


def render() -> str:
    return json.dumps(build(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main(argv: list) -> int:
    text = render()
    if "--write" in argv:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(text, encoding="utf-8")
        return 0
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT} is stale: run `cd packages && python -m brain_core.connectors.export_catalog --write`",
                  file=sys.stderr)
            return 1
        return 0
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
