#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Build the personal blocklist of privacy-guard (docs/dev/privacy-guard.md).

Reads personal values from local sources and writes ONLY their salted
fingerprints. It never prints a value: the summary counts entries per source
and category. The output, the salt and the per-source parts are created with
mode 600 and must stay on the owner's machine, outside every repository and
out of CI (with the salt, short values such as phone numbers can be recovered
by brute force).

Sources (all optional, combine freely):
  --sources-dir DIR    one executable per source (a plugin). Each prints
                       `category<TAB>value` lines on STDOUT — never to a file —
                       and exits 0; exit 3 = "not available now" (its previous
                       part is kept). Stderr lines starting with `pg:` are shown
                       (the plugin promises they hold no value); anything else
                       on stderr is counted, not shown. A file that is not
                       executable, or ends in `.disabled`, is a disabled source:
                       its part is removed. Needs --parts-dir.
  --parts-dir DIR      where each plugin's fingerprints are kept between runs,
                       so a source that fails tonight keeps yesterday's entries
  --manual FILE        one value per line, `category: value` or just `value`
                       (category "manual"); `#` starts a comment
  --tsv FILE|-         `category<TAB>value` lines
  --include FILE       fingerprint lines from an earlier run (same salt)
  --ignore FILE        values to leave OUT of the blocklist, same format as
                       --manual: false positives found by hand (a shop chain, a
                       holiday). Applied to every source and to kept parts.
  --stopwords FILE     function words (it/en/fr...), one per line
  --common-words FILE  frequent words of public texts, one per line (see
                       common_words.py); both drive the noise filter below

    build_fingerprints.py --salt-file ~/.config/privacy-guard/salt --new-salt \\
        --manual ~/.config/privacy-guard/manual.txt \\
        --out ~/.config/privacy-guard/fingerprints.txt

Values of the categories in MULTIWORD_CATEGORIES (names, addresses, companies,
calendar titles…) are stored only when they have at least two words: one word
alone ("Luca", a pet's name) would block every unrelated use of it.

Noise filter, for the values of the source plugins (direct --manual/--tsv
values and a plugin whose name ends in `manual` are the owner's own list:
only the ignore list applies to them):
  short   fewer than 3 letters/digits in all ("AB"); in MULTIWORD_CATEGORIES
          except address, fewer than two words of 2+ characters ("E F",
          "Marco R"): an initial is not a name.
  common  company, calendar and customer values made only of common words
          (stopwords + common words) and numbers ("Apple Inc", "Easter
          Monday 2026"); contact and nickname values made only of stopwords.
          Never applied to an address, an e-mail (`@`) or a value with a
          5+ digit run. A word that is a one-word manual value is never
          common (a rare surname listed by hand stays protected).
Dropped values are counted per reason in the summary and in status.json.

Standard library only. Exit 0 on success, 1 when a source failed (the blocklist
is still written, with that source's previous part), 2 on error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import privacy_guard as pg  # noqa: E402

Pair = Tuple[str, str]   # (category, value)
SOURCE_TIMEOUT = 900
EXIT_UNAVAILABLE = 3


def read_salt(path: str, create: bool) -> bytes:
    if not os.path.exists(path):
        if not create:
            raise SystemExit(f"salt file missing (pass --new-salt to create it): {path}")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32) + "\n")
    with open(path, encoding="utf-8") as f:
        salt = f.read().strip().encode()
    if len(salt) < 16:
        raise SystemExit("salt too short")
    return salt


def from_manual(lines: Iterable[str]) -> Iterator[Pair]:
    for raw in lines:
        line = raw.split("#", 1)[0].strip() if not raw.lstrip().startswith("#") else ""
        if not line:
            continue
        m = re.match(r"^([a-z_-]{2,20}):\s*(.+)$", line)
        if m and m.group(1) in pg.CATEGORIES:
            yield m.group(1), m.group(2)
        else:
            yield "manual", line


def from_tsv(lines: Iterable[str]) -> Iterator[Pair]:
    for raw in lines:
        cat, sep, value = raw.rstrip("\n").partition("\t")
        cat = cat.strip()
        if sep and value.strip():
            yield (cat if re.fullmatch(r"[a-z][a-z_-]{1,19}", cat) else "other"), value


def _name(*parts: Optional[str]) -> Iterator[str]:
    """A person's name as it may be written: "first last", "last first"
    (single-word names are skipped: "Luca" alone would block every Luca).
    Kept here for plugins that import this module."""
    w = [p.strip() for p in parts if p and p.strip()]
    tokens = pg.words(" ".join(w))
    if len(tokens) < 2 or all(len(t) <= 2 for t in tokens):
        return
    yield " ".join(w)
    if len(w) >= 2:
        yield " ".join([w[-1]] + w[:-1])


DICT_CATEGORIES = ("company", "calendar", "customer")
STOPWORD_CATEGORIES = ("contact", "nickname")


class Noise:
    """The noise filter's vocabularies (normalised words) and the ignore list
    (digests of the keys of the --ignore values). `length=False`: the ignore
    list only. (A plain class: this file is also loaded without a module
    entry, where dataclasses cannot resolve annotations.)"""

    def __init__(self, stopwords: Optional[Set[str]] = None, common: Optional[Set[str]] = None,
                 ignored: Optional[Set[bytes]] = None, protected: Optional[Set[str]] = None,
                 length: bool = True):
        self.stopwords = set(stopwords or ())
        self.common = set(common or ())
        self.ignored = set(ignored or ())
        self.protected = set(protected or ())
        self.length = length

    def reason(self, cat: str, value: str, keys: List[Tuple[str, str]]) -> str:
        """"" = keep, else why the value is dropped ("short", "common")."""
        if not self.length or not keys or keys[0][0] != "w":
            return ""                                # a phone, a WhatsApp number
        ws = keys[0][1].split()
        if len("".join(ws)) < 3:
            return "short"
        if cat in pg.MULTIWORD_CATEGORIES and cat != "address" and sum(len(w) >= 2 for w in ws) < 2:
            return "short"
        if cat in DICT_CATEGORIES or cat in STOPWORD_CATEGORIES:
            if "@" in value or re.search(r"\d{5,}", value):
                return ""
            voc = self.stopwords | self.common if cat in DICT_CATEGORIES else self.stopwords
            if voc and all(w.isdigit() or (w in voc and w not in self.protected) for w in ws):
                return "common"
        return ""


def read_words(path: Optional[str]) -> Set[str]:
    """A word list (one per line, `#` comments), normalised like the engine."""
    if not path:
        return set()
    out: Set[str] = set()
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.split("#", 1)[0].strip()
            if ln:
                out.update(pg.words(ln))
    return out


def ignore_digests(salt: bytes, paths: Iterable[str]) -> Set[bytes]:
    """The digests of every key of the values in the ignore files."""
    out: Set[bytes] = set()
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for cat, value in from_manual(f):
                for kind, v in keys_for(cat, value) or pg.entry_keys(value):
                    out.add(pg.digest(salt, kind, v))
    return out


def keys_for(cat: str, value: str) -> List[Tuple[str, str]]:
    """The (kind, value) keys one source value is stored under ([] = skipped)."""
    v = value.strip()
    if cat == "whatsapp" and re.fullmatch(r"\d+", v):
        # a JID's number: matched as a word (inside the JID), a phone tail and a whole number
        return [("w", v), ("t", v[-pg.PHONE_TAIL:])] + ([("p", v)] if len(v) > pg.PHONE_TAIL else [])
    keys = pg.entry_keys(v)
    if cat in pg.MULTIWORD_CATEGORIES and keys and keys[0][0] == "w" and len(keys[0][1].split()) < 2:
        return []
    return keys


def fingerprint(salt: bytes, pairs: Iterable[Pair], noise: Optional[Noise] = None,
                dropped: Optional[Dict[str, int]] = None) -> Tuple[Dict[bytes, str], Dict[str, int], int]:
    """(entries, per category, skipped). With `noise`, the values the filter
    rejects and the keys on the ignore list are left out, counted in
    `dropped` by reason."""
    out: Dict[bytes, str] = {}
    skipped = 0
    per_cat: Dict[str, int] = {}
    dropped = {} if dropped is None else dropped
    for cat, value in pairs:
        keys = keys_for(cat, value)
        if not keys:
            skipped += 1
            continue
        why = noise.reason(cat, value, keys) if noise else ""
        if why:
            dropped[why] = dropped.get(why, 0) + 1
            continue
        for kind, v in keys:
            h = pg.digest(salt, kind, v)
            if noise and h in noise.ignored:
                dropped["ignored"] = dropped.get("ignored", 0) + 1
                continue
            if h not in out:
                out[h] = cat
                per_cat[cat] = per_cat.get(cat, 0) + 1
    return out, per_cat, skipped


def write_out(path: str, entries: Dict[bytes, str], check: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"# privacy-guard fingerprints v{pg.VERSION} — salted, never the values. "
                "Keep on this machine (mode 600), never in a repository or CI.\n")
        f.write(f"# salt-check: {check}\n")
        for h, c in sorted(entries.items(), key=lambda kv: (kv[1], kv[0])):
            f.write(f"{h.hex()} {c}\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_part(path: str, check: str) -> Dict[bytes, str]:
    with open(path, encoding="utf-8") as f:
        got, ichk = pg.parse_fingerprints(f.read())
    if ichk and ichk != check:
        raise SystemExit(f"{os.path.basename(path)}: made with another salt")
    return got


# ── plugins ─────────────────────────────────────────────────────────────────

def source_name(fname: str) -> str:
    return re.sub(r"\.(disabled|off)$", "", fname)


def list_sources(sources_dir: str) -> List[Tuple[str, str, bool]]:
    """(name, path, enabled) of every file in sources_dir, sorted."""
    out = []
    for fname in sorted(os.listdir(sources_dir)):
        path = os.path.join(sources_dir, fname)
        if fname.startswith((".", "_")) or not os.path.isfile(path) or fname.endswith(("~", ".md", ".txt")):
            continue
        enabled = os.access(path, os.X_OK) and not fname.endswith((".disabled", ".off"))
        out.append((source_name(fname), path, enabled))
    return out


def run_source(path: str, env: Dict[str, str]) -> Tuple[int, List[Pair], List[str], int]:
    """(exit code, pairs, shown stderr lines, hidden stderr line count).
    The plugin's stdout is read from a pipe, in memory: no value touches disk."""
    try:
        r = subprocess.run([path], capture_output=True, text=True, errors="replace",
                           env=env, timeout=SOURCE_TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, [], ["pg: timeout"], 0
    except OSError as e:
        return 126, [], [f"pg: cannot run ({type(e).__name__})"], 0
    shown, hidden = [], 0
    for ln in r.stderr.splitlines():
        if ln.startswith("pg:"):
            shown.append(ln[:200])
        elif ln.strip():
            hidden += 1
    pairs = list(from_tsv(r.stdout.splitlines())) if r.returncode == 0 else []
    return r.returncode, pairs, shown, hidden


def build_from_sources(salt: bytes, check: str, sources_dir: str, parts_dir: str,
                       only: Optional[List[str]] = None, log=None,
                       noise: Optional[Noise] = None) -> Tuple[Dict[bytes, str], Dict[str, dict]]:
    log = log or (lambda m: print(m, file=sys.stderr))
    os.makedirs(parts_dir, mode=0o700, exist_ok=True)
    env = dict(os.environ)
    entries: Dict[bytes, str] = {}
    status: Dict[str, dict] = {}
    # run every selected source first (the values stay in memory), so that a
    # one-word manual value protects its word from the filter of every source
    ran: Dict[str, tuple] = {}
    for name, path, enabled in list_sources(sources_dir):
        if enabled and not (only and name not in only):
            t0 = time.time()
            ran[name] = (*run_source(path, env), round(time.time() - t0, 1))
    if noise is not None:
        noise.protected |= {ws[0] for res in ran.values() for cat, v in res[1]
                            if cat in ("manual", "other") for ws in [pg.words(v)] if len(ws) == 1}
    for name, path, enabled in list_sources(sources_dir):
        part = os.path.join(parts_dir, name + ".fp")
        st: dict = {"enabled": enabled}
        if not enabled:
            if os.path.exists(part):
                os.unlink(part)                      # disabled = its fingerprints go away
            st["state"] = "disabled"
            status[name] = st
            log(f"  {name:<22} disabled")
            continue
        if name not in ran:
            st["state"] = "kept (not selected)"
        else:
            rc, pairs, shown, hidden, st["seconds"] = ran[name]
            for ln in shown:
                log(f"  {name:<22} {ln}")
            if hidden:
                log(f"  {name:<22} ({hidden} stderr line(s) not shown: they may hold data)")
            if rc == 0:
                dropped: Dict[str, int] = {}
                own = noise and name.endswith("manual")   # the owner's hand-made list: ignore list only
                got, per_cat, skipped = fingerprint(
                    salt, pairs, Noise(ignored=noise.ignored, length=False) if own else noise, dropped)
                write_out(part, got, check)
                st.update(state="ok", values=len(pairs), skipped=skipped, dropped=dropped,
                          fingerprints=len(got), per_category=per_cat, at=int(time.time()))
                log(f"  {name:<22} ok: {len(pairs)} values -> {len(got)} fingerprints"
                    f" ({skipped} skipped: one word, empty or too long"
                    + "".join(f"; {n} {why}" for why, n in sorted(dropped.items())) + ")")
            else:
                st["state"] = "unavailable" if rc == EXIT_UNAVAILABLE else f"error (exit {rc})"
                log(f"  {name:<22} {st['state']}: "
                    + ("previous fingerprints kept" if os.path.exists(part) else "no previous fingerprints"))
        if os.path.exists(part):
            got = read_part(part, check)
            if noise and noise.ignored:              # also a part kept from an earlier run
                got = {h: c for h, c in got.items() if h not in noise.ignored}
            st["in_blocklist"] = len(got)
            for h, c in got.items():
                entries.setdefault(h, c)
        status[name] = st
    return entries, status


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build privacy-guard's salted personal blocklist.")
    ap.add_argument("--salt-file", required=True)
    ap.add_argument("--new-salt", action="store_true", help="create the salt file if it does not exist")
    ap.add_argument("--out", required=True)
    ap.add_argument("--manual", action="append", default=[])
    ap.add_argument("--tsv", action="append", default=[])
    ap.add_argument("--include", action="append", default=[])
    ap.add_argument("--ignore", action="append", default=[], help="values to leave out (manual format)")
    ap.add_argument("--stopwords", help="function words, one per line (noise filter)")
    ap.add_argument("--common-words", help="frequent public words, one per line (noise filter)")
    ap.add_argument("--sources-dir")
    ap.add_argument("--parts-dir")
    ap.add_argument("--only", action="append", default=[], help="run only this source (others: kept)")
    ap.add_argument("--status-file", help="write per-source counts here (JSON, mode 600, no values)")
    a = ap.parse_args(argv)
    try:
        salt = read_salt(a.salt_file, a.new_salt)
        check = pg.salt_check(salt)
        pairs: List[Pair] = []
        for m in a.manual:
            with open(m, encoding="utf-8") as f:
                pairs += list(from_manual(f))
        for t in a.tsv:
            if t == "-":
                pairs += list(from_tsv(sys.stdin))
            else:
                with open(t, encoding="utf-8") as f:
                    pairs += list(from_tsv(f))
        noise = Noise(read_words(a.stopwords), read_words(a.common_words), ignore_digests(salt, a.ignore))
        noise.protected |= {ws[0] for _c, v in pairs for ws in [pg.words(v)] if len(ws) == 1}
        # direct values (--manual/--tsv) are the owner's own: only the ignore list applies
        entries, per_cat, skipped = fingerprint(salt, pairs, Noise(ignored=noise.ignored, length=False))
        status: Dict[str, dict] = {}
        if a.sources_dir:
            if not a.parts_dir:
                raise SystemExit("--sources-dir needs --parts-dir")
            got, status = build_from_sources(salt, check, a.sources_dir, a.parts_dir, a.only or None,
                                             noise=noise)
            for h, c in got.items():
                entries.setdefault(h, c)
        for inc in a.include:
            for h, c in read_part(inc, check).items():
                if h not in noise.ignored:
                    entries.setdefault(h, c)
        if not entries:
            raise SystemExit("no fingerprints at all: nothing written (check the sources)")
        write_out(a.out, entries, check)
        totals: Dict[str, int] = {}
        for c in entries.values():
            totals[c] = totals.get(c, 0) + 1
        if a.status_file:
            fd = os.open(a.status_file + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"at": int(time.time()), "total": len(entries), "per_category": totals,
                           "filter": {"stopwords": len(noise.stopwords), "common_words": len(noise.common),
                                      "ignore_keys": len(noise.ignored)},
                           "sources": status}, f, indent=1, sort_keys=True)
            os.replace(a.status_file + ".tmp", a.status_file)
        summary = ", ".join(f"{c}={n}" for c, n in sorted(totals.items()))
        print(f"privacy-guard: {len(entries)} fingerprints written ({summary})"
              + (f"; {skipped} direct values skipped" if skipped else "") + ".", file=sys.stderr)
        failed = sorted(n for n, st in status.items() if str(st.get("state", "")).startswith("error"))
        if failed:
            print(f"privacy-guard: source(s) in error, their previous fingerprints kept: {', '.join(failed)}",
                  file=sys.stderr)
            return 1
        return 0
    except SystemExit as e:
        print(f"build_fingerprints: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 - never echo a value
        print(f"build_fingerprints: {type(e).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
