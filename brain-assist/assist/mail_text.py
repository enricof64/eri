# SPDX-License-Identifier: MPL-2.0
"""Readable text out of a mail body (SPEC §940).

Mail bodies arrive full of kilometre-long links: link-protection wrappers
(mailinblack, Outlook SafeLinks, Proofpoint URL Defense, Google redirects,
Barracuda, Mimecast), newsletter click trackers, tracking pixels and image
placeholders. They make a document unreadable, burn tokens and hide the real
destination. `clean_mail_text` turns a body into text a person or a model can
read:

- a known wrapper is unwrapped to the REAL destination (percent-decoding, the
  Proofpoint v3 scheme), checked to be http(s); when that fails the blob is
  replaced by a short `[link: domain]`, never kept;
- tracking parameters (utm_*, fbclid, ...) are dropped from every link;
- no URL longer than `MAX_URL` characters is ever emitted inline: a long one
  becomes `text (domain/…)` (after a word) or `[link: domain]` (alone); a
  short real link is kept as it is so the person can still follow it;
- tracking pixels, `[image: ...]` / `[cid:...]` placeholders, image links and
  `*bold*` markers are removed, blank runs collapsed;
- a trailing mailing-list footer is removed only when it is clearly one
  (an unsubscribe phrase AND a link, in a short last paragraph);
- `collapse_quotes=True` folds `>` blocks and "On ... wrote:" chains into a
  one-line note.

Pure: no network, no dependency (stdlib `html.parser` for HTML). Idempotent:
cleaning the output again changes nothing. Every pattern is linear on a
blob-shaped input (no nested quantifiers); the input is capped at `MAX_INPUT`.
"""
from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, List, Optional, Tuple
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

MAX_URL = 120            # longest URL emitted inline
MAX_INPUT = 2_000_000    # characters looked at; the rest is dropped
MAX_UNWRAP = 5           # nested wrappers followed
_MAX_TARGET = 20000      # an unwrapped destination longer than this is a blob

_OFF = {"0", "off", "false", "no", "raw"}


def enabled() -> bool:
    """`MAIL_TEXT_CLEAN` (default on); `off` restores the raw text everywhere."""
    return os.getenv("MAIL_TEXT_CLEAN", "on").strip().lower() not in _OFF


# ── tracking parameters ─────────────────────────────────────────────────────
# Extends the list of `news/rank.py` (kept apart on purpose: that one ranks
# feed items, this one must also cover mail-marketing platforms).
_TRACKING = re.compile(
    r"^(?:utm_.*|fbclid|gclid|dclid|gbraid|wbraid|msclkid|yclid|twclid|igshid|mc_.*|mkt_tok|"
    r"_hsenc|_hsmi|hsa_.*|__hs.*|vero_.*|oly_.*|ck_subscriber_id|s_cid|spm|trk|trkcampaign|"
    r"sc_.*|sg_.*|xtor|at_.*|cmp|ocid|ref|mbid|_ga|_gl|elqtrack.*|elq.*|mtm_.*|pk_.*|piwik_.*)$")


def _strip_tracking(url: str) -> str:
    try:
        u = urlsplit(url)
    except ValueError:
        return url
    if not u.query:
        return url
    keep = [p for p in u.query.split("&")
            if p and not _TRACKING.match(unquote(p.split("=", 1)[0]).lower())]
    return urlunsplit((u.scheme, u.netloc, u.path, "&".join(keep), u.fragment))


# ── unwrapping ──────────────────────────────────────────────────────────────

def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def domain_of(url: str) -> str:
    h = _host(url)
    return h[4:] if h.startswith("www.") else h


def _params(url: str) -> dict:
    try:
        q = urlsplit(url).query
    except ValueError:
        return {}
    out: dict = {}
    for k, v in parse_qsl(q, keep_blank_values=True, max_num_fields=60):
        out.setdefault(k.lower(), v)
    return out


def _http_target(v: Optional[str]) -> Optional[str]:
    """`v` when it is a usable http(s) destination (one more percent-decoding
    tried when it is still encoded), else None."""
    if not v:
        return None
    v = v.strip()
    if not re.match(r"(?i)https?://", v):
        d = unquote(v)
        if not re.match(r"(?i)https?://", d):
            return None
        v = d
    if len(v) > _MAX_TARGET or re.search(r"[\s<>\"]", v):
        return None
    try:
        u = urlsplit(v)
    except ValueError:
        return None
    if u.scheme.lower() not in ("http", "https") or not u.hostname or u.username or u.password:
        return None
    return v


def _on(host: str, *suffixes: str) -> bool:
    return any(host == s or host.endswith("." + s) for s in suffixes)


def _proofpoint_v3(url: str) -> Optional[str]:
    m = re.search(r"/v3/__(.+?)__;([^!]*)!!.*\$", url)
    if not m:
        return None
    target, table = m.group(1), m.group(2)
    if "*" in target:
        try:
            pad = "=" * (-len(table) % 4)
            chars = list(base64.urlsafe_b64decode(table + pad).decode("utf-8"))
        except Exception:
            return None
        parts = target.split("*")
        if len(parts) - 1 > len(chars):
            return None
        target = parts[0] + "".join(c + p for c, p in zip(chars, parts[1:]))
    return _http_target(target)


def _proofpoint_v2(url: str) -> Optional[str]:
    p = _params(url)
    if "d" not in p:
        return None
    return _http_target(unquote(p.get("u", "").replace("-", "%").replace("_", "/")))


def _unwrap_once(url: str) -> Tuple[Optional[str], bool]:
    """(destination, recognised). `recognised` is True for a known wrapper even
    when it cannot be decoded: the caller must then not keep the blob."""
    host = _host(url)
    try:
        path = urlsplit(url).path
    except ValueError:
        return None, False
    if _on(host, "mailinblack.com") and "/securelink" in path.lower():
        p = _params(url)
        return (_http_target(p.get("url")) if "key" in p else None), True
    if _on(host, "safelinks.protection.outlook.com"):
        p = _params(url)
        return (_http_target(p.get("url")) if ("data" in p or "sdata" in p) else None), True
    if _on(host, "urldefense.com", "urldefense.proofpoint.com"):
        if "/v3/" in path:
            return _proofpoint_v3(url), True
        if "/v2/" in path:
            return _proofpoint_v2(url), True
        if "/v1/" in path:
            p = _params(url)
            return (_http_target(p.get("u")) if "k" in p else None), True
        return None, True
    if _on(host, "cudasvc.com"):
        p = _params(url)
        return (_http_target(p.get("a")) if "c" in p else None), True
    if _on(host, "mimecast.com", "mimecastprotect.com"):
        return None, True
    if re.match(r"(?:www\.)?google\.[a-z.]{2,6}$", host) and path.rstrip("/") == "/url":
        p = _params(url)
        return _http_target(p.get("q") or p.get("url")), True
    if re.search(r"redirect|redir|click|track|/out\b|away|goto|/url\b|/l/|/r/|/ls/", path.lower()) or \
            path in ("/l.php", "/l"):
        p = _params(url)
        for k in ("url", "u", "redirect", "redirect_url", "redirect_uri", "target", "dest",
                  "destination", "to", "link"):
            t = _http_target(p.get(k))
            if t:
                return t, True
    return None, False


@dataclass
class Resolved:
    url: Optional[str]          # real destination, tracking removed; None = unusable
    host: str                   # domain to show (real one, else the wrapper's)
    unwrapped: bool = False


def resolve(url: str) -> Resolved:
    """Follow wrappers to the real destination and drop tracking parameters."""
    cur, wrapped, hint = url, False, domain_of(url)
    for _ in range(MAX_UNWRAP):
        nxt, recognised = _unwrap_once(cur)
        if not recognised:
            break
        if nxt is None:
            return Resolved(None, hint, wrapped)
        cur, wrapped = nxt, True
    else:
        # still a wrapper after MAX_UNWRAP levels
        if _unwrap_once(cur)[1]:
            return Resolved(None, domain_of(cur) or hint, wrapped)
    cur = _strip_tracking(cur)
    return Resolved(cur, domain_of(cur) or hint, wrapped)


# ── rendering a link ────────────────────────────────────────────────────────

@dataclass
class LinkChange:
    kind: str        # kept | unwrapped | shortened | marker | dropped
    original: str    # first 200 characters of what was in the mail
    result: str


_IMG_EXT = re.compile(r"(?i)\.(?:png|gif|jpe?g|webp|bmp|svg|ico)$")
_PIXEL = re.compile(r"(?i)(?:/|^)(?:pixel|beacon|track/open|tracking/open|wf/open|open\.(?:gif|php)|"
                    r"o\.gif|trk\.gif|spacer\.gif|1x1\.gif|e/o/|emimp|imp\?)")


def _is_image(url: str) -> bool:
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    return bool(_IMG_EXT.search(u.path) or _PIXEL.search(u.path + ("?" if u.query else "")))


def _render(url: str, changes: List[LinkChange]) -> Tuple[str, str]:
    """(kind, rendering) of one bare URL: the URL itself when short, else
    `domain/…`, or `[link: domain]` when it cannot be trusted."""
    r = resolve(url)
    if r.url is None:
        out = f"[link: {r.host}]" if r.host else "[link]"
        changes.append(LinkChange("marker", url[:200], out))
        return "marker", out
    if len(r.url) <= MAX_URL and not re.search(r"\s", r.url):
        kind = "unwrapped" if r.unwrapped else ("kept" if r.url == url else "shortened")
        changes.append(LinkChange(kind, url[:200], r.url))
        return "url", r.url
    out = f"{r.host}/…" if r.host else "…"
    changes.append(LinkChange("shortened", url[:200], out))
    return "short", out


# ── plain-text pass ─────────────────────────────────────────────────────────

# `[text](url)` (markdown) or `<url>` / bare url. No nested quantifiers: the
# link text excludes `[` and `]`, the URL is a run of non-space characters.
_LINK = re.compile(
    r"\[(?P<t>[^\[\]\n]{1,200})\]\((?P<mu>https?://[^\s()<>\"]+(?:\([^\s()]*\)[^\s()<>\"]*)*)\)"
    r"|(?P<a><)?(?P<u>https?://[^\s<>\"]+)(?P<z>>)?", re.I)
_TRAIL = ".,;:!?)]}'»”"


def _split_trail(u: str) -> Tuple[str, str]:
    i = len(u)
    while i > 0 and u[i - 1] in _TRAIL:
        if u[i - 1] == ")" and "(" in u[:i]:
            break
        i -= 1
    return u[:i], u[i:]


def _links(text: str, changes: List[LinkChange]) -> str:
    def sub(m: "re.Match[str]") -> str:
        if m.group("mu"):
            kind, out = _render(m.group("mu"), changes)
            label = m.group("t").strip()
            if kind == "url":
                return f"[{label}]({out})"
            dom = out[:-2] if kind == "short" and out.endswith("/…") else out.replace("[link: ", "").rstrip("]")
            return f"[{label} — {dom}]"
        raw = m.group("u")
        url, trail = _split_trail(raw)
        if _is_image(url):
            changes.append(LinkChange("dropped", url[:200], ""))
            return trail if not m.group("a") else ""
        kind, out = _render(url, changes)
        before = m.string[:m.start()]
        # after a word on the same line: `word (domain/…)` instead of the bare marker
        line_before = before.rsplit("\n", 1)[-1].rstrip()
        after_word = bool(line_before) and not line_before.endswith(("(", "<", "[", ":"))
        if kind == "short":
            out = f"({out})" if after_word else f"[link: {out[:-2]}]"
        elif kind == "url" and m.group("a") and m.group("z"):
            out = f"<{out}>"
        elif kind == "url" and m.group("a"):
            out = f"<{out}"
        return out + trail
    return _LINK.sub(sub, text)


_PLACEHOLDER = re.compile(r"(?i)\[(?:image|cid|inline image|immagine|logo)\s*[:\d][^\[\]\n]{0,300}\]|"
                          r"!\[[^\[\]\n]{0,200}\]\([^\s)]{0,2000}\)")
_BOLD = re.compile(r"(?<![\w*])\*(?=[^\s*])([^*\n]{1,200}?)(?<=[^\s*])\*(?![\w*])")
_EMPTY_BRACKETS = re.compile(r"[ \t]*(?:<>|\(\s*\)|\[\s*\])")

_FOOTER_SIGNAL = re.compile(
    r"(?i)unsubscribe|se d[ée]sabonner|d[ée]sabonnement|d[ée]sinscri|disiscri|annulla (?:l.)?iscrizione|"  # i18n:allow mailing-list footer match patterns in the languages of the mail, not text shown to a person
    r"cancella (?:la tua )?iscrizione|manage (?:your )?(?:email )?(?:preferences|subscription)|"
    r"view (?:this (?:email|message) )?in (?:your )?browser|voir (?:cet? )?(?:e-?mail|message) dans|"
    r"visualizza (?:questa )?(?:e-?mail|mail) nel browser|g[ée]rer (?:vos|mes) pr[ée]f[ée]rences")
_HAS_LINK = re.compile(r"https?://|\[link\b|/…\)|\[[^\]\n]{1,200} — [^\]\n]{1,100}\]")
FOOTER_NOTE = "[mailing-list footer removed]"


def _footer(text: str, changes: List[LinkChange]) -> str:
    paras = re.split(r"\n{2,}", text)
    # only the last paragraph (ignoring a signature-less empty tail)
    while paras and not paras[-1].strip():
        paras.pop()
    if not paras:
        return text
    last = paras[-1]
    if len(last) <= 700 and last.count("\n") <= 8 and _FOOTER_SIGNAL.search(last) and _HAS_LINK.search(last):
        changes.append(LinkChange("dropped", last[:200], FOOTER_NOTE))
        return "\n\n".join(paras[:-1] + [FOOTER_NOTE])
    return text


_ATTR_1 = re.compile(r"(?i)^(?:le|on|il|el|am|en)\b.{0,250}?\b(?:a [ée]crit|wrote|ha scritto|escribi[óo]|schrieb|scrisse)\s*:?\s*$")
_ATTR_2 = re.compile(r"(?i)^(?:a [ée]crit|wrote|ha scritto|escribi[óo]|schrieb)\s*:?\s*$")
_ATTR_START = re.compile(r"(?i)^(?:le|on|il|el|am|en)\b.{0,250}$")


def _quote_note(n: int) -> str:
    return f"[quoted text omitted: {n} lines]"


def collapse_quoted(text: str) -> str:
    """Fold `>` blocks (with their "On ... wrote:" line) into one note."""
    lines = text.split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith(">"):
            j = i
            while j < len(lines) and (lines[j].lstrip().startswith(">") or
                                      (not lines[j].strip() and j + 1 < len(lines)
                                       and lines[j + 1].lstrip().startswith(">"))):
                j += 1
            n = j - i
            attr = 0
            k = len(out)
            while k > 0 and not out[k - 1].strip():
                k -= 1
            if k and _ATTR_1.match(out[k - 1].strip()):
                attr = 1
            elif k > 1 and _ATTR_2.match(out[k - 1].strip()) and _ATTR_START.match(out[k - 2].strip()):
                attr = 2
            if attr or n >= 3:
                if attr:
                    del out[k - attr:]
                out.append(_quote_note(n + attr))
            else:
                out.extend(lines[i:j])
            i = j
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ").replace("\u200b", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text) if "\n" not in text else \
        "\n".join(re.sub(r"(?<=\S)[ \t]{2,}", " ", ln) for ln in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ── HTML ────────────────────────────────────────────────────────────────────

_BLOCK = {"p", "div", "tr", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote",
          "section", "article", "header", "footer", "hr", "pre"}
_SKIP = {"script", "style", "head", "title"}
_HTML_HINT = re.compile(r"</?(?:p|div|br|table|span|a|html|body|img)\b", re.I)


def looks_like_html(s: str) -> bool:
    return "<" in s and bool(_HTML_HINT.search(s))


class _Text(HTMLParser):
    def __init__(self, changes: List[LinkChange]) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.skip = 0
        self.href: Optional[str] = None
        self.buf: List[str] = []
        self.changes = changes

    def _put(self, s: str) -> None:
        (self.buf if self.href is not None else self.out).append(s)

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "br" or tag in _BLOCK:
            self._put("\n")
        elif tag == "li":
            self._put("\n- ")
        elif tag in ("td", "th"):
            self._put(" ")
        elif tag == "a" and self.href is None:
            self.href = dict(attrs).get("href") or ""
            self.buf = []
        # <img> and everything else: dropped (pixels, logos, spacers)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in _BLOCK:
            self._put("\n")
        elif tag == "a" and self.href is not None:
            href, label = self.href, " ".join("".join(self.buf).split())
            self.href, self.buf = None, []
            self.out.append(self._anchor(href.strip(), label))

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self._put(data)

    def _anchor(self, href: str, label: str) -> str:
        if re.match(r"(?i)mailto:", href):
            addr = href[7:].split("?", 1)[0]
            return label if (not addr or addr in label) else f"{label} ({addr})".strip()
        if not re.match(r"(?i)https?://", href):          # javascript:, #anchor, tel:, empty
            return label
        if re.match(r"(?i)https?://", label):             # the text is itself a URL: the text pass cleans it
            return label
        if _is_image(href):
            return label
        kind, out = _render(href, self.changes)
        if not label:
            return out if kind in ("url", "marker") else f"[link: {out[:-2]}]"
        norm = lambda s: re.sub(r"(?i)^(?:https?://)?(?:www\.)?", "", s).rstrip("/").lower()
        if kind == "url" and norm(label) == norm(out):
            return out
        if kind == "marker":
            return f"{label} {out}"
        return f"{label} ({out})"


def html_to_text(html: str, changes: Optional[List[LinkChange]] = None) -> str:
    p = _Text(changes if changes is not None else [])
    try:
        p.feed(html[:MAX_INPUT])
        p.close()
    except Exception:  # malformed markup: keep what was read
        pass
    if p.href is not None:
        p.out.append(" ".join("".join(p.buf).split()))
    return "".join(p.out)


# ── public API ──────────────────────────────────────────────────────────────

@dataclass
class CleanResult:
    text: str
    links: List[LinkChange] = field(default_factory=list)


def _clean(text: str, changes: List[LinkChange], collapse_quotes: bool, drop_footer: bool = True,
           bold: bool = True) -> str:
    text = text[:MAX_INPUT]
    text = _PLACEHOLDER.sub("", text)
    text = _links(text, changes)
    text = _EMPTY_BRACKETS.sub("", text)
    if bold:
        text = _BOLD.sub(r"\1", text)
    text = _tidy(text)
    if collapse_quotes:
        text = collapse_quoted(text)
    if drop_footer:
        text = _footer(text, changes)
    return _tidy(text)


def clean_mail_text_report(text: Optional[str], html: Optional[str] = None, *,
                           collapse_quotes: bool = False) -> CleanResult:
    """`clean_mail_text` plus the list of link changes (tests, debugging).
    When `html` is given it is used instead of `text` (it keeps link targets)."""
    changes: List[LinkChange] = []
    if html and html.strip():
        src = html_to_text(html, changes)
    else:
        src = text or ""
        if looks_like_html(src):
            src = html_to_text(src, changes)
    return CleanResult(_clean(src, changes, collapse_quotes), changes)


def clean_mail_text(text: Optional[str], html: Optional[str] = None, *, collapse_quotes: bool = False) -> str:
    """Readable text of a mail body. `html` (when given) wins over `text`."""
    return clean_mail_text_report(text, html, collapse_quotes=collapse_quotes).text


def clean_links(text: str) -> str:
    """Only the link work (unwrap, trackers, long URLs, pixels), for text that
    is not a mail body: no footer, bold or quote handling."""
    return _clean(text, [], False, drop_footer=False, bold=False)


def body_text(body: str, *, raw: bool = False, collapse_quotes: bool = False) -> str:
    """The text of a `himalaya.Message.body` for a person or a model. `raw` or
    `MAIL_TEXT_CLEAN=off` keeps the legacy conversion (see `himalaya.html_to_text`)."""
    from . import himalaya
    if raw or not enabled():
        return re.sub(r"\n{3,}", "\n\n", himalaya.html_to_text(body or "")).strip()
    return clean_mail_text(body or "", collapse_quotes=collapse_quotes)
