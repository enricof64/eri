# SPDX-License-Identifier: MPL-2.0
"""Optional Reddit reader backed by the Arctic Shift public archive (SPEC §930).

Off by default (`REDDIT_ARCHIVE=off`). When on, a Reddit thread URL is read from an
UNOFFICIAL ARCHIVE of Reddit instead of from Reddit, because Reddit blocks every
browser-grade reader. Enabling it sends the post id being read to a third-party
service. No OAuth, no cookies, no logged-in session, no evasion of Reddit's blocks:
only plain GETs to the archive's documented read API.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any, Sequence
from urllib.parse import urlsplit

import httpx

from . import http
from .config import settings

DEFAULT_URL = "https://arctic-shift.photon-reddit.com"
USER_AGENT = "eri-brain-assist/1.0 (Reddit archive reader; +https://github.com/enricof64/eri)"
COMMENT_LIMIT = 500          # comments asked of /api/comments/tree (the archive collapses the rest)
POST_FIELDS = "id,title,subreddit,author,created_utc,score,selftext,num_comments,retrieved_on,over_18"
RETRY_WAIT_MAX = 10.0        # never wait longer than this for a rate-limit reset
REMOVED = {"[deleted]", "[removed]", ""}

_ID = r"([a-z0-9]{2,10})"
_COMMENTS_PATH = re.compile(rf"(?:^|/)comments/{_ID}(?:/|$)", re.IGNORECASE)
_HOSTS = ("reddit.com", "old.reddit.com", "www.reddit.com", "np.reddit.com", "new.reddit.com",
          "m.reddit.com", "i.reddit.com")

_sleep = asyncio.sleep
_sems: dict[int, asyncio.Semaphore] = {}


def _sem() -> asyncio.Semaphore:
    """At most 2 archive requests in flight per process (polite client)."""
    loop = id(asyncio.get_running_loop())
    if loop not in _sems:
        _sems.clear()
        _sems[loop] = asyncio.Semaphore(2)
    return _sems[loop]


def post_id(url: str) -> str:
    """The post id of a Reddit thread URL, or "" when it is not one.

    Handles reddit.com and its old/www/np/new/m variants (`/comments/<id>/...`, also
    under `/r/<sub>/`) and `redd.it/<id>`. Never calls the network: the short
    `/r/<sub>/s/<code>` links need a lookup and are not supported."""
    try:
        u = urlsplit(url)
    except ValueError:
        return ""
    if u.scheme not in ("http", "https"):
        return ""
    host = (u.hostname or "").lower()
    if host in ("redd.it", "www.redd.it"):
        m = re.fullmatch(rf"/{_ID}/?", u.path, re.IGNORECASE)
        return m.group(1).lower() if m else ""
    if host not in _HOSTS:
        return ""
    m = _COMMENTS_PATH.search(u.path)
    return m.group(1).lower() if m else ""


def enabled() -> bool:
    return settings().reddit_archive == "arctic_shift"


def _base() -> str:
    return (settings().arctic_shift_url or DEFAULT_URL).rstrip("/")


async def _get(name: str, path: str, params: dict, tries: int = 2) -> tuple[Any, str]:
    """GET one archive endpoint. Returns (json, why); one retry on transient errors."""
    client = http.client()
    for attempt in range(tries):
        try:
            async with _sem():
                r = await client.get(f"{_base()}{path}", params=params, timeout=30,
                                     headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            transient = r.status_code in (408, 429, 500, 502, 503, 504) or (
                r.status_code == 422 and "imeout" in r.text[:200])   # the archive reports "Timeout" as 422
            if transient:
                wait = 2.0 * (attempt + 1)
                if r.status_code == 429:
                    try:
                        wait = float(r.headers.get("x-ratelimit-reset", wait))
                    except ValueError:
                        pass
                    if wait > RETRY_WAIT_MAX:
                        return None, f"{name}_429"
                if attempt < tries - 1:
                    await _sleep(wait)
                    continue
                return None, f"{name}_{r.status_code}"
            if r.status_code >= 400:
                return None, f"{name}_{r.status_code}"
            return r.json(), ""
        except httpx.TimeoutException:
            if attempt < tries - 1:
                await _sleep(2.0 * (attempt + 1))
                continue
            return None, f"{name}_timeout"
        except (httpx.HTTPError, ValueError, TypeError) as e:
            return None, f"{name}_{type(e).__name__}"
    return None, f"{name}_error"


def _rows(payload: Any) -> list:
    d = payload.get("data") if isinstance(payload, dict) else payload
    return d if isinstance(d, list) else []


def _node(item: Any) -> dict | None:
    """A comment record, whether bare or wrapped Reddit-style as {"kind", "data"}."""
    if not isinstance(item, dict):
        return None
    if item.get("kind") == "more":
        return None
    inner = item.get("data")
    return inner if isinstance(inner, dict) and "kind" in item else item


def _children(c: dict) -> list:
    r = c.get("replies")
    if isinstance(r, dict):                       # Reddit style {"data": {"children": [...]}} or {"data": [...]}
        r = r.get("data", r)
        r = r.get("children") if isinstance(r, dict) else r
    return r if isinstance(r, list) else []


def _flatten(rows: list) -> list[tuple[int, dict]]:
    """Comments in tree order as (depth, comment). Uses nested `replies` when present,
    otherwise rebuilds the tree from `parent_id` on a flat list."""
    nodes = [n for n in (_node(x) for x in rows) if n]
    out: list[tuple[int, dict]] = []
    if any(_children(n) for n in nodes) or not any(n.get("parent_id") for n in nodes):
        def nested(items: list, depth: int) -> None:
            for x in items:
                n = _node(x)
                if n:
                    out.append((depth, n))
                    nested(_children(n), depth + 1)
        nested(rows, 0)
        return out
    ids = {str(n.get("id")) for n in nodes}
    by_parent: dict[str, list[dict]] = {}
    for n in nodes:
        p = str(n.get("parent_id") or "").split("_", 1)[-1]
        by_parent.setdefault(p if p in ids else "", []).append(n)

    def walk(key: str, d: int, seen: frozenset) -> None:
        for n in by_parent.get(key, []):
            nid = str(n.get("id"))
            if nid not in seen:
                out.append((d, n))
                walk(nid, d + 1, seen | {nid})
    walk("", 0, frozenset())
    return out


def _day(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError, OverflowError):
        return "?"


def _line(s: Any) -> str:
    return " ".join(str(s or "").split())


def render(post: dict, comments: list, comments_failed: bool = False) -> str:
    """Compact markdown of one thread, labelled as an unofficial archive snapshot."""
    pid = str(post.get("id") or "")
    out = [
        "> UNOFFICIAL ARCHIVE SNAPSHOT (Arctic Shift), not Reddit itself. Captured"
        f" {_day(post.get('retrieved_on'))}: scores and comment counts may be stale,"
        " and recent comments or edits may be missing.",
        f"# {_line(post.get('title'))}",
        f"r/{post.get('subreddit') or '?'} · u/{post.get('author') or '[deleted]'} · "
        f"{_day(post.get('created_utc'))} · score {post.get('score', '?')}"
        + (f" · {post['num_comments']} comments (live count)" if post.get("num_comments") is not None else "")
        + (f" · post {pid}" if pid else ""),
    ]
    self_text = str(post.get("selftext") or "").strip()
    if self_text and self_text not in REMOVED:
        out += ["", self_text]
    lines = []
    for depth, c in _flatten(comments):
        body = str(c.get("body") or "").strip()
        if body in REMOVED:
            continue
        lines.append(f"{'  ' * min(depth, 8)}- u/{c.get('author') or '[deleted]'} "
                     f"(score {c.get('score', '?')}): {_line(body)}")
    if lines:
        out += ["", "## Comments", *lines]
    elif comments_failed:
        out += ["", "> Comments could not be retrieved: the archive did not answer in time."
                " Only the post is shown; do not infer anything about the discussion."]
    return "\n".join(out)


async def read_reddit(url: str, limit: int, terms: Sequence[str] = ()) -> tuple[str, str]:
    """Reader link for Reddit threads. Returns (text, why); `why` is "" on success,
    "" with empty text when the add-on is off or the URL is not a thread (no network call)."""
    from .research_read import relevant_sections
    if not enabled():
        return "", ""
    pid = post_id(url)
    if not pid:
        return "", ""
    name = "reddit_archive"
    data, why = await _get(name, "/api/posts/ids", {"ids": pid, "fields": POST_FIELDS})
    if why:
        return "", why
    posts = _rows(data)
    if not posts or not isinstance(posts[0], dict) or not posts[0].get("title"):
        return "", f"{name}_not_found"
    tree, why = await _get(name, "/api/comments/tree", {"link_id": f"t3_{pid}", "limit": COMMENT_LIMIT})
    comments = [] if why else _rows(tree)       # the post alone is still worth returning
    text = render(posts[0], comments, comments_failed=bool(why))
    if str(posts[0].get("selftext") or "").strip() in REMOVED and "## Comments" not in text:
        return "", f"{name}_empty"
    return relevant_sections(text, terms, limit), ""
