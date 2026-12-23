# SPDX-License-Identifier: MPL-2.0
"""Style learning from the person's own sent mail: opt-in, local, deterministic, never leaves the server.

No model reads the sent mail here. A small profile is COUNTED from it: usual greetings and sign-offs, typical length, formality, emoji use.
The profile (a handful of short phrases and numbers, sealed in the vault) is what a drafting prompt may carry, and only for a LOCAL model:
a cloud call never gets it. `learn` does nothing unless the mailbox setting `style_learning` is on; `forget` removes it.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional

from . import core, port, vault

KIND = "style"
_GREET = re.compile(r"^\s*((?:hi|hello|hey|dear|good (?:morning|afternoon|evening)|ciao|buongiorno|buonasera|salve|caro|cara|bonjour|salut|coucou|cher|chère)\b[^\n,!.]{0,30})", re.I)  # i18n:allow greeting words to recognise in mail, not text shown to anyone
_SIGN = re.compile(r"(?:^|\n)\s*((?:best|regards|kind regards|best regards|thanks|thank you|cheers|ciao|a presto|grazie|cordiali saluti|saluti|cordialement|bien à vous|à bientôt|merci)\b[^\n]{0,24})\s*(?:\n|$)", re.I)  # i18n:allow sign-off words to recognise in mail, not text shown to anyone
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
_FORMAL = re.compile(r"\b(dear|sincerely|regards|cordiali|distinti|egregio|gentile|cordialement|madame|monsieur|veuillez)\b", re.I)
_CASUAL = re.compile(r"\b(hey|ciao|cheers|thanks!|salut|coucou|lol)\b", re.I)


def build(texts: List[str]) -> Optional[Dict[str, Any]]:
    texts = [t for t in (core.clean(x, 4000) for x in texts) if len(t.split()) >= 4]
    if len(texts) < 5:
        return None
    greet, sign = Counter(), Counter()
    words, emoji, formal, casual = [], 0, 0, 0
    for t in texts:
        m = _GREET.match(t)
        if m:
            greet[m.group(1).strip().lower()] += 1
        for s in _SIGN.findall(t[-240:]):
            sign[s.strip().lower()] += 1
        words.append(len(t.split()))
        emoji += bool(_EMOJI.search(t))
        formal += len(_FORMAL.findall(t))
        casual += len(_CASUAL.findall(t))
    words.sort()
    top = lambda c: [k for k, n in c.most_common(2) if n >= max(2, len(texts) // 6)]
    return {"greetings": top(greet), "signoffs": top(sign), "median_words": words[len(words) // 2], "uses_emoji": emoji > len(texts) // 5,
            "register": "formal" if formal > casual * 2 else ("casual" if casual > formal * 2 else "neutral"), "samples": len(texts)}


async def learn(uid: str, box: Any, *, limit: int = 60) -> Dict[str, Any]:
    pr = vault.prefs(uid, box.id)
    if not pr["enabled"] or not pr["style_learning"]:
        return {"state": "off"}
    if not vault.available():
        return {"state": "unavailable", "reason": "no key file: nothing is kept"}
    prof = build(await port.core().sample_sent(box, max(5, min(200, limit))))
    if prof is None:
        return {"state": "too_little", "reason": "not enough sent mail to learn from"}
    vault.put(uid, box.id, KIND, "profile", prof, ttl_s=365 * 86400)
    return {"state": "learned", "profile": prof}


def get(uid: str, box: Any) -> Optional[Dict[str, Any]]:
    """The profile, only when the setting is on."""
    pr = vault.prefs(uid, box.id)
    return vault.get(uid, box.id, KIND, "profile") if pr["enabled"] and pr["style_learning"] else None


def forget(uid: str, box: Any) -> int:
    return vault.drop(uid, box.id, KIND)


def as_prompt(p: Dict[str, Any]) -> str:
    bits = [f"usual length about {p['median_words']} words", f"register {p['register']}"]
    if p.get("greetings"):
        bits.append("often opens with " + " / ".join(f"“{g}”" for g in p["greetings"]))
    if p.get("signoffs"):
        bits.append("often closes with " + " / ".join(f"“{g}”" for g in p["signoffs"]))
    bits.append("uses emoji" if p.get("uses_emoji") else "no emoji")
    return "The owner's usual style (mimic lightly, never copy a sentence): " + "; ".join(bits) + "."
