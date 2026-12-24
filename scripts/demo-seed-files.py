#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""demo-seed-files: the invented household's documents and images, as a plain folder tree for ERI Files.

    python3 scripts/demo-seed-files.py OUTDIR [--anchor YYYY-MM-DD] [--with-reviewer]

ERI Files keeps plain files in plain folders, so the seed is a folder: `OUTDIR/<space>/<path>`. Put it under the spaces
of the demo volume and let the server index it:

    eri-files space-add --name demo-alice --kind personal --scope demo-alice      # once per space (demo-alice, demo-bob, demo-family, demo-reviewer)
    cp -a OUTDIR/demo-alice/. <volume>/spaces/demo-alice/
    eri-files scan --space demo-alice

The overlay's one-shot service `demo-files-seed` does exactly this (docs/operate/demo-server.md). The shared folder and the
public link of the world (`files.shares`, `files.public_links`) are made by the review-account script through the Files
routes, because they need the people's accounts to exist: they are listed in the file `OUTDIR/shares.json`.
Standard library only. Writes nothing outside OUTDIR; idempotent (a file is rewritten only when its bytes change).
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from demo_world import build_world  # noqa: E402


def write_tree(out, anchor, reviewer=False):
    base = os.path.abspath(out)
    world = build_world(anchor, with_reviewer=reviewer)["files"]
    n = changed = 0
    for space, files in world["spaces"].items():
        for rel, data in files.items():
            dest = os.path.abspath(os.path.join(base, space, rel))
            if not dest.startswith(os.path.join(base, space) + os.sep):
                raise SystemExit("refusing a path outside the space folder")
            n += 1
            try:
                if open(dest, "rb").read() == data:
                    continue
            except OSError:
                pass
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            changed += 1
    with open(os.path.join(base, "shares.json"), "w", encoding="utf-8") as f:
        json.dump({"shares": world["shares"], "public_links": world["public_links"]}, f, indent=2)
    return n, changed


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 2
    anchor = datetime.date.fromisoformat(argv[argv.index("--anchor") + 1]) if "--anchor" in argv else datetime.date.today()
    n, changed = write_tree(argv[0], anchor, "--with-reviewer" in argv)
    print(f"files: {n} files in {argv[0]} ({changed} written)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
