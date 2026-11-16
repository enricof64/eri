#!/usr/bin/env python3
"""Create the next SPEC section: docs/brain-assist/spec/NNNN-slug.md.

    python3 scripts/spec-new.py "lazy-loaded-tool-packs"
    python3 scripts/spec-new.py "lazy-loaded-tool-packs" --title "Lazy-loaded tool packs"

The number is max+1 over the folder AND `origin/main` (fetched when possible).
Two agents can still pick the same number at the same time: the files have
different names, so git does not conflict, and CI reports a DUPLICATE NUMBER;
the later one runs scripts/spec-renumber.py. Nothing else is edited.
"""
import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _spec as S  # noqa: E402

TEMPLATE = """\
## {num}. {title} ({date}, branch `{branch}`)

What this section decides or specifies, in a few lines: who calls what, what
the server answers, what the apps must do. Say what is NOT done, on purpose.

### {num}.1 Contract

### {num}.2 Tests and what is verified

"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("slug", help="short slug or title of the section")
    ap.add_argument("--title", help="heading title (default: the slug, spaced and capitalised)")
    ap.add_argument("--root", default=str(S.ROOT))
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--no-fetch", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root)

    if not args.no_fetch:
        remote, _, br = args.base.partition("/")
        try:
            subprocess.run(["git", "-C", str(root), "fetch", "-q", remote, br or "main"],
                           capture_output=True, timeout=30)
        except (subprocess.TimeoutExpired, OSError):
            pass
    num = str(S.next_free(root, args.base))
    slug = S.slugify(args.slug)
    title = args.title or re.sub(r"[-_]+", " ", args.slug.strip()).strip().capitalize()
    r = S.git(root, "rev-parse", "--abbrev-ref", "HEAD")
    branch = r.stdout.strip() or "feat/..."
    path = S.spec_dir(root) / f"{S.num_token(num)}-{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        sys.exit(f"{path} already exists")
    path.write_text(TEMPLATE.format(num=num, title=title, branch=branch,
                                    date=datetime.date.today().isoformat()), encoding="utf-8")
    print(f"§{num}: {path.relative_to(root)}")
    print(f"cite it as «SPEC §{num}»; check with: python3 scripts/spec-sections.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
