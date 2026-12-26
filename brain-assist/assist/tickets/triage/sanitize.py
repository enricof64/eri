# SPDX-License-Identifier: MPL-2.0
"""The filter on the only free text of a public reply: the summary (SPEC §1002.4). It FAILS CLOSED: ``clean_summary``
returns the text or None, and None means no public reply. Run again when the row is sent.

Nothing here tries to understand the text. It accepts a narrow shape (one line of plain words) and rejects anything that
could carry data out, link somewhere, mention someone or look like a secret, a path or a copy of a file the sandbox read."""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional
from urllib.parse import urlsplit

MAX_SUMMARY = 300
NGRAM = 6

_URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s]+")
_BARE_HOST = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|app|ai|info|xyz|cloud|page|site|online|"
                        r"ru|cn|top|tk)\b(?:/[^\s]*)?")
_SECRET = re.compile(
    r"(?i)(?:\bgh[pousr]_[A-Za-z0-9]{16,}|\bgithub_pat_\w{16,}|\bsk-[A-Za-z0-9_-]{12,}|\bAKIA[0-9A-Z]{12,}|\bxox[abprs]-[\w-]{8,}"
    r"|\beyJ[\w-]{10,}\.[\w-]{10,}|-----BEGIN|\b[0-9a-f]{24,}\b|[A-Za-z0-9+/_=-]{32,})")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_IPV6 = re.compile(r"(?i)\b(?:[0-9a-f]{1,4}:){2,}[0-9a-f]{0,4}\b|::[0-9a-f]{1,4}\b")
_ABS_PATH = re.compile(r"(?<![\w/.])(?:/[\w.@+-]+){2,}|(?<![\w])[A-Za-z]:\\|(?<![\w])~/|\.\./|\\\\")
_MENTION = re.compile(r"(?<![\w])@\w")
_ISSUE_REF = re.compile(r"(?<![\w&])#\d+|\bGH-\d+\b|\b[\w.-]+/[\w.-]+#\d+")
_MD = re.compile(r"!\[|\]\(|\[[^\]]*\]\[|`|~~~|^\s{0,3}(?:[-*+]|\d+\.)\s|^\s{0,3}>", re.M)
_BAD_CHAR = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}


def _chars_ok(s: str) -> bool:
    return not any(unicodedata.category(ch) in _BAD_CHAR for ch in s)


def _words(s: str) -> list:
    return re.findall(r"\w+", s.lower())


def _grams(words: list, n: int) -> set:
    return {tuple(words[i:i + n]) for i in range(0, len(words) - n + 1)}


def _url_ok(url: str, repo_slug: str, docs_hosts: Iterable[str]) -> bool:
    u = url.rstrip(".,;:!?)")
    parts = urlsplit(u if "//" in u else "https://" + u)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("https", "") or parts.username or parts.password or parts.query or parts.fragment:
        return False
    if host == "github.com":
        low = parts.path.lower().rstrip("/")
        slug = repo_slug.lower()
        return bool(slug) and (low == "/" + slug or low.startswith("/" + slug + "/")) and ".." not in low
    return host in {h.lower() for h in docs_hosts} and ".." not in parts.path


def clean_summary(summary: str, *, repo_slug: str = "", docs_hosts: Iterable[str] = (), issue_text: str = "",
                  read_texts: Iterable[str] = ()) -> Optional[str]:
    """The summary, whitespace-normalised, or None when anything is off. Empty is allowed (the template omits it)."""
    if not isinstance(summary, str):
        return None
    s = summary.strip()
    if not s:
        return ""
    if len(s) > MAX_SUMMARY or "\n" in s or "\r" in s or not _chars_ok(s):
        return None
    if "<" in s or ">" in s or "&#" in s or "&lt" in s.lower() or _MD.search(s):
        return None
    if _MENTION.search(s) or _ISSUE_REF.search(s) or _EMAIL.search(s):
        return None
    if _SECRET.search(s) or _IPV4.search(s) or _IPV6.search(s) or _ABS_PATH.search(s):
        return None
    urls = _URL.findall(s)
    for u in urls:
        if not _url_ok(u, repo_slug, docs_hosts):
            return None
    rest = _URL.sub(" ", s)
    for m in _BARE_HOST.finditer(rest):
        if not _url_ok(m.group(0), repo_slug, docs_hosts):
            return None
    # nothing copied from a file the sandbox read (unless the issue itself says it): a run of NGRAM words, or
    # the whole summary when it is shorter than that but not trivial
    w = _words(s)
    n = NGRAM if len(w) >= NGRAM else (len(w) if len(w) >= 4 else 0)
    if n:
        mine = _grams(w, n)
        known = _grams(_words(issue_text), n)
        for t in read_texts:
            if (mine - known) & _grams(_words(t), n):
                return None
    return " ".join(s.split())
