# SPDX-License-Identifier: MPL-2.0
"""Server-side neutralisation of what a sender can use to make a message read as something else.

One place, applied in the READ path (`service.env_json` / `_msg_json` / `body_of`), so web, Android, iOS and the agents
all get the same text. The RAW value stays where it is needed to send or to thread (the stored envelope, `message_id`,
the address that a reply goes to): only what is DISPLAYED is rewritten.

* `neutralise(s)` removes the bidirectional controls (U+202A-202E, U+2066-2069, U+200E/F, U+061C), zero-width and
  other invisible formatting characters (every `Cf`, the Unicode «tag» block, the soft hyphen, the word joiner,
  the BOM) and the C0/C1 controls except tab and newline. A right-to-left override in a subject («evil» that reads
  «live») or a zero-width space inside a name no longer survive.
* `domain_view(addr)` gives the sender's domain in the two forms and a verdict: `domain` (ASCII, punycode when the
  name is internationalised), `display_domain` (what to show; the Unicode form only when it is NOT suspicious, else
  the ASCII one so a look-alike is visible as `xn--...`) and `suspicious_domain` (true for a label that mixes
  scripts, one made only of letters that a Latin letter can imitate, a malformed `xn--` label, or an invisible
  character inside the name).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# characters that are not `Cf` but are invisible or reorder text, plus the Unicode tag block
_EXTRA = re.compile("[\u061c\u180e\u2800\u3164\uffa0\U000e0000-\U000e007f]")


def neutralise(s: Any, *, keep_newlines: bool = True) -> str:
    """The text without bidi controls, zero-width/invisible formatting and control characters."""
    if not isinstance(s, str) or not s:
        return s if isinstance(s, str) else ""
    ctrl = _CTRL if keep_newlines else re.compile(r"[\x00-\x1f\x7f-\x9f]")
    s = ctrl.sub("", s) if keep_newlines else ctrl.sub(" ", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cf")
    return _EXTRA.sub("", s)


def neutralise_all(xs: Any) -> List[str]:
    return [neutralise(x, keep_newlines=False) for x in (xs or [])]


# the scripts a look-alike mixes with Latin
def _script(ch: str) -> str:
    if ch.isascii():
        return "LATIN" if ch.isalpha() else "COMMON"
    try:
        return unicodedata.name(ch).split(" ")[0]
    except ValueError:
        return "UNKNOWN"


# Cyrillic / Greek / Armenian letters that look like a Latin one (a subset of the Unicode confusables table)
_LOOKALIKE = frozenset("аеорсухѕіјһԁԛԝѵазкмнтвьаΑΒΕΖΗΙΚΜΝΟΡΤΥΧαιοντυ"
                       "ԱՍՕօսհոցզӏӀ")


_EAST_ASIAN = {"CJK", "HIRAGANA", "KATAKANA", "HANGUL", "BOPOMOFO"}


def _label_suspicious(label: str) -> bool:
    if label.startswith("xn--"):
        try:
            label = label.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - a malformed punycode label is itself the signal
            return True
    if label.isascii():
        return False
    scripts = {_script(c) for c in label if c.isalpha()}
    if scripts <= _EAST_ASIAN:                       # Japanese, Korean, Chinese words legitimately mix their own scripts
        scripts = set()
    if len(scripts) > 1:
        return True
    letters = [c for c in label if c.isalpha()]
    # a whole-script label made only of letters a Latin one can imitate (`аррӏе`): a real Cyrillic word has others
    return bool(letters) and all(c.lower() in _LOOKALIKE for c in letters)


def domain_view(addr: str) -> Dict[str, Any]:
    """`{domain, display_domain, suspicious_domain}` of an address (or a bare domain); empty when there is none."""
    raw = (addr or "").strip()
    host = raw.rsplit("@", 1)[-1].strip().strip("<>").lower() if "@" in raw or "." in raw else ""
    if not host:
        return {"domain": "", "display_domain": "", "suspicious_domain": False}
    hidden = neutralise(host) != host or any(ch.isspace() for ch in host)
    host = neutralise(host).strip()
    labels = host.split(".")
    try:
        ascii_host = host.encode("idna").decode("ascii") if not host.isascii() else host
    except Exception:  # noqa: BLE001
        ascii_host = host.encode("ascii", "backslashreplace").decode("ascii")
        hidden = True
    sus = hidden or any(_label_suspicious(lb) for lb in labels) or any(_label_suspicious(lb) for lb in ascii_host.split("."))
    if ascii_host.isascii() and not any(lb.startswith("xn--") for lb in ascii_host.split(".")):
        shown = ascii_host
    else:
        try:
            uni = ascii_host.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001
            uni = ascii_host
        shown = ascii_host if sus else uni
    return {"domain": ascii_host, "display_domain": shown, "suspicious_domain": bool(sus)}


def sender(frm: Dict[str, Any], *, domain: bool = True) -> Dict[str, Any]:
    """`{name, addr}` as stored -> the displayed sender (+ the domain verdict unless `domain` is off)."""
    out = {"name": neutralise((frm or {}).get("name", ""), keep_newlines=False),
           "addr": neutralise((frm or {}).get("addr", ""), keep_newlines=False)}
    return {**out, **domain_view(out["addr"])} if domain else out


def annotate(payload: Any) -> Any:
    """Add `domain` / `display_domain` / `suspicious_domain` to every sender of a response (a list, a thread, a search
    page), whatever built the row. Done on the way OUT, not in the store: the store's rows are the shape the golden
    oracle (`shared/mail-golden`) pins for the Rust core."""
    if isinstance(payload, dict):
        f = payload.get("from")
        if isinstance(f, dict) and "addr" in f and "suspicious_domain" not in f:
            f.update(domain_view(str(f.get("addr") or "")))
        for v in payload.values():
            if isinstance(v, (dict, list)):
                annotate(v)
    elif isinstance(payload, list):
        for v in payload:
            if isinstance(v, (dict, list)):
                annotate(v)
    return payload


def row(d: Dict[str, Any]) -> Dict[str, Any]:
    """A list/thread/search row built from the store, neutralised in place (the offline twin of `service.env_json`)."""
    for k in ("subject", "snippet"):
        if k in d:
            d[k] = neutralise(d[k], keep_newlines=False)
    if isinstance(d.get("from"), dict):
        d["from"] = sender(d["from"], domain=False)
    for k in ("to", "cc", "participants"):
        if k in d:
            d[k] = neutralise_all(d[k])
    if isinstance(d.get("attachments"), list):
        d["attachments"] = [{**a, "name": neutralise(a.get("name", ""), keep_newlines=False)} for a in d["attachments"]]
    if isinstance(d.get("match"), dict):
        d["match"] = row(d["match"])
    return d
