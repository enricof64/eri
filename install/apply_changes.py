#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Apply the host changes the person approved in the ERI setup chat (docs/design/2026-11-17-conversational-setup.md §19.2).

    ./install.sh --apply-changes eri-changes.json [--yes]

The change set holds TYPED proposals, never commands. This program re-validates every one with the same allow-list the chat used
(brain-assist/assist/hostchanges.py, loaded by path: one list), prints the exact diff, asks a SECOND yes on the keyboard (`--yes`
skips it for scripted use and is refused without a TTY unless given), then writes ONLY `docker-compose.override.yml`, the
`COMPOSE_PROFILES` line of `.env`, an empty folder, or runs `docker compose up -d <service>` / `docker compose pull <service>`.
A change set older than 30 minutes is refused. Nothing is run as root by this program.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys


def _load():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(os.path.dirname(here), "brain-assist", "assist", "hostchanges.py")
    spec = importlib.util.spec_from_file_location("eri_hostchanges", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["eri_hostchanges"] = mod
    spec.loader.exec_module(mod)
    return mod


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    yes = "--yes" in args
    files = [a for a in args if not a.startswith("--")]
    if len(files) != 1:
        print("usage: install.sh --apply-changes FILE [--yes]", file=sys.stderr)
        return 2
    hc = _load()
    try:
        cs = json.load(open(files[0], encoding="utf-8"))
        workdir = os.getcwd()
        nets = [n.strip() for n in os.environ.get("ERI_KNOWN_NETWORKS", "").split(",") if n.strip()]
        roots = [r for r in os.environ.get("ERI_DISCOVERY_ROOTS", "").split(os.pathsep) if r]
        if not nets or not roots:
            d = json.load(open(os.path.join(workdir, "eri-discovery.json"))) if os.path.exists(os.path.join(workdir, "eri-discovery.json")) else {}
            nets = nets or [n.get("name") for n in d.get("networks", []) if isinstance(n, dict)]
            roots = roots or ([d["root"]] if isinstance(d.get("root"), str) else [])
        dry = hc.apply_changeset(cs, workdir, nets, roots, dry=True)
    except hc.Refused as e:
        print(f"refused: {e.code}: {e}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(f"cannot read the change set: {type(e).__name__}", file=sys.stderr)
        return 1
    print("The setup chat proposed these changes (already approved by you in the chat):\n")
    for prop, rep in zip(cs["proposals"], dry):
        print(f"  {prop.get('kind')}: {rep['status']}" + (f" ({rep.get('reason')})" if rep.get("reason") else ""))
        try:
            pv = hc.make_proposal(prop["kind"], prop["params"], nets, roots,
                                  open(os.path.join(workdir, hc.OVERRIDE)).read() if os.path.exists(os.path.join(workdir, hc.OVERRIDE)) else None,
                                  open(os.path.join(workdir, ".env")).read() if os.path.exists(os.path.join(workdir, ".env")) else "")["preview"]
            for ln in pv["added"] + [f"$ {c}" for c in pv["commands"]]:
                print(f"      + {ln}")
            print(f"      file: {pv['file']}   risk: {pv['risk']}   rollback: {pv['rollback']}")
        except hc.Refused:
            pass
    todo = [r for r in dry if r["status"] == "applied"]
    if not todo:
        print("\nNothing to do.")
        return 0 if all(r["status"] != "refused" for r in dry) else 1
    if not yes:
        if not sys.stdin.isatty():
            print("\nNo terminal to ask on: run it yourself, or pass --yes.", file=sys.stderr)
            return 2
        if input("\nApply these changes now? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing was changed.")
            return 1
    rep = hc.apply_changeset(cs, workdir, nets, roots)
    for r in rep:
        print(f"  {r['kind']}: {r['status']}" + (f" ({r.get('reason')})" if r.get("reason") else ""))
    return 0 if all(r["status"] in ("applied", "already_applied") for r in rep) else 1


if __name__ == "__main__":
    raise SystemExit(main())
