#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""One platform's updater manifest for `tauri-plugin-updater` (SPEC §762).

    latest_json.py --version 0.3.0 --platform darwin-aarch64 --url <asset url> --sig-file <x.sig> --out latest-chat-darwin-aarch64.json

The updater reads `{version, notes, pub_date, platforms: {<target>-<arch>: {signature, url}}}`. The release workflow writes ONE file per
product and platform (`latest-<product>-<target>-<arch>.json`) so the two OS builds never edit the same file. Nothing here is secret: the
signature is the public minisign signature of the bundle. The URL must be an https GitHub release asset of this repository.
"""
import argparse
import datetime
import json
import re
import sys

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")
PLATFORM_RE = re.compile(r"^(darwin|windows|linux)-(aarch64|x86_64)$")
URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/download/[A-Za-z0-9_.-]+/[A-Za-z0-9_.%+-]+$")


def manifest(version, platform, url, signature, notes="", pub_date=None):
    if not VERSION_RE.match(version):
        raise ValueError(f"not a version: {version!r}")
    if not PLATFORM_RE.match(platform):
        raise ValueError(f"not a platform: {platform!r}")
    if not URL_RE.match(url):
        raise ValueError("the url must be a GitHub release asset")
    signature = signature.strip()
    if not signature:
        raise ValueError("empty signature")
    pub_date = pub_date or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"version": version, "notes": notes, "pub_date": pub_date,
            "platforms": {platform: {"signature": signature, "url": url}}}


def _key(v):
    core, _, pre = v.partition("-")
    nums = tuple(int(x) for x in core.split("."))
    # a pre-release is older than its release; between pre-releases the identifiers compare like semver (numbers as numbers)
    ids = tuple((0, int(i), "") if i.isdigit() else (1, 0, i) for i in pre.split(".")) if pre else ((2, 0, ""),)
    return nums, ids


def newer_than_feed(version, current_path):
    """True when the manifest at `current_path` (missing, unreadable or malformed = nothing published) is not newer than `version`.
    Rebuilding an OLD tag must not move the fixed `desktop-latest` feed back to it."""
    try:
        with open(current_path, encoding="utf-8") as f:
            cur = json.load(f)["version"]
        if not VERSION_RE.match(cur):
            return True
        return _key(version) >= _key(cur)
    except (OSError, ValueError, KeyError, TypeError):
        return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--platform", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--sig-file", required=True)
    ap.add_argument("--notes", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--current", help="the manifest now in the feed: when it is newer than --version nothing is written (exit 0)")
    a = ap.parse_args(argv)
    if a.current and not newer_than_feed(a.version, a.current):
        print(f"latest_json: the feed already has a newer version than {a.version}; not touched", file=sys.stderr)
        return 0
    with open(a.sig_file, encoding="utf-8") as f:
        sig = f.read()
    m = manifest(a.version, a.platform, a.url, sig, a.notes)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
        f.write("\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as e:
        print(f"latest_json: {e}", file=sys.stderr)
        sys.exit(2)
