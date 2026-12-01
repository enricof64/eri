#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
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


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--platform", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--sig-file", required=True)
    ap.add_argument("--notes", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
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
