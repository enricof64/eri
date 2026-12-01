# SPDX-License-Identifier: AGPL-3.0-only
"""Stack Overflow / Stack Exchange pages from a Kiwix (sotoki) ZIM -> index units."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from bs4 import BeautifulSoup

from .licence import so_licence
from .textconv import node_to_text, truncate_keep_code

# Language -> tags (a tag matches a base exactly or as `<base>-...`).
TAG_BASES: dict[str, tuple[str, ...]] = {
    "kotlin": ("kotlin", "jetpack-compose", "android-jetpack-compose", "compose-multiplatform", "kotlinx.coroutines"),
    "swift": ("swift", "swift2", "swift3", "swift4", "swift5", "swiftui"),
    "python": ("python", "python-3.x", "pytest"),
    "typescript": ("typescript", "tsconfig"),
    "sql": ("sql", "postgresql", "sqlite", "mysql", "mariadb"),
    "docker": ("docker", "docker-compose", "dockerfile"),
    "git": ("git",),
    "bash": ("bash", "shell", "zsh"),
    "gradle": ("gradle", "build.gradle"),
    "ktor": ("ktor",),
}
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_DATE = re.compile(r"([A-Z][a-z]{2})[a-z]* (\d{1,2})(?:,)? (?:'(\d\d)|(\d{4}))")


def tag_language(tag: str) -> Optional[str]:
    for lang, bases in TAG_BASES.items():
        for b in bases:
            if tag == b or tag.startswith(b + "-"):
                return lang
    return None


def parse_date(s: str) -> Optional[date]:
    m = _DATE.search(s or "")
    if not m or m.group(1) not in _MONTHS:
        iso = re.search(r"(\d{4})-(\d\d)-(\d\d)", s or "")
        return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))) if iso else None
    year = int(m.group(4)) if m.group(4) else 2000 + int(m.group(3))
    try:
        return date(year, _MONTHS[m.group(1)], int(m.group(2)))
    except ValueError:
        return None


@dataclass
class Post:
    id: str
    score: int
    text: str
    author: str
    posted: Optional[date]
    accepted: bool = False


@dataclass
class SoPage:
    qid: str
    title: str
    tags: list[str]
    question: Post
    answers: list[Post] = field(default_factory=list)
    duplicate: bool = False

    @property
    def languages(self) -> set[str]:
        return {l for l in (tag_language(t) for t in self.tags) if l}

    def best_answer(self) -> Optional[Post]:
        if not self.answers:
            return None
        acc = [a for a in self.answers if a.accepted]
        return acc[0] if acc else max(self.answers, key=lambda a: a.score)

    def passes(self, min_score: int = 5) -> bool:
        """Accepted answer OR an answer with score >= min_score; not a duplicate."""
        if self.duplicate or not self.answers:
            return False
        return any(a.accepted or a.score >= min_score for a in self.answers)


def _author(post_el) -> str:
    cards = post_el.select(".post-signature.owner .s-user-card--link") or post_el.select(".s-user-card--link")
    if cards:
        return cards[-1].get_text(strip=True)
    n = post_el.select_one('[itemprop="name"]')
    return n.get_text(strip=True) if n else ""


def _post(el, pid: str, accepted: bool = False) -> Post:
    body = el.select_one(".js-post-body") or el.select_one('[itemprop="text"]') or el
    t = el.select_one(".s-user-card--time")
    posted = parse_date((t.get("datetime") or t.get_text()) if t else "")
    try:
        score = int(el.get("data-score", "0"))
    except ValueError:
        score = 0
    return Post(pid, score, node_to_text(body), _author(el), posted, accepted)


def parse_so_page(html: str | bytes, path: str = "") -> Optional[SoPage]:
    """Parse one sotoki question page; None if it is not a question page."""
    soup = BeautifulSoup(html, "lxml")
    q = soup.select_one("#question") or soup.select_one(".question")
    if q is None:
        return None
    qid = q.get("data-questionid") or (re.search(r"questions/(\d+)", path) or [None, ""])[1]
    title = ""
    if soup.title:
        title = re.sub(r"\s+-\s+(Newest Questions\s+-\s+)?[^-]+$", "", soup.title.get_text(strip=True))
    h1 = soup.select_one("h1")
    if h1 and h1.get_text(strip=True):
        title = h1.get_text(" ", strip=True)
    tags = [a.get_text(strip=True) for a in q.select('a[rel="tag"]')]
    dup = bool(soup.find(string=re.compile(r"^\s*(Possible duplicate|Closed as duplicate|This question already has)", re.I)))
    page = SoPage(qid, title, tags, _post(q, qid), duplicate=dup)
    for a in soup.select("div.answer"):
        aid = a.get("data-answerid") or (a.get("id") or "").replace("answer-", "")
        classes = a.get("class") or []
        page.answers.append(_post(a, aid, accepted="accepted-answer" in classes or a.get("itemprop") == "acceptedAnswer"))
    return page


Q_CUT = 500
A_CUT = 1500
HOT_SCORE = 10


def page_to_unit(page: SoPage, site: str = "so") -> Optional[dict]:
    """The unit the model reads: title + question (500) + best answer (1500) [+ a 2nd answer if score>=20]."""
    best = page.best_answer()
    if best is None:
        return None
    body = [f"Q: {page.title}", truncate_keep_code(page.question.text, Q_CUT), "",
            f"A (accepted, +{best.score}):" if best.accepted else f"A (+{best.score}):",
            truncate_keep_code(best.text, A_CUT)]
    second = [a for a in page.answers if a is not best and a.score >= 20]
    if second:
        s = max(second, key=lambda a: a.score)
        body += ["", f"A2 (+{s.score}):", truncate_keep_code(s.text, A_CUT)]
    posted = best.posted or page.question.posted
    return {
        "doc": f"{site}:{page.qid}", "title": page.title, "kind": "qa", "text": "\n".join(body).strip(),
        "tags": " ".join(page.tags), "score": best.score, "accepted": 1 if best.accepted else 0,
        "year": posted.year if posted else None, "licence": so_licence(posted),
        "author": best.author or f"post {best.id}", "url_path": f"questions/{page.qid}",
        "hot": 1 if best.accepted and best.score >= HOT_SCORE else 0, "answer_id": best.id,
    }
