#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""ERI Mail: build a big SYNTHETIC mailbox store (invented words and `example.test` addresses, nothing real) and time
searches over the whole archive. Used for the numbers in docs/operate/mail-client.md ("Whole-archive search").

    python3 scripts/bench_mail_archive.py --n 200000 --dir ./mailbench-scratch     # from brain-assist/

Prints one JSON document: seed speed (one commit per message, as the real backfill does, and batched with
`MailStore.bulk()`), disk per 10k messages, and p50/p95/max in milliseconds for a rare, a medium and a common word,
a `from:` term, a two-word query and a deep page, for the old two-step search (`search_rows`, capped at 2000 matches)
and for `search_page`. The store lives in `--dir`; the directory is removed at the end unless `--keep`."""
import argparse
import base64
import json
import os
import random
import secrets
import shutil
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(_HERE, ".."), os.path.join(_HERE, "..", "..", "packages")]


def _env(workdir: str) -> None:
    kf = os.path.join(workdir, "key")
    with open(kf, "w") as f:
        f.write(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(kf, 0o600)
    os.environ.update({"MAIL_STORE_KEY_FILE": kf, "MAIL_STORE_DIR": os.path.join(workdir, "store"),
                       "MAIL_STORE_ALLOW_ROOTFS": "1", "MAIL_STORE_MIN_FREE_GB": "0"})


def synth(n: int, seed: int = 7):
    """Invented messages: a vocabulary with a Zipf-like frequency, 3000 invented senders, 10 years of dates."""
    from assist.mailclient import backend as B
    rnd = random.Random(seed)
    vocab = [f"w{i:05d}" for i in range(20000)]
    weights = [1.0 / (i + 1) for i in range(len(vocab))]
    senders = [(f"Person {i}", f"user{i}@example.test") for i in range(3000)]
    start = datetime(2016, 12, 1, tzinfo=timezone.utc)
    for i in range(n):
        fn, fa = rnd.choice(senders)
        words = rnd.choices(vocab, weights, k=14)
        if rnd.random() < 0.5:
            words.append("invoice")                      # common: half of the mailbox
        if rnd.random() < 0.02:
            words.append("warranty")                     # medium: 2%
        if i % 10000 == 7:
            words.append("zeppelin")                     # rare: about 20 messages in 200k
        d = start + timedelta(minutes=int(i * 3650 * 1440 / max(n, 1)))
        yield B.Envelope(id=f"g:{i:08x}", thread_id=f"t{i // 3}", from_name=fn, from_addr=fa, subject=" ".join(words[:6]),
                         snippet=" ".join(words[6:]), date=d.isoformat(), containers=["INBOX"] if i % 4 else ["INBOX", "STARRED"],
                         message_id=f"<m{i}@example.test>", size=2000 + (i % 5000), has_attachment=(i % 9 == 0))


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


def timeit(fn, reps):
    ts = []
    out = None
    for _ in range(reps):
        t = time.perf_counter()
        out = fn()
        ts.append((time.perf_counter() - t) * 1000)
    return {"p50_ms": round(statistics.median(ts), 1), "p95_ms": round(pct(ts, 0.95), 1), "max_ms": round(max(ts), 1)}, out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200000)
    ap.add_argument("--dir", default="")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--reps", type=int, default=15)
    ap.add_argument("--per-message-commit-sample", type=int, default=3000, help="seed this many with one commit per message, to time it")
    a = ap.parse_args()
    work = a.dir or tempfile.mkdtemp(prefix="mailbench-")
    os.makedirs(work, exist_ok=True)
    _env(work)
    from assist.mailclient import store as S
    st = S.MailStore("bench", "box1", own=["me@example.test"])
    res = {"messages": a.n}
    gen = synth(a.n)
    k = min(a.per_message_commit_sample, a.n)
    t = time.perf_counter()
    for _ in range(k):
        st.upsert(next(gen), ("unknown", 0.0, "bench", 1))
    res["seed_per_message_commit_msgs_per_s"] = round(k / (time.perf_counter() - t))
    t = time.perf_counter()
    done = k
    with st.bulk():
        for e in gen:
            st.upsert(e, ("unknown", 0.0, "bench", 1))
            done += 1
    res["seed_bulk_msgs_per_s"] = round((done - k) / max(time.perf_counter() - t, 1e-9))
    us = st.usage()
    res["disk_mb_per_10k_messages"] = {"metadata": round(us["bytes"]["metadata"] / a.n * 10000 / 1e6, 2),
                                       "search_index": round(us["bytes"]["search_index"] / a.n * 10000 / 1e6, 2)}
    res["archive"] = st.archive_status() | {"containers": None}
    queries = {"rare_word": (["zeppelin"], [], []), "medium_word": (["warranty"], [], []), "common_word": (["invoice"], [], []),
               "two_words": (["invoice", "warranty"], [], []), "from_term": ([], ["user42@example.test"], []),
               "prefix_common": (["w0000"], [], [])}
    res["search"] = {}
    for name, (w, snd, sub) in queries.items():
        row = {}
        # old: the two-step search of slice 1
        tm, rows = timeit(lambda: st.search_rows(w, sender=snd, subject=sub), a.reps)
        tm2, page = timeit(lambda: st.list(rows=rows, limit=50), a.reps)
        row["old_two_step"] = {"p50_ms": round(tm["p50_ms"] + tm2["p50_ms"], 1), "p95_ms": round(tm["p95_ms"] + tm2["p95_ms"], 1),
                               "matches_seen": len(rows), "capped": len(rows) >= 2000}
        # new: one statement over the whole archive
        tn, got = timeit(lambda: st.search_page(w, sender=snd, subject=sub, limit=50), a.reps)
        items, nxt = got
        row["search_page"] = dict(tn, first_page=len(items), has_more=nxt is not None,
                                  newest_first=[i["date"] for i in items] == sorted((i["date"] for i in items), reverse=True))
        if name == "common_word":
            cur, pages = None, 0
            t = time.perf_counter()
            while pages < 20:
                items, cur = st.search_page(w, limit=50, cursor=cur)
                pages += 1
                if not cur:
                    break
            row["search_page"]["twenty_pages_total_ms"] = round((time.perf_counter() - t) * 1000, 1)
            tf, _ = timeit(lambda: st.search_page(w, unread=True, has_att=True, after="2020-01-01", before="2023-01-01", limit=50), a.reps)
            row["search_page_with_filters"] = tf
        res["search"][name] = row
    t = time.perf_counter()
    res["list_inbox_first_page_ms"] = timeit(lambda: st.list(container="INBOX", limit=50), a.reps)[0]
    res["fts_missing_after_seed"] = st.archive_status()["fts_missing"]
    st.close()
    if not a.keep and not a.dir:
        shutil.rmtree(work, ignore_errors=True)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
