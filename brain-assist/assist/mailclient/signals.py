# SPDX-License-Identifier: MPL-2.0
"""The phishing signals of one message (ERI Mail M9 slice 6): a DETERMINISTIC list of things worth a second look, each with a stable
code, no model and no network. The reader shows them under the header with plain reasons; none of them blocks, moves or deletes
anything, and absence of signals is not a guarantee.

Every signal is a fact about the message that a person can check: the display name vs the address, `Reply-To` vs `From`, the
sender's authentication, link hosts (look-alike, punycode, text vs target) and attachments that run (executable, double extension).
Hosts are compared as written; no DNS lookup is made.
"""
from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

EXEC_EXT = {"exe", "scr", "bat", "cmd", "com", "pif", "js", "jse", "vbs", "vbe", "wsf", "wsh", "ps1", "msi", "msp", "jar", "lnk", "hta", "cpl", "reg",
            "iso", "img", "dll", "docm", "xlsm", "pptm", "dotm", "xlsb"}
DOC_EXT = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "jpg", "jpeg", "png", "gif", "zip", "rtf", "csv", "mp3", "mp4"}
MAX_LINKS = 60
_URLISH = re.compile(r"^(?:https?://)?([a-z0-9][a-z0-9.-]{1,200}\.[a-z]{2,24})(?:[/:?#]|$)", re.I)
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"')\]]{4,300}", re.I)
_ADDR = re.compile(r"[A-Za-z0-9._%+'-]{1,64}@([A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24})")
_CONFUSABLE = str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "|": "l"})
SHARED = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "proton.me", "protonmail.com", "gmx.com", "aol.com"}


def _domain(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].strip().lower() if "@" in (addr or "") else ""


def _base(host: str) -> str:
    """The registrable part, approximately: the last two labels (three for a short second-level like co.uk). No public-suffix list."""
    p = [x for x in host.lower().strip(".").split(".") if x]
    if len(p) >= 3 and len(p[-1]) == 2 and p[-2] in ("co", "com", "org", "net", "gov", "ac", "edu"):
        return ".".join(p[-3:])
    return ".".join(p[-2:]) if len(p) >= 2 else host.lower()


def _skeleton(label: str) -> str:
    return unicodedata.normalize("NFKC", label).lower().translate(_CONFUSABLE).replace("rn", "m").replace("vv", "w")


def _scripts(s: str) -> int:
    out = set()
    for ch in s:
        if ch.isalpha():
            try:
                out.add(unicodedata.name(ch).split()[0])
            except ValueError:
                out.add("?")
    return len(out)


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: List[Tuple[str, str]] = []
        self._href: Optional[str] = None
        self._text: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag == "a" and len(self.links) < MAX_LINKS:
            self._href = dict(attrs).get("href") or ""
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._text).split())[:300]))
            self._href = None


def _host(url: str) -> str:
    try:
        u = urlsplit(url.strip())
    except ValueError:
        return ""
    return (u.hostname or "").lower() if u.scheme.lower() in ("http", "https") else ""


def auth_of(headers: Dict[str, str]) -> Dict[str, str]:
    ar = (headers.get("authentication-results") or "").lower()
    out = {}
    for k in ("spf", "dkim", "dmarc"):
        m = re.search(k + r"=(\w+)", ar)
        out[k] = "pass" if m and m.group(1) == "pass" else ("fail" if m and m.group(1) in ("fail", "softfail", "permerror", "temperror") else "none")
    return out


def analyze(*, from_name: str, from_addr: str, headers: Dict[str, str], text: str = "", html: Optional[str] = None,
            attachments: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    """`[{code, level (info|warn), detail}]`; `detail` is a short fact (a host, a name), never mail text beyond that."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    out: List[Dict[str, Any]] = []
    fdom = _domain(from_addr)

    def add(code: str, level: str, detail: str = "") -> None:
        out.append({"code": code, "level": level, "detail": detail[:120]})

    # 1. the display name carries an address of another domain
    m = _ADDR.search(from_name or "")
    if m and fdom and _base(m.group(1)) != _base(fdom):
        add("name_has_other_address", "warn", m.group(0))
    # 2. Reply-To goes elsewhere
    rt = _ADDR.search(h.get("reply-to", ""))
    if rt and fdom and _base(rt.group(1)) != _base(fdom):
        add("reply_to_differs", "warn", rt.group(1))
    # 3. the sender's own authentication
    a = auth_of(h)
    fails = [k.upper() for k, v in a.items() if v == "fail"]
    if fails:
        add("auth_failed", "warn", ", ".join(fails))
    elif h.get("authentication-results") and all(v == "none" for v in a.values()):
        add("auth_absent", "info")
    # 4. links
    links: List[Tuple[str, str]] = []
    if html:
        p = _Anchors()
        try:
            p.feed(html[:400_000])
        except Exception:  # noqa: BLE001 - hostile markup never breaks the panel
            pass
        links = p.links
    for u in _URL_IN_TEXT.findall(text or "")[:MAX_LINKS]:
        links.append((u, ""))
    seen: set = set()
    for href, label in links:
        host = _host(href)
        if not host or host in seen:
            continue
        seen.add(host)
        if "xn--" in host:
            add("link_punycode", "warn", host)
        elif _scripts(host.replace(".", "").replace("-", "")) > 1:
            add("link_mixed_script", "warn", host)
        elif fdom and _base(host) != _base(fdom) and _skeleton(_base(host).split(".")[0]) == _skeleton(_base(fdom).split(".")[0]) and fdom not in SHARED:
            add("link_lookalike", "warn", host)
        if label:
            lm = _URLISH.match(label)
            if lm and _base(lm.group(1).lower()) != _base(host):
                add("link_text_differs", "warn", f"{lm.group(1).lower()} -> {host}")
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
            add("link_ip_host", "warn", host)
    # 5. attachments that run
    for att in attachments:
        name = str(getattr(att, "name", "") or "").lower()
        parts = name.rsplit(".", 2)
        ext = parts[-1] if "." in name else ""
        if ext in EXEC_EXT:
            if len(parts) == 3 and parts[-2] in DOC_EXT:
                add("attachment_double_extension", "warn", name)
            else:
                add("attachment_runs", "warn", name)
    # de-duplicate by (code, detail), keep order
    uniq, keys = [], set()
    for s in out:
        k = (s["code"], s["detail"])
        if k not in keys:
            keys.add(k)
            uniq.append(s)
    return uniq[:12]
