#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""privacy-guard: keep real personal data out of commits (docs/dev/privacy-guard.md).

One engine, reused by the git hooks, the coding-agent hooks (Claude Code,
Codex, Pi), the ERI Code runner (before every push) and CI. Standard library
only, one file: the runner image copies it as `code_runner/privacy_guard.py`.

Three layers, run on the ADDED lines of a diff (plus file names and commit
messages), never on the whole history:

a) gitleaks, when the binary is available (`--require-gitleaks` makes it
   mandatory: CI). Secrets, not personal data, but one gate is simpler.
b) generic public rules: private/CGNAT IPv4 used as data, real-looking e-mail
   addresses, phone numbers, WhatsApp JIDs, precise coordinates, host paths
   outside the generic Unraid profile, birth dates next to a name.
c) a PERSONAL BLOCKLIST made of salted fingerprints. The file and its salt
   live on the owner's machine only, outside every repository, and never go
   to CI: with both, short values (a 9-digit phone number) can be recovered by
   brute force. This module tokenises each added line, hashes its word n-grams
   and phone numbers with the same salt and looks them up. A finding names
   only file, line and category — never the matched text.

Exit codes of the CLI: 0 clean, 1 findings (blocked), 2 usage or internal error.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

VERSION = 1
MAX_NGRAM = 6            # longest blocklist entry, in words
DIGEST_BYTES = 8         # 64-bit truncated digests: ~0 collisions at this scale
PHONE_TAIL = 9           # phones are compared on their last 9 digits
ALLOW_MARK = "privacy-guard: allow"
CONFIG_NAME = ".privacy-guard.json"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
NULL_SHA = "0" * 40

ENV_HOME = "PRIVACY_GUARD_HOME"                  # folder of fingerprints.txt + salt
ENV_FINGERPRINTS = "PRIVACY_GUARD_FINGERPRINTS"  # path of the fingerprint file
ENV_SALT_FILE = "PRIVACY_GUARD_SALT_FILE"        # path of the salt file
ENV_GITLEAKS = "PRIVACY_GUARD_GITLEAKS"          # path of the gitleaks binary
DEFAULT_HOME = "~/.config/privacy-guard"

# categories of the blocklist (a label shown in findings; `category: value`
# lines of a manual source are recognised with these names)
CATEGORIES = ("manual", "contact", "phone", "email", "whatsapp", "infra", "address", "nickname",
              "company", "calendar", "customer", "other")
# categories where one word alone is never stored: a first name, a pet's name
# or a one-word company would block every unrelated use of that word
MULTIWORD_CATEGORIES = ("contact", "address", "nickname", "company", "calendar", "customer")
CONFIG_KEYS = ("_comment", "allow", "skip_paths")
ALL_CATEGORIES = "*"

ADVICE = ("Use invented data instead: Alice/Bob, Acme Care, example.com, +1 555 0100, "
          "+33 6 39 98 xx xx, 192.0.2.x. Real data lives on the server, never in the repo or in tests.")


# ── findings ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Finding:
    path: str
    line: int          # 0 = the file name or the commit message
    rule: str          # generic rule id, "fingerprint:<category>" or "gitleaks:<rule>"
    where: str = ""    # commit (short sha) when scanning a range

    def render(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line else self.path
        return f"  {loc:<60} {self.rule}{('  (commit ' + self.where + ')') if self.where else ''}"


# ── normalisation and hashing (shared with build_fingerprints.py) ───────────

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_DIGITS_SPAN = re.compile(r"\+?\d[\d \t().\-/]{5,}\d")


def normalise(text: str) -> str:
    """Accents stripped, case folded: "Élodie" and "elodie" are the same word."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.casefold()


def words(text: str) -> List[str]:
    return _WORD.findall(normalise(text))


def phone_key(text: str) -> Optional[str]:
    """The comparable tail of a phone number (or of any long digit run)."""
    d = re.sub(r"\D", "", text)
    return d[-PHONE_TAIL:] if len(d) >= PHONE_TAIL else None


def phone_full(text: str) -> Optional[str]:
    """The whole number, digits only, without a leading international `00`:
    "+39 347 …" and "0039347…" are the same key."""
    d = re.sub(r"\D", "", text)
    if d.startswith("00"):
        d = d[2:]
    return d if len(d) >= PHONE_TAIL else None


def digest(salt: bytes, kind: str, value: str) -> bytes:
    return hashlib.sha256(salt + b"\x1f" + kind.encode() + b":" + value.encode("utf-8")).digest()[:DIGEST_BYTES]


def salt_check(salt: bytes) -> str:
    """Published in the fingerprint file so a wrong salt is reported, not silent."""
    return hashlib.sha256(b"privacy-guard salt check\x1f" + salt).hexdigest()[:8]


def entry_keys(value: str) -> List[Tuple[str, str]]:
    """The (kind, value) pairs a blocklist entry is stored under.
    A phone-looking entry is stored as a phone; anything else as its word
    sequence (an e-mail, a domain or an IP become words too: "a.b@c.io" is
    the 4-gram "a b c io")."""
    v = value.strip()
    if not v:
        return []
    if re.fullmatch(r"\+?[\d \t().\-/]{9,}", v):
        k, full = phone_key(v), phone_full(v)
        return ([("t", k)] if k else []) + ([("p", full)] if full and full != k else [])
    w = words(v)
    if not w or len(w) > MAX_NGRAM:
        return []
    return [("w", " ".join(w))]


def line_keys(text: str) -> Iterator[Tuple[str, str]]:
    """Every (kind, value) of a line that could match a blocklist entry."""
    w = words(text)
    for n in range(1, MAX_NGRAM + 1):
        for i in range(0, len(w) - n + 1):
            yield "w", " ".join(w[i:i + n])
    for m in _DIGITS_SPAN.finditer(text):
        k = phone_key(m.group(0))
        if k:
            yield "t", k
            full = phone_full(m.group(0))
            if full and full != k:
                yield "p", full
    for m in re.finditer(r"\d{9,}", text):     # digits glued to letters (JIDs, ids)
        yield "t", m.group(0)[-PHONE_TAIL:]


# ── the blocklist ───────────────────────────────────────────────────────────

class Blocklist:
    def __init__(self, salt: bytes, entries: Dict[bytes, str], check: str = ""):
        self.salt = salt
        self.entries = entries
        self.check = check

    def __len__(self) -> int:
        return len(self.entries)

    def match(self, text: str, skip: Iterable[str] = ()) -> Optional[str]:
        """The category of the first blocklisted key in `text` whose category is
        not in `skip`, else None."""
        if not self.entries or not text.strip():
            return None
        for kind, value in line_keys(text):
            cat = self.entries.get(digest(self.salt, kind, value))
            if cat and cat not in skip:
                return cat
        return None


def parse_fingerprints(data: str) -> Tuple[Dict[bytes, str], str]:
    """`<16 hex> <category>` per line, with a `# salt-check: x` header."""
    entries: Dict[bytes, str] = {}
    check = ""
    for line in data.splitlines():
        line = line.strip()
        if line.startswith("#"):
            m = re.match(r"#\s*salt-check:\s*([0-9a-f]{8})", line)
            if m:
                check = m.group(1)
            continue
        if not line:
            continue
        parts = line.split()
        h = bytes.fromhex(parts[0])
        if len(h) != DIGEST_BYTES:
            raise ValueError("bad fingerprint line")
        entries[h] = parts[1] if len(parts) > 1 else "other"
    return entries, check


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_blocklist(fingerprints: Optional[str] = None, salt_file: Optional[str] = None,
                   env: Optional[Dict[str, str]] = None) -> Tuple[Optional[Blocklist], str]:
    """(blocklist or None, a warning to print). Missing data is a warning, not
    an error: the generic rules still run (`--require-fingerprints` makes it
    an error). Both come from FILES only — never from environment values or
    CI secrets: the fingerprints and the salt stay on the owner's machine."""
    env = os.environ if env is None else env
    home = os.path.expanduser(env.get(ENV_HOME) or DEFAULT_HOME)
    path = fingerprints or env.get(ENV_FINGERPRINTS) or os.path.join(home, "fingerprints.txt")
    if not os.path.isfile(path):
        return None, ("WARNING: personal blocklist not found: only the generic rules ran. "
                      "Names, phones and other personal values are NOT checked.")
    sp = salt_file or env.get(ENV_SALT_FILE) or os.path.join(os.path.dirname(path) or home, "salt")
    if not os.path.isfile(sp):
        return None, "WARNING: blocklist present but its salt is missing: only the generic rules ran."
    salt = _read(sp).strip().encode()
    entries, check = parse_fingerprints(_read(path))
    if check and check != salt_check(salt):
        return None, ("WARNING: the salt does not match the blocklist (salt-check differs): "
                      "only the generic rules ran. Regenerate the blocklist.")
    if not entries:
        return None, "WARNING: the personal blocklist is empty: only the generic rules ran."
    return Blocklist(salt, entries, check), ""


# ── generic rules ───────────────────────────────────────────────────────────

_PRIVATE_NETS = [ipaddress.ip_network(n) for n in
                 ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]
_IPV4 = re.compile(r"(?<![\w.])((?:\d{1,3}\.){3}\d{1,3})(/\d{1,2})?(?!\d|\.\d)")
_EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9][A-Za-z0-9._%+-]*)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
_FAKE_MAIL_DOMAINS = re.compile(
    r"(^|\.)(example\.(com|org|net|it|fr)|example|test|invalid|localhost|local|lan|internal|"
    r"users\.noreply\.github\.com|s\.whatsapp\.net|g\.us|c\.us|lid)$", re.I)
_FAKE_MAIL_LOCAL = re.compile(r"^(no-?reply|do-?not-?reply|git|\w{1,2}|alice|bob|carol|charlie|dave|eve|"
                              r"mallory|user|someone|test|demo|admin|owner)$", re.I)
_PHONE = re.compile(
    r"(?<![\w+./-])("
    r"(?:\+|00(?=[1-9]))\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){2,6}"  # international
    r"|0[1-9](?:[ .]\d{2}){4}"                         # FR national: 06 12 34 56 78
    r"|3\d{2}[ .]\d{3}[ .]?\d{3,4}"                    # IT mobile: 333 123 4567
    r")(?![\w/-])")
_JID = re.compile(r"(?<![\w.])(\d{10,}(?:-\d{6,})?)@(g\.us|s\.whatsapp\.net|lid|c\.us)\b")
_FLOAT4 = r"-?\d{1,3}\.\d{4,}"
_COORD_PAIR = re.compile(rf"(?<![\w.])({_FLOAT4})\s*,\s*({_FLOAT4})(?![\w.])")
_COORD_KEY = re.compile(rf"\b(lat|latitude|lng|lon|long|longitude)\b[\"']?\s*[:=]\s*[\"']?({_FLOAT4})", re.I)
_HOSTPATH = re.compile(r"(?<![\w.-])(/mnt/(?:user0?|cache|disk\d+|disks|remotes|addons)(?:/[^\s\"'`<>|;:,)\]}]*)?"
                       r"|/boot/config(?:/[^\s\"'`<>|;:,)\]}]*)?)")
# the generic Unraid profile: a share root, a well-known share, at most two
# names under it (`/mnt/user/appdata/<service>/<file>`), or a stock /boot/config path
_HOSTPATH_OK = re.compile(
    r"^/mnt/(?:user0?|cache|disk\d+)(?:/(?:(?:appdata|system|domains|isos)(?:/[\w.<>-]+)*|projects(?:/[\w.-]+)?))?/?$"
    r"|^/boot/config(?:/(?:go|ident\.cfg|ssh|ssl|plugins|shares|network\.cfg|docker\.cfg)(?:/[\w.-]+)*)?/?$")
_BIRTH = re.compile(r"\b(birthday|birth|born|dob|compleanno|nascita|nato|nata|anniversaire|naissance|"
                    r"n\u00e9e|geburtstag|geboren)\b", re.I)
_MONTHS = (r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|gen|mag|giu|lug|ago|set|ott|dic|"
           r"janv|f[ée]v|avr|mai|juin|juil|ao[uû]t|sept|d[ée]c)[a-zàéû]*")
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}(?:[/.]\d{2,4})?|"
                   rf"\d{{1,2}}\s+{_MONTHS}(?:\s+\d{{4}})?|{_MONTHS}\s+\d{{1,2}}(?:,?\s+\d{{4}})?)\b", re.I)
_FAKE_PEOPLE = re.compile(r"\b(alice|bob|carol|charlie|dave|eve|frank|grace|heidi|ivan|judy|mallory|"
                          r"oscar|peggy|trent|victor|walter|acme|example|test|demo|john doe|jane doe)\b", re.I)
_FAKE_DATES = ("1970-01-01", "2000-01-01", "1900-01-01", "01/01/1970", "01/01/2000")
_NAMEISH = re.compile(r"\b[A-ZÀ-Ý][a-zà-ÿ]{2,}\b")


def _fake_digits(d: str) -> bool:
    return ("555" in d or len(set(d)) <= 2 or "123456" in d or "987654" in d
            or re.search(r"(\d)\1{5,}", d) is not None)


def _phone_ok(s: str) -> bool:
    d = re.sub(r"\D", "", s)
    if d.startswith("00"):
        d = d[2:]
    if len(d) < 9 or len(d) > 15:
        return True
    if _fake_digits(d):
        return True
    national = d[2:] if d.startswith("33") else d[1:] if d.startswith("0") else ""
    if national.startswith("63998"):
        return True                                  # FR fiction range 06 39 98 xx xx
    if d.startswith("39000") or "7700900" in d:
        return True                                  # +39 000…, UK drama range 07700 900xxx
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s.strip()):
        return True                                  # an IP, not a phone
    return False


def _coord_ok(a: str, b: str) -> bool:
    try:
        x, y = float(a), float(b)
    except ValueError:
        return True
    if not (-90 <= x <= 90 and -180 <= y <= 180):
        return True
    if abs(x) < 1 and abs(y) < 1:                   # 0.1234, 0.5678: a vector, not a place
        return True
    return not (_precise(a) and _precise(b))


def _precise(v: str) -> bool:
    """At least 4 significant decimals: 45.0712 is a street, 45.5000 is not."""
    return len(v.split(".", 1)[1].rstrip("0")) >= 4 if "." in v else False


def generic_findings(line: str) -> List[str]:
    """The ids of the generic rules `line` breaks."""
    out: List[str] = []
    for m in _IPV4.finditer(line):
        ip, prefix = m.group(1), m.group(2)
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if not any(addr in n for n in _PRIVATE_NETS):
            continue
        if prefix:                                   # 10.0.0.0/8 in an SSRF blocklist: a range
            try:
                net = ipaddress.ip_network(ip + prefix, strict=False)
                if net.network_address == addr and net.prefixlen < 32:
                    continue
            except ValueError:
                pass
        if str(addr).endswith((".0", ".255")) or str(addr) in ("10.0.0.1", "192.168.0.1"):
            continue                                 # network/broadcast/default gateway: generic
        out.append("private-ip")
        break
    for m in _EMAIL.finditer(line):
        local, dom = m.group(1), m.group(2)
        before = line[:m.start()]
        if before.endswith(":") and not before.lower().endswith("mailto:"):
            continue                                 # user:token@host in a URL: a credential, not a mailbox
        if _FAKE_MAIL_DOMAINS.search(dom) or len(dom.split(".")[-2]) <= 2 or _FAKE_MAIL_LOCAL.match(local) or "${" in line[max(0, m.start() - 2):m.end()]:
            continue
        out.append("email")
        break
    for m in _JID.finditer(line):
        if not _fake_digits(m.group(1).split("-")[0]):
            out.append("whatsapp-jid")
            break
    if "whatsapp-jid" not in out:
        for m in _PHONE.finditer(line):
            if not _phone_ok(m.group(1)):
                out.append("phone")
                break
    floats = re.findall(_FLOAT4, line)
    if len(floats) < 3 or _COORD_KEY.search(line):  # 3+ precise floats in a row = a vector
        for m in _COORD_PAIR.finditer(line):
            if not _coord_ok(m.group(1), m.group(2)):
                out.append("coordinates")
                break
        else:
            for m in _COORD_KEY.finditer(line):
                v = m.group(2)
                if abs(float(v)) >= 1 and _precise(v):
                    out.append("coordinates")
                    break
    for m in _HOSTPATH.finditer(line):
        if not _HOSTPATH_OK.match(m.group(1).rstrip(".")):
            out.append("host-path")
            break
    if _BIRTH.search(line):
        for m in _DATE.finditer(line):
            d = m.group(1)
            if d in _FAKE_DATES or _FAKE_PEOPLE.search(line):
                continue
            y = re.search(r"(?:19|20)\d{2}", d)
            if y and not 1900 < int(y.group(0)) < 2026:
                continue                             # a future or current date: not a birth date
            if not y and re.fullmatch(r"\d{1,2}[/.]\d{1,2}", d):
                a, b = (int(x) for x in re.split(r"[/.]", d))
                if not (1 <= a <= 31 and 1 <= b <= 12) or len(d) < 4:
                    continue                         # 3/4, 1.5: a fraction or a version
            rest = _BIRTH.sub(" ", line)
            if _NAMEISH.search(rest) or re.search(r"\b(name|nome|nom)\b", line, re.I):
                out.append("birthdate")
                break
    return out


# ── configuration (.privacy-guard.json in the scanned repository) ──────────

DEFAULT_SKIP = ("*package-lock.json", "*pnpm-lock.yaml", "*yarn.lock", "*.lock", "*go.sum",
                "*.min.js", "*.min.css", "*.svg", "*.map", "*requirements.lock", "*.pdf")


@dataclass
class Config:
    allow: List[Tuple[Set[str], List[str]]]
    skip: List[str]
    generic: bool = True                     # False: only the personal blocklist (--no-generic)
    ignore_categories: Set[str] = field(default_factory=set)   # --ignore-category
    # --fp-skip: (path glob, categories) where blocklist hits are NOT checked. Set
    # only by the machine's own policy (never from the repository's config).
    fp_skip: List[Tuple[str, Set[str]]] = field(default_factory=list)

    @staticmethod
    def load(root: Optional[str]) -> "Config":
        p = os.path.join(root, CONFIG_NAME) if root else ""
        return Config.from_text(_read(p) if p and os.path.isfile(p) else "")

    @staticmethod
    def from_text(text: str) -> "Config":
        """`.privacy-guard.json` content; empty = the defaults."""
        allow: List[Tuple[Set[str], List[str]]] = []
        skip = list(DEFAULT_SKIP)
        if text.strip():
            cfg = json.loads(text)
            if not isinstance(cfg, dict):
                raise ValueError(f"{CONFIG_NAME}: not a JSON object")
            unknown = sorted(set(cfg) - set(CONFIG_KEYS))
            if unknown:                              # e.g. a blocklist pasted in: refused
                raise ValueError(f"{CONFIG_NAME}: unknown key(s) {', '.join(unknown)[:80]} "
                                 f"(allowed: {', '.join(CONFIG_KEYS)}); personal values never go here")
            for a in cfg.get("allow", []):
                allow.append((set(a.get("rules", [])), list(a.get("paths", []))))
            skip += list(cfg.get("skip_paths", []))
        return Config(allow, skip)

    def skipped(self, path: str) -> bool:
        return any(fnmatch.fnmatch(path, g) for g in self.skip)

    def allowed(self, rule: str, path: str) -> bool:
        return any((rule in rules or "*" in rules) and any(fnmatch.fnmatch(path, g) for g in globs)
                   for rules, globs in self.allow)

    def fp_ignored(self, path: str) -> Set[str]:
        """Blocklist categories not reported for `path`: --ignore-category plus
        the --fp-skip entries whose glob matches it ("*" = every category)."""
        out = set(self.ignore_categories)
        for glob, cats in self.fp_skip:
            if path and path_glob(path, glob):
                out |= cats
        return out


def path_glob(path: str, glob: str) -> bool:
    """fnmatch where `*` also crosses `/` and a leading `**/` may match nothing:
    `**/vendor/**` matches `vendor/x.js` and `a/vendor/b/x.js`; `LICENSE` only
    the root file."""
    return fnmatch.fnmatchcase(path, glob) or (glob.startswith("**/") and fnmatch.fnmatchcase(path, glob[3:]))


def parse_fp_skip(spec: str) -> Tuple[str, Set[str]]:
    """`GLOB` (every category) or `GLOB=cat1,cat2`."""
    glob, sep, cats = spec.partition("=")
    if not glob.strip():
        raise ValueError("--fp-skip needs a path glob")
    got = {c.strip() for c in cats.split(",") if c.strip()} if sep else set()
    return glob.strip(), got or {ALL_CATEGORIES}


# ── scanning ────────────────────────────────────────────────────────────────

def scan_line(path: str, lineno: int, text: str, cfg: Config, bl: Optional[Blocklist],
              where: str = "") -> List[Finding]:
    out: List[Finding] = []
    if bl is not None:
        skip = cfg.fp_ignored(path)
        cat = bl.match(text, skip) if ALL_CATEGORIES not in skip else None
        if cat:                                      # never allowlistable from the repo
            out.append(Finding(path, lineno, f"fingerprint:{cat}", where))
    if not cfg.generic or path and cfg.skipped(path) or ALLOW_MARK in text:
        return out
    for rule in generic_findings(text):
        if not cfg.allowed(rule, path):
            out.append(Finding(path, lineno, rule, where))
    return out


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_COMMIT_MARK = "\x00privacy-guard-commit "


def scan_patch(patch: str, cfg: Config, bl: Optional[Blocklist]) -> List[Finding]:
    """Added lines of a unified diff (`git diff`), or of `git log -p` produced
    with `--format=` + COMMIT_FORMAT (commit messages are scanned too)."""
    out: List[Finding] = []
    path = ""
    lineno = 0
    where = ""
    in_msg = False
    msg: List[str] = []

    def flush_msg() -> None:
        if msg:
            for ln in msg:
                out.extend(scan_line(f"(commit message {where})", 0, ln, cfg, bl))
            msg.clear()

    for raw in patch.split("\n"):
        if raw.startswith(_COMMIT_MARK):
            flush_msg()
            where = raw[len(_COMMIT_MARK):].strip()[:10]
            in_msg = True
            path = ""
            continue
        if in_msg:
            if raw.startswith("diff --git ") or raw.startswith("diff --cc ") or raw.startswith("diff --combined "):
                in_msg = False
                flush_msg()
            else:
                msg.append(raw)
                continue
        if raw.startswith("+++ "):
            p = raw[4:]
            path = "" if p == "/dev/null" else (p[2:] if p.startswith("b/") else p)
            skip = cfg.fp_ignored(path)
            cat = (bl.match(path.replace("/", " "), skip)
                   if path and bl is not None and ALL_CATEGORIES not in skip else None)
            if cat:                                  # a file named after a person
                out.append(Finding(path, 0, f"fingerprint:{cat}", where))
            continue
        if raw.startswith("--- ") or raw.startswith("diff ") or raw.startswith("index "):
            continue
        m = _HUNK.match(raw)
        if m:
            lineno = int(m.group(1))
            continue
        if raw.startswith("+") and path:
            out.extend(scan_line(path, lineno, raw[1:], cfg, bl, where))
            lineno += 1
        elif raw.startswith(" "):
            lineno += 1
    flush_msg()
    return _dedupe(out)


def scan_text(label: str, text: str, cfg: Config, bl: Optional[Blocklist]) -> List[Finding]:
    """A free text (a PR title/body, a commit message): every line."""
    out: List[Finding] = []
    for i, ln in enumerate(text.splitlines(), 1):
        out.extend(scan_line(label, i, ln, cfg, bl))
    return _dedupe(out)


def scan_files(paths: Sequence[str], cfg: Config, bl: Optional[Blocklist], root: str = "") -> List[Finding]:
    out: List[Finding] = []
    for p in paths:
        rel = os.path.relpath(p, root) if root else p
        try:
            with open(p, "rb") as f:
                blob = f.read(4 * 1024 * 1024)
        except OSError:
            continue
        if b"\0" in blob[:8192]:
            continue
        for i, ln in enumerate(blob.decode("utf-8", "replace").splitlines(), 1):
            out.extend(scan_line(rel, i, ln, cfg, bl))
    return _dedupe(out)


def _dedupe(fs: Iterable[Finding]) -> List[Finding]:
    seen: Set[Finding] = set()
    out: List[Finding] = []
    for f in fs:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


# ── git plumbing (the CLI and the local hooks; the runner brings its own git) ──

GitRunner = Callable[[Sequence[str]], str]
DIFF_OPTS = ("-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--diff-filter=AMCR")
COMMIT_FORMAT = "--format=%x00privacy-guard-commit %H%n%B"


def default_git(repo: str) -> GitRunner:
    def run(args: Sequence[str]) -> str:
        r = subprocess.run(["git", "-C", repo, "-c", "core.fsmonitor=false", "-c", "core.quotePath=false",
                            *args], capture_output=True, text=True, errors="replace")
        if r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[-200:]}")
        return r.stdout
    return run


def staged_patch(git: GitRunner) -> str:
    return git(["diff", "--cached", *DIFF_OPTS])


def worktree_patch(git: GitRunner, repo: str) -> str:
    """Everything a `git add -A && git commit` could record: tracked changes
    against HEAD plus untracked, not ignored files (as added files)."""
    try:
        git(["rev-parse", "--verify", "-q", "HEAD"])
        base = "HEAD"
    except RuntimeError:
        base = EMPTY_TREE
    parts = [git(["diff", base, *DIFF_OPTS])]
    for rel in git(["ls-files", "--others", "--exclude-standard", "-z"]).split("\0"):
        if not rel:
            continue
        try:
            with open(os.path.join(repo, rel), "rb") as f:
                blob = f.read(4 * 1024 * 1024)
        except OSError:
            continue
        if b"\0" in blob[:8192]:
            continue
        lines = blob.decode("utf-8", "replace").splitlines()
        parts.append(f"+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{x}\n" for x in lines))
    return "\n".join(parts)


def range_patch(git: GitRunner, revs: Sequence[str]) -> str:
    """`git log -p` of the commits selected by `revs` (e.g. ["a..b"] or
    ["<sha>", "--not", "--remotes=origin"]): every commit's added lines and
    its message; merges show only what the merge itself changed."""
    if not revs:
        return ""
    return git(["log", "-p", "--diff-merges=remerge", COMMIT_FORMAT, *DIFF_OPTS, *revs, "--"])


def pre_push_revs(stdin_text: str, remote: str) -> List[List[str]]:
    """The rev lists of a pre-push hook's stdin (`<lref> <lsha> <rref> <rsha>`):
    the commits the push sends, i.e. not already on the remote branch nor on
    any other branch of that remote (merging the remote's main into a branch
    sends none of main's commits)."""
    out: List[List[str]] = []
    named = bool(remote) and "/" not in remote and ":" not in remote   # a remote name, not a URL
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        _lref, lsha, _rref, rsha = parts
        if lsha == NULL_SHA:                         # a delete: nothing is sent
            continue
        if rsha == NULL_SHA:
            out.append([lsha, "--not", f"--remotes={remote}" if named else "--remotes"])
        else:
            out.append([lsha, "--not", rsha] + ([f"--remotes={remote}"] if named else []))
    return out


# ── gitleaks ────────────────────────────────────────────────────────────────

def find_gitleaks(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    env = os.environ if env is None else env
    p = env.get(ENV_GITLEAKS)
    if p and os.access(p, os.X_OK):
        return p
    return shutil.which("gitleaks")


GITLEAKS_CONFIG = ".gitleaks.toml"
GITLEAKS_IGNORE = ".gitleaksignore"
GITLEAKS_DEFAULT_CONFIG = "[extend]\nuseDefault = true\n"


def _git_show(repo: str, rev: str, path: str) -> Optional[str]:
    r = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True, text=True,
                       errors="replace")
    return r.stdout if r.returncode == 0 else None


def run_gitleaks(binary: str, repo: str, mode: str, revs: Sequence[str] = (),
                 config_rev: str = "") -> List[Finding]:
    """mode: staged | unstaged | range. Findings are file:line:rule (redacted).

    With `config_rev` (CI: the PR's base) the gitleaks policy files
    (.gitleaks.toml, .gitleaksignore) are read as committed at that rev, like
    .privacy-guard.json: a change cannot allowlist itself. When the rev has
    none, an explicit default config / empty ignore file is passed so the
    tree's own copies are never auto-discovered. Without a rev the work tree's
    files apply (local hooks) and a notice says so. Inline `gitleaks:allow`
    comments are a per-line, visible-in-the-diff mechanism and stay honoured."""
    fd, report = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    gl_tmp = tempfile.mkdtemp(prefix="pg-gitleaks-")
    try:
        base = [binary]
        if mode == "staged":
            base += ["git", "--pre-commit", "--staged"]
        elif mode == "unstaged":
            base += ["git", "--pre-commit"]
        else:
            base += ["git", "--log-opts=" + " ".join(revs)]
        cmd = base + ["--redact", "--no-banner", "--exit-code", "0", "--log-level", "error",
                      "--report-format", "json", "--report-path", report]
        if config_rev:
            cfg = os.path.join(gl_tmp, GITLEAKS_CONFIG)
            ign = os.path.join(gl_tmp, GITLEAKS_IGNORE)
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(_git_show(repo, config_rev, GITLEAKS_CONFIG) or GITLEAKS_DEFAULT_CONFIG)
            with open(ign, "w", encoding="utf-8") as f:
                f.write(_git_show(repo, config_rev, GITLEAKS_IGNORE) or "")
            cmd += ["--config", cfg, "--gitleaks-ignore-path", ign]
        else:
            print(f"privacy-guard: note: no --config-rev: gitleaks uses the work tree's {GITLEAKS_CONFIG} "
                  f"and {GITLEAKS_IGNORE} (a change can edit them; CI passes the base).", file=sys.stderr)
            cfg = os.path.join(repo, GITLEAKS_CONFIG)
            if os.path.isfile(cfg):
                cmd += ["--config", cfg]
        cmd.append(repo)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode not in (0,):
            raise RuntimeError(f"gitleaks failed ({r.returncode}): {r.stderr.strip()[-200:]}")
        with open(report, encoding="utf-8") as f:
            txt = f.read().strip() or "[]"
        out = []
        for item in json.loads(txt):
            out.append(Finding(item.get("File", "?"), int(item.get("StartLine") or 0),
                               "gitleaks:" + str(item.get("RuleID", "secret")),
                               str(item.get("Commit") or "")[:10]))
        return out
    finally:
        shutil.rmtree(gl_tmp, ignore_errors=True)
        try:
            os.unlink(report)
        except OSError:
            pass


# ── CLI ─────────────────────────────────────────────────────────────────────

def report(findings: Sequence[Finding], action: str, stream=None) -> None:
    stream = stream or sys.stderr
    print(f"privacy-guard: {len(findings)} finding(s): {action} BLOCKED.", file=stream)
    for f in findings[:50]:
        print(f.render(), file=stream)
    if len(findings) > 50:
        print(f"  … and {len(findings) - 50} more", file=stream)
    print("The matched values are never printed. " + ADVICE, file=stream)
    if any(f.rule.startswith("fingerprint:") for f in findings):
        print("fingerprint:* = a value on the owner's personal blocklist. It cannot be allowed from "
              "the repository: remove the value.", file=stream)
    if any(not f.rule.startswith(("fingerprint:", "gitleaks:")) for f in findings):
        print(f"A generic rule is wrong here? Put `{ALLOW_MARK}` on that line, or a path entry "
              f"in {CONFIG_NAME} (reviewed like any other change).", file=stream)


def _repo_root(path: str) -> str:
    r = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else os.path.abspath(path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="privacy_guard", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan", help="scan a diff, a commit range, files or stdin")
    what = sc.add_mutually_exclusive_group(required=True)
    what.add_argument("--staged", action="store_true", help="the index (pre-commit)")
    what.add_argument("--worktree", action="store_true", help="HEAD vs working tree + untracked files")
    what.add_argument("--range", metavar="REVS",
                      help="git log revs in ONE argument, e.g. 'origin/main..HEAD' or 'HEAD --not --remotes'")
    what.add_argument("--pre-push", metavar="REMOTE", help="read a pre-push hook's stdin")
    what.add_argument("--commit-msg", metavar="FILE", help="a commit message file (commit-msg hook)")
    what.add_argument("--patch", metavar="FILE", help="a unified diff file ('-' = stdin)")
    what.add_argument("--files", nargs="+", metavar="PATH", help="whole files")
    sc.add_argument("--repo", default=".", help="repository (default: current directory)")
    sc.add_argument("--config-rev", metavar="REV",
                    help=f"read {CONFIG_NAME} as committed at REV (CI: the PR's base), not from the work tree")
    sc.add_argument("--fingerprints", help=f"blocklist file (default ${ENV_FINGERPRINTS})")
    sc.add_argument("--salt-file", help=f"salt file (default ${ENV_SALT_FILE} or next to the blocklist)")
    sc.add_argument("--require-gitleaks", action="store_true", help="fail if gitleaks is missing (CI)")
    sc.add_argument("--no-gitleaks", action="store_true")
    sc.add_argument("--require-fingerprints", action="store_true", help="fail if the blocklist is missing")
    sc.add_argument("--action", default="", help="word used in the report (commit, push…)")
    sc.add_argument("--no-generic", action="store_true",
                    help="only the personal blocklist (e.g. a private infrastructure repository)")
    sc.add_argument("--ignore-category", action="append", default=[], metavar="CAT",
                    help="do not report blocklist hits of this category (repeatable)")
    sc.add_argument("--fp-skip", action="append", default=[], metavar="GLOB[=CAT,...]",
                    help="do not check the blocklist in files matching GLOB (only CATs if given); "
                         "generic rules and gitleaks still run there. For the machine's policy, "
                         "never set from a repository (repeatable)")
    args = ap.parse_args(argv)

    try:
        repo = _repo_root(args.repo)
        if args.config_rev:
            r = subprocess.run(["git", "-C", repo, "show", f"{args.config_rev}:{CONFIG_NAME}"],
                               capture_output=True, text=True)
            cfg = Config.from_text(r.stdout if r.returncode == 0 else "")
        else:
            cfg = Config.load(repo)
        cfg.generic = not args.no_generic
        cfg.ignore_categories = set(args.ignore_category)
        cfg.fp_skip = [parse_fp_skip(s) for s in args.fp_skip]
        bl, warn = load_blocklist(args.fingerprints, args.salt_file)
        if warn:
            print("privacy-guard: " + warn, file=sys.stderr)
            if args.require_fingerprints:
                return 2
        elif bl is not None and os.environ.get("PRIVACY_GUARD_VERBOSE"):
            print(f"privacy-guard: blocklist loaded ({len(bl)} fingerprints)", file=sys.stderr)
        git = default_git(repo)
        findings: List[Finding] = []
        action = args.action
        gl_mode, gl_ranges = "", []   # one gitleaks run per range
        if args.staged:
            findings = scan_patch(staged_patch(git), cfg, bl)
            action, gl_mode = action or "commit", "staged"
        elif args.worktree:
            findings = scan_patch(worktree_patch(git, repo), cfg, bl)
            action, gl_mode = action or "commit", "unstaged"
        elif args.range:
            revs = args.range.split()
            findings = scan_patch(range_patch(git, revs), cfg, bl)
            action, gl_mode, gl_ranges = action or "push", "range", [revs]
        elif args.pre_push is not None:
            for revs in pre_push_revs(sys.stdin.read(), args.pre_push):
                findings += scan_patch(range_patch(git, revs), cfg, bl)
                gl_ranges.append(revs)          # every ref pushed, not just the last
            action, gl_mode = action or "push", "range" if gl_ranges else ""
        elif args.commit_msg:
            text = "\n".join(x for x in _read(args.commit_msg).splitlines() if not x.startswith("#"))
            findings = scan_text("(commit message)", text, cfg, bl)
            action = action or "commit"
        elif args.patch:
            data = sys.stdin.read() if args.patch == "-" else _read(args.patch)
            findings = scan_patch(data, cfg, bl)
            action = action or "change"
        else:
            findings = scan_files(args.files, cfg, bl, repo)
            action = action or "change"
        if gl_mode and not args.no_gitleaks:
            binary = find_gitleaks()
            if binary:
                for gl_revs in (gl_ranges or [[]]):
                    findings += run_gitleaks(binary, repo, gl_mode, gl_revs, args.config_rev or "")
            elif args.require_gitleaks:
                print("privacy-guard: gitleaks is required but was not found.", file=sys.stderr)
                return 2
            else:
                print("privacy-guard: note: gitleaks not installed, secret scan skipped.", file=sys.stderr)
        findings = _dedupe(findings)
        if findings:
            report(findings, action)
            return 1
        return 0
    except Exception as e:  # noqa: BLE001 - one line, never a value
        print(f"privacy-guard: internal error: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
