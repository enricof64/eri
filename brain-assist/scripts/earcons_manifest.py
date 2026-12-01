#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Write `earcons.json` for an earcon pack directory (SPEC §41).

Files are mapped to events by their name prefix:

    greet_*  -> greet      ack_*  -> ack      done_*  -> done
    err_* / error_*  -> error

When the same cue exists in several formats (`ok.mp3` and `ok.wav`), only the
preferred one is listed (`--prefer`, default mp3: smaller on the phone).

Time-of-day tags (`{"file": ..., "when": [...]}`, SPEC §41.1) are written by
hand in the manifest; rewriting it keeps them for the files still there (by
stem, so a cue that changes format keeps its tag). The same goes for what a
cue says (`"text"`, SPEC §41.3), which can also be read from a TSV with a
header naming the `file` and `text` columns (`--texts`, e.g. the sheet the
pack was recorded from).

    python3 earcons_manifest.py /path/to/pack --name "My cues"         # write
    python3 earcons_manifest.py /path/to/pack --texts cues.tsv         # with texts
    python3 earcons_manifest.py /path/to/pack --dry-run                # print only

Standard library only; it never reads the audio, it only lists names.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

PREFIXES = (("greet_", "greet"), ("ack_", "ack"), ("done_", "done"),
            ("error_", "error"), ("err_", "error"))
AUDIO = (".mp3", ".ogg", ".opus", ".m4a", ".aac", ".wav")
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
MAX_BYTES = 2 * 1024 * 1024


def build(directory: str, prefer: str = ".mp3") -> Dict[str, List[str]]:
    order = (prefer,) + tuple(e for e in AUDIO if e != prefer)
    stems: Dict[str, Dict[str, str]] = {}
    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name)
        stem, ext = os.path.splitext(name)
        ext = ext.lower()
        if ext not in AUDIO or not os.path.isfile(path):
            continue
        if not SAFE.match(name) or ".." in name:
            print(f"skip {name!r}: not a plain file name", file=sys.stderr)
            continue
        if os.path.getsize(path) > MAX_BYTES:
            print(f"skip {name!r}: larger than {MAX_BYTES} bytes", file=sys.stderr)
            continue
        stems.setdefault(stem, {})[ext] = name
    events: Dict[str, List[str]] = {}
    for stem, by_ext in sorted(stems.items()):
        event = next((ev for pre, ev in PREFIXES if stem.lower().startswith(pre)), None)
        if event is None:
            continue
        name = next(by_ext[e] for e in order if e in by_ext)
        events.setdefault(event, []).append(name)
    return events


def read_texts(path: str) -> Dict[str, str]:
    """{stem: text} from a TSV whose header names a `file` and a `text` column."""
    with open(path, encoding="utf-8") as f:
        rows = [line.rstrip("\n").split("\t") for line in f if line.strip()]
    if not rows or "file" not in rows[0] or "text" not in rows[0]:
        raise ValueError(f"{path}: the header must name a 'file' and a 'text' column")
    fi, ti = rows[0].index("file"), rows[0].index("text")
    out: Dict[str, str] = {}
    for r in rows[1:]:
        if len(r) > max(fi, ti) and r[fi].strip() and r[ti].strip():
            out[os.path.splitext(os.path.basename(r[fi].strip()))[0]] = r[ti].strip()
    return out


def keep_when(events: Dict[str, List[str]], old: Any,
              texts: Optional[Dict[str, str]] = None) -> Dict[str, List[Any]]:
    """Carries the `when` tags and `text`s of an existing manifest over to
    [events]; [texts] ({stem: text}) adds or replaces texts."""
    extra: Dict[str, Dict[str, Any]] = {}
    old_events = old.get("events") if isinstance(old, dict) else None
    for entries in (old_events.values() if isinstance(old_events, dict) else []):
        for e in entries if isinstance(entries, list) else []:
            if isinstance(e, dict) and isinstance(e.get("file"), str):
                keep = {k: e[k] for k in ("when", "text") if e.get(k)}
                if keep:
                    extra[os.path.splitext(e["file"])[0]] = keep
    for stem, text in (texts or {}).items():
        extra.setdefault(stem, {})["text"] = text
    out: Dict[str, List[Any]] = {}
    for ev, names in events.items():
        out[ev] = [{"file": n, **extra[os.path.splitext(n)[0]]} if os.path.splitext(n)[0] in extra else n
                   for n in names]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("directory")
    ap.add_argument("--name", default="", help="name shown in the app's settings")
    ap.add_argument("--prefer", default="mp3", help="format to list when a cue has several (default mp3)")
    ap.add_argument("--texts", help="TSV with 'file' and 'text' columns: what each cue says")
    ap.add_argument("--dry-run", action="store_true", help="print the manifest, do not write it")
    a = ap.parse_args()
    prefer = "." + a.prefer.lstrip(".").lower()
    if prefer not in AUDIO:
        ap.error(f"--prefer must be one of {', '.join(e[1:] for e in AUDIO)}")
    events = build(a.directory, prefer)
    if not events:
        print("no greet_/ack_/done_/err_ audio files found", file=sys.stderr)
        return 1
    out = os.path.join(a.directory, "earcons.json")
    try:
        with open(out, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = None
    manifest = {"name": a.name or (old.get("name", "") if isinstance(old, dict) else ""),
                "events": keep_when(events, old, read_texts(a.texts) if a.texts else None)}
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    if a.dry_run:
        sys.stdout.write(text)
        return 0
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, out)
    print(f"wrote {out}: " + ", ".join(f"{k}={len(v)}" for k, v in events.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
