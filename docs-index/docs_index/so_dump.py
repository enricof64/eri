# SPDX-License-Identifier: AGPL-3.0-only
"""Stack Overflow from the official Stack Exchange data dump (Posts.xml, Users.xml) -> index units (SPEC 781).

Why the dump as well as the Kiwix ZIM: the dump carries what the rendered pages hide or mangle (exact tags and versions, the
accepted-answer link, scores and dates as data, closed state, owner ids), and it streams without a browser-shaped HTML layer.
The dump is CC BY-SA: 4.0 for posts from 2018-05-02, 3.0 before (the Stack Exchange rule, applied per post by its date, so a
2012 answer is `copy: no`). Author, link, licence and date travel with every unit and end in the `Sources:` footer.

Streaming, resumable, low memory (about 1.5 GB for the whole perimeter, less with `langs`):
  pass 1  Posts.xml  tags -> perimeter, per question the best answer (accepted first, then score) and a 2nd one at >= 20
  pass 2  Posts.xml  HTML -> text for the selected questions and answers only, into a staging SQLite (code kept as it is)
  pass 3  Users.xml  display names of the owners that are needed
  emit    staging -> units, deduplicated on the normalised title (the best answer score wins), in question-id order
A phase marker in the staging DB makes a restart skip finished phases; an interrupted phase restarts from its beginning.
The raw dump (tens of GB) stays where it is (read only); only the staging (a few GB) and the index are written, never on a FUSE share.
"""
from __future__ import annotations

import gzip
import hashlib
import html
import os
import re
import shutil
import sqlite3
import subprocess
import time
from datetime import date
from pathlib import Path
from typing import BinaryIO, Callable, Iterator, Optional

from bs4 import BeautifulSoup

from .guards import refuse_fuse
from .so import Post, SoPage, page_to_unit, parse_date
from .textconv import node_to_text

ATTR = re.compile(r'(\w+)="([^"]*)"')
SEVEN = ("7zz", "7z", "7za", "7zr")

# Tag perimeter: a tag matches a base exactly or as `<base>-...`. The first block is the decided perimeter of the first index.
PERIMETER: dict[str, tuple[str, ...]] = {
    "python": ("python", "python-3.x", "pytest", "python-asyncio"),
    "javascript": ("javascript", "node.js", "reactjs"),
    "typescript": ("typescript", "tsconfig"),
    "kotlin": ("kotlin", "jetpack-compose", "android-jetpack-compose", "compose-multiplatform", "kotlinx.coroutines"),
    "swift": ("swift", "swift2", "swift3", "swift4", "swift5", "swiftui"),
    "rust": ("rust", "cargo"),
    "go": ("go", "golang"),
    "bash": ("bash", "shell", "zsh"),
    "sql": ("sql", "postgresql", "sqlite", "mysql", "mariadb"),
    "docker": ("docker", "docker-compose", "dockerfile"),
    "git": ("git",),
    "android": ("android", "android-studio", "android-gradle-plugin"),
    "ios": ("ios", "xcode"),
    "linux": ("linux",),
    "gradle": ("gradle", "build.gradle"),
    "ktor": ("ktor",),
}
_VERSION = re.compile(r"[-.](\d+(?:\.\d+|\.x)*)$")


def tag_lang(tag: str, langs: Optional[set[str]] = None) -> Optional[str]:
    for lang, bases in PERIMETER.items():
        if langs and lang not in langs:
            continue
        for b in bases:
            if tag == b or tag.startswith(b + "-"):
                return lang
    return None


def parse_tags(raw: str) -> list[str]:
    """Tags of a row: the dump since 2020 writes `|a|b-c|`, older dumps and the ZIM write `<a><b-c>` (maybe HTML-escaped)."""
    return [t for t in html.unescape(raw).replace("><", " ").replace("|", " ").strip("<> ").split() if t]


def versions_of(tags: list[str]) -> list[str]:
    """Software versions named by the tags (`python-3.x`, `java-8`, `kotlin-1.9`...)."""
    out = []
    for t in tags:
        m = _VERSION.search(t)
        if m and not t.startswith(("utf", "sha", "x86", "win", "ios", "web")):
            out.append(f"{t[:m.start()]} {m.group(1)}")
    return out


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def row(line: bytes | str) -> Optional[dict]:
    s = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
    if not s.lstrip().startswith("<row "):
        return None
    return dict(ATTR.findall(s))


def open_dump(path: str | Path, member: str = "Posts.xml") -> tuple[BinaryIO, Optional[subprocess.Popen]]:
    """A binary stream of the XML: a `.7z` through the 7-zip CLI (stdout, nothing is extracted to disk), `.gz`, or a plain file."""
    p = str(path)
    if p.endswith(".7z"):
        exe = next((e for e in SEVEN if shutil.which(e)), None)
        if not exe:
            raise RuntimeError("a .7z dump needs the 7-zip CLI (7zz / 7z): install it, or pass the extracted Posts.xml")
        proc = subprocess.Popen([exe, "x", "-so", "-bd", p, member], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return proc.stdout, proc          # type: ignore[return-value]
    if p.endswith(".gz"):
        return gzip.open(p, "rb"), None
    return open(p, "rb"), None


def lines(path: str | Path, member: str) -> Iterator[bytes]:
    f, proc = open_dump(path, member)
    try:
        yield from f
    finally:
        f.close()
        if proc:
            proc.wait()


def html_to_text(body: str) -> str:
    soup = BeautifulSoup(html.unescape(body), "lxml")
    return node_to_text(soup.body or soup)


class SoDump:
    """One dump, one staging folder. `prepare()` runs the missing phases; `units()` yields (cursor, units) in question-id order."""

    def __init__(self, posts: str, users: Optional[str], staging: str, *, langs: Optional[set[str]] = None,
                 min_score: int = 5, tier: str = "full", site: str = "so", all_tags: bool = False,
                 progress: Callable[[str], None] = lambda s: None):
        self.posts, self.users, self.langs = posts, users, langs
        self.min_score, self.tier, self.log = min_score, tier, progress
        self.site, self.all_tags = site, all_tags      # another Stack Exchange site: `se-<name>`, every question qualifies
        refuse_fuse(staging)
        Path(staging).mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(Path(staging) / "so-dump-staging.sqlite")
        self.db.execute("PRAGMA journal_mode=OFF"); self.db.execute("PRAGMA synchronous=OFF")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
          CREATE TABLE IF NOT EXISTS sel(qid INTEGER PRIMARY KEY, best INTEGER, second INTEGER, hot INTEGER, bacc INTEGER);
          CREATE TABLE IF NOT EXISTS q(qid INTEGER PRIMARY KEY, title TEXT, tags TEXT, date TEXT, score INTEGER, owner INTEGER, oname TEXT, body TEXT, thash TEXT);
          CREATE TABLE IF NOT EXISTS a(aid INTEGER PRIMARY KEY, qid INTEGER, date TEXT, score INTEGER, owner INTEGER, oname TEXT, body TEXT, accepted INTEGER);
          CREATE TABLE IF NOT EXISTS names(id INTEGER PRIMARY KEY, name TEXT);""")

    # ---------------------------------------------------------------------------------- phases
    def done(self, phase: str) -> bool:
        return self.db.execute("SELECT 1 FROM meta WHERE k=?", (f"done:{phase}",)).fetchone() is not None

    def mark(self, phase: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (f"done:{phase}", time.strftime("%F %T")))
        self.db.commit()

    def pass1(self) -> None:
        qs: dict[int, list[int]] = {}            # qid -> [accepted_id, best_aid, best_score, best_is_accepted, second_aid, second_score]
        n = 0
        for ln in lines(self.posts, "Posts.xml"):
            if b'PostTypeId="1"' in ln:
                if b"ClosedDate=" in ln or (b'Tags="' not in ln and not self.all_tags):
                    continue
                r = row(ln)
                if not r or not (self.all_tags or any(tag_lang(t, self.langs) for t in parse_tags(r.get("Tags", "")))):
                    continue
                qs[int(r["Id"])] = [int(r.get("AcceptedAnswerId") or 0), 0, -10**9, 0, 0, -10**9]
            elif b'PostTypeId="2"' in ln:
                m = re.search(rb'ParentId="(\d+)"', ln)
                if not m or int(m.group(1)) not in qs:
                    continue
                r = row(ln)
                q = qs[int(m.group(1))]
                aid, sc = int(r["Id"]), int(r.get("Score") or 0)
                acc = aid == q[0]
                if acc or (not q[3] and sc > q[2]):
                    if q[1] and q[2] >= 20 and not q[3]:        # the old best becomes the second answer
                        q[4], q[5] = q[1], q[2]
                    if acc:
                        q[1], q[2], q[3] = aid, sc, 1
                    else:
                        q[1], q[2] = aid, sc
                elif sc > q[5]:
                    q[4], q[5] = aid, sc
            n += 1
            if n % 5_000_000 == 0:
                self.log(f"pass 1: {n // 1_000_000} M rows, {len(qs)} candidate questions")
        hot_min = 10
        rows = []
        for qid, (acc_id, best, bsc, bacc, second, ssc) in qs.items():
            if not best or not (bacc or bsc >= self.min_score):
                continue
            hot = 1 if bacc and bsc >= hot_min else 0
            if self.tier == "hot" and not hot:
                continue
            rows.append((qid, best, second if ssc >= 20 and second != best else 0, hot, bacc))
        self.db.executemany("INSERT OR REPLACE INTO sel VALUES(?,?,?,?,?)", rows)
        self.mark("pass1")
        self.log(f"pass 1 done: {len(rows)} selected of {len(qs)} candidates")

    def pass2(self) -> None:
        sel = {qid: (b, s) for qid, b, s, _h, _a in self.db.execute("SELECT * FROM sel")}
        wanted_a = {}
        for qid, (b, s) in sel.items():
            wanted_a[b] = qid
            if s:
                wanted_a[s] = qid
        qb, ab, n = [], [], 0
        accepted_of: dict[int, int] = {}
        for ln in lines(self.posts, "Posts.xml"):
            kind = 1 if b'PostTypeId="1"' in ln else 2 if b'PostTypeId="2"' in ln else 0
            if not kind:
                continue
            m = re.search(rb'Id="(\d+)"', ln)
            pid = int(m.group(1))
            if kind == 1 and pid in sel:
                r = row(ln)
                tags = parse_tags(r.get("Tags", ""))
                title = html.unescape(r.get("Title", ""))
                qb.append((pid, title, " ".join(tags), r.get("CreationDate", ""), int(r.get("Score") or 0), int(r.get("OwnerUserId") or 0),
                           r.get("OwnerDisplayName", ""), html_to_text(r.get("Body", "")), hashlib.sha1(norm_title(title).encode()).hexdigest()[:16]))
                accepted_of[pid] = int(r.get("AcceptedAnswerId") or 0)
            elif kind == 2 and pid in wanted_a:
                r = row(ln)
                qid = wanted_a[pid]
                ab.append((pid, qid, r.get("CreationDate", ""), int(r.get("Score") or 0), int(r.get("OwnerUserId") or 0),
                           r.get("OwnerDisplayName", ""), html_to_text(r.get("Body", "")), 0))
            n += 1
            if len(qb) >= 5000 or len(ab) >= 5000:
                self._flush(qb, ab)
                qb, ab = [], []
            if n % 5_000_000 == 0:
                self.log(f"pass 2: {n // 1_000_000} M rows")
        self._flush(qb, ab)
        self.mark("pass2")

    def _flush(self, qb: list, ab: list) -> None:
        self.db.executemany("INSERT OR REPLACE INTO q VALUES(?,?,?,?,?,?,?,?,?)", qb)
        self.db.executemany("INSERT OR REPLACE INTO a VALUES(?,?,?,?,?,?,?,?)", ab)
        self.db.commit()

    def pass3(self) -> None:
        if not self.users:
            self.mark("pass3")
            return
        need = {r[0] for r in self.db.execute("SELECT owner FROM q UNION SELECT owner FROM a") if r[0]}
        batch = []
        for ln in lines(self.users, "Users.xml"):
            m = re.search(rb'Id="(\d+)"', ln)
            if not m or int(m.group(1)) not in need:
                continue
            r = row(ln)
            batch.append((int(r["Id"]), html.unescape(r.get("DisplayName", ""))))
            if len(batch) >= 20000:
                self.db.executemany("INSERT OR REPLACE INTO names VALUES(?,?)", batch)
                batch = []
        self.db.executemany("INSERT OR REPLACE INTO names VALUES(?,?)", batch)
        self.mark("pass3")

    def prepare(self) -> None:
        for name, fn in (("pass1", self.pass1), ("pass2", self.pass2), ("pass3", self.pass3)):
            if not self.done(name):
                self.log(f"{name}: start")
                fn()

    # ---------------------------------------------------------------------------------- units
    def _author(self, owner: int, oname: str, pid: int) -> str:
        if oname:
            return oname
        if owner:
            r = self.db.execute("SELECT name FROM names WHERE id=?", (owner,)).fetchone()
            return r[0] if r and r[0] else f"user {owner}"
        return f"post {pid}"

    def units(self, start: int = 0, batch: int = 500, hot_only: bool = False) -> Iterator[tuple[str, list[dict]]]:
        """(cursor = last question id emitted, units). Duplicates (same normalised title) keep the best-scored answer.
        `hot_only`: only the questions with an accepted answer of score >= 10, from the staging of a full pass (a first, much smaller
        shard that can be embedded in a night or two; the full build later reuses its vectors by unit hash)."""
        hot_sql = " AND sel.hot = 1" if hot_only else ""
        hot_sql2 = " WHERE s2.hot = 1" if hot_only else ""
        cur = self.db.execute(f"""
          SELECT q.qid, q.title, q.tags, q.date, q.score, q.owner, q.oname, q.body, sel.best, sel.second, sel.hot, sel.bacc FROM q
          JOIN sel ON sel.qid = q.qid JOIN a ON a.aid = sel.best
          WHERE q.qid > ?{hot_sql} AND q.qid IN (
            SELECT qid FROM (SELECT q2.qid, ROW_NUMBER() OVER (PARTITION BY q2.thash ORDER BY a2.score DESC, a2.accepted DESC, q2.qid) rn
                             FROM q q2 JOIN sel s2 ON s2.qid = q2.qid JOIN a a2 ON a2.aid = s2.best{hot_sql2}) WHERE rn = 1)
          ORDER BY q.qid""", (start,))
        out: list[dict] = []
        last = start
        for qid, title, tags, qdate, qscore, qowner, qname, qbody, best, second, hot, bacc in cur:
            tl = tags.split()
            answers = []
            for aid in (best, second):
                if not aid:
                    continue
                r = self.db.execute("SELECT date, score, owner, oname, body FROM a WHERE aid=?", (aid,)).fetchone()
                if r:
                    answers.append(Post(str(aid), r[1], r[4], self._author(r[2], r[3], aid), parse_date(r[0]),
                                        accepted=bool(bacc) and aid == best))
            if not answers:
                continue
            page = SoPage(str(qid), title, tl, Post(str(qid), qscore, qbody, self._author(qowner, qname, qid), parse_date(qdate)), answers)
            u = page_to_unit(page, site=self.site)
            if not u:
                continue
            vs = versions_of(tl)
            when = (parse_date(qdate) or date(1970, 1, 1)).isoformat()
            u["tags"] = " ".join(tl + [f"version:{v.replace(' ', '-')}" for v in vs] + [f"date:{when}"])
            u["hot"] = hot
            u["id"], u["book"] = u["doc"], self.site
            out.append(u)
            last = qid
            if len(out) >= batch:
                yield str(last), out
                out = []
        if out:
            yield str(last), out


def main(argv: Optional[list[str]] = None) -> int:
    """`python -m docs_index.so_dump prepare --posts P --users U --staging DIR`: run (or resume) the three passes, no embedding."""
    import argparse
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("action", choices=("prepare", "status"))
    ap.add_argument("--posts", required=True)
    ap.add_argument("--users")
    ap.add_argument("--staging", required=True)
    ap.add_argument("--langs", default="")
    ap.add_argument("--tier", choices=("full", "hot"), default="full")
    ap.add_argument("--min-score", type=int, default=5)
    a = ap.parse_args(argv)
    stamp = lambda m: print(f"{time.strftime('%F %T')} {m}", flush=True)
    d = SoDump(a.posts, a.users, a.staging, langs={x for x in a.langs.split(",") if x} or None, min_score=a.min_score, tier=a.tier, progress=stamp)
    if a.action == "status":
        print({p: d.done(p) for p in ("pass1", "pass2", "pass3")})
        return 0
    d.prepare()
    stamp("passes done: " + str({p: d.done(p) for p in ("pass1", "pass2", "pass3")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
