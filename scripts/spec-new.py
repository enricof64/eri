#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Create the next SPEC section: docs/brain-assist/spec/NNNN-slug.md.

    python3 scripts/spec-new.py "lazy-loaded-tool-packs"
    python3 scripts/spec-new.py "lazy-loaded-tool-packs" --title "Lazy-loaded tool packs"

The number is max+1 over the folder, `origin/main` AND the numbers already
RESERVED on the remote, then it is RESERVED: the script pushes a ref
`refs/spec-numbers/NNNN` (pointing at origin/main) and git refuses to create a
ref that exists, so two agents asking at the same moment can never get the same
number (the loser silently takes the next one). That ref is the whole "number
server": nothing to host, it lives in the repository. Offline or without push
rights the script says so and falls back to max+1 (CI still reports a
DUPLICATE NUMBER if two collide; the later one runs scripts/spec-renumber.py).
Use `--no-reserve` to skip the reservation. Nothing else is edited.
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


REF_PREFIX = "refs/spec-numbers/"


def _reserved_max(root: Path, remote: str) -> int:
    r = S.git(root, "ls-remote", remote, REF_PREFIX + "*")
    top = 0
    for line in r.stdout.splitlines():
        m = re.search(r"refs/spec-numbers/(\d+)$", line.strip())
        if m:
            top = max(top, int(m.group(1)))
    return top


def reserve(root: Path, base: str, start: int) -> int:
    """Reserve the first free number >= start on the remote (atomic: git refuses
    to create an existing ref). Falls back to `start` when the remote is not
    reachable or not writable."""
    remote = base.partition("/")[0] or "origin"
    sha = S.git(root, "rev-parse", base).stdout.strip()
    if not sha:
        print("spec-new: cannot resolve the base, number NOT reserved", file=sys.stderr)
        return start
    n = max(start, _reserved_max(root, remote) + 1)
    for _ in range(50):
        r = S.git(root, "push", "-q", remote, f"{sha}:{REF_PREFIX}{S.num_token(str(n))}")
        if r.returncode == 0:
            return n
        err = (r.stderr or "").lower()
        if "already exists" in err or "rejected" in err or "stale info" in err:
            n += 1                    # someone has it: take the next one
            continue
        print(f"spec-new: cannot reserve on {remote} ({err.strip()[:120]}), using §{n} unreserved",
              file=sys.stderr)
        return n
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("slug", help="short slug or title of the section")
    ap.add_argument("--title", help="heading title (default: the slug, spaced and capitalised)")
    ap.add_argument("--root", default=str(S.ROOT))
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--no-reserve", action="store_true", help="do not reserve the number on the remote")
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
    if not args.no_reserve:
        num = str(reserve(root, args.base, int(num)))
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
