# SPDX-License-Identifier: AGPL-3.0-only
"""Shard builder: checkpointed, resumable, rate limited, incremental by unit hash.

    python -m docs_index.build --out DIR --zim-dir ZIMS --src-dir SOURCES --shards devdocs,so \
        --embed-url http://litellm:4000/v1 --embed-model eri-embed --rate 120 --window-end 06:30

Exit codes: 0 finished, 75 stopped early (window, SIGTERM, --max-units: run again to resume), 2 embedder down.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import os
import signal
import sys
import time
from pathlib import Path
from typing import Iterator, Optional

import numpy as np

from . import guards, sources, zimscan
from .embedder import EmbedError, Embedder
from .shard import Shard, ShardWriter, unit_hash

EX_RESUME = 75
STOP = {"flag": False}


def default_plan(zim_dir: str, src_dir: str, xcode_dir: str = "", so_dump: Optional[dict] = None) -> dict:
    """Discover what is on disk. A missing input is skipped (and listed), never an error."""
    sd = Path(src_dir)
    zims: dict[str, Path] = {}
    for d in (x for x in (zim_dir or "").split(os.pathsep) if x):      # several folders: a data disk and the cache
        if Path(d).is_dir():                                           # that has not been moved yet; first wins
            for p in sorted(Path(d).glob("*.zim")):
                zims.setdefault(p.name, p)

    def zim(prefix: str):
        c = sorted(n for n in zims if n.startswith(prefix))
        return str(zims[c[-1]]) if c else None

    shards: dict[str, list[dict]] = {k: [] for k in ("so", "se", "devdocs", "mdn", "man", "pep", "tldr", "ours", "official", "rfc")}
    z = zim("stackoverflow.com_en_all")
    if so_dump:              # the official dump replaces the ZIM for the `so` shard (same unit format, richer metadata)
        shards["so"].append({"type": "sodump", "shard": "so", **so_dump})
    elif z:
        shards["so"].append({"type": "so", "zim": z, "site": "so", "shard": "so", "tag_filter": True, "min_score": 5})
    for site in ("softwareengineering", "codereview", "dba", "networkengineering"):
        z = zim(f"{site}.stackexchange.com_en_all")
        if z:
            shards["se"].append({"type": "se", "zim": z, "site": f"se-{site}", "shard": "se", "tag_filter": False, "min_score": 3})
    for n, p in sorted(zims.items()):
        if n.startswith("devdocs_en_"):
            book = n[len("devdocs_en_"):].rsplit("_", 1)[0]
            shards["devdocs"].append({"type": "ref", "zim": str(p), "shard": "devdocs", "book": book})
    for shard, prefix, book in (("mdn", "developer.mozilla.org_en_all", "mdn"), ("man", "www.mankier.com_en_all", "mankier"),
                                ("pep", "peps.python_en_all", "pep")):
        z = zim(prefix)
        if z:
            shards[shard].append({"type": "ref", "zim": z, "shard": shard, "book": book,
                                  "skip": r"(^|/)(search|index\.php)" if shard == "man" else None})
    if (sd / "tldr.zip").exists():
        shards["tldr"].append({"type": "tldr", "zip": str(sd / "tldr.zip"), "shard": "tldr"})
    # (dir, docs subfolder, book, licence of THAT folder, url base up to the subfolder, regex of relative paths to leave out).
    # Licences are those of the documentation text, read from the fetched copy (SPEC 781.2.E). The Gradle user guide is NOT
    # here on purpose: it is CC BY-NC-SA 4.0 (non-commercial, share-alike), so it is not redistributable in a pack.
    trees = [
        ("kmp-docs", "topics", "kmp", "Apache-2.0", "https://github.com/JetBrains/kotlin-multiplatform-dev-docs/blob/master/topics", ""),
        ("kotlin-docs", "docs/topics", "kotlin-lang", "Apache-2.0", "https://github.com/JetBrains/kotlin-web-site/blob/master/docs/topics",
         r"^slack-code-of-conduct\.md$"),                       # CC BY-SA 3.0 text pasted into an Apache repository
        ("compose-mp", "", "compose-mp", "Apache-2.0", "https://github.com/JetBrains/compose-multiplatform/blob/master", r"^(?!CHANGELOG\.md$)"),
        ("ktor-docs", "topics", "ktor", "Apache-2.0", "https://github.com/ktorio/ktor-documentation/blob/main/topics", ""),
        ("coroutines", "docs", "coroutines", "Apache-2.0", "https://github.com/Kotlin/kotlinx.coroutines/blob/master/docs", ""),
        # English only (translations live in <locale>/ next to the English pages); the trademark policy is its own text (CC BY 3.0 based)
        ("tauri-docs", "src/content/docs", "tauri", "MIT", "https://github.com/tauri-apps/tauri-docs/blob/v2/src/content/docs",
         r"^[a-z]{2}(-[A-Za-z]{2,4})?/|^about/trademark\.mdx?$|^blog/"),
        ("llama-cpp", "", "llama-cpp", "MIT", "https://github.com/ggml-org/llama.cpp/blob/master", ""),
        ("swift-book", "", "swift-book", "Apache-2.0", "https://github.com/swiftlang/swift-book/blob/main", ""),
        ("swift-evolution", "", "swift-evolution", "Apache-2.0", "https://github.com/swiftlang/swift-evolution/blob/main", ""),
    ]
    for d, sub, book, lic, url, excl in trees:
        root = sd / d / sub if sub else sd / d
        if root.is_dir():
            shards["ours"].append({"type": "tree", "dir": str(root), "shard": "ours", "book": book, "licence": lic, "url": url,
                                   **({"exclude": excl} if excl else {})})
    # official language documentation (see sources/catalog.json: licence, copy flag, how to fetch and update each one)
    for d, book, lic, url in (("rust-book", "rust-book", "MIT OR Apache-2.0", "https://github.com/rust-lang/book/blob/main"),
                              ("rust-reference", "rust-reference", "MIT OR Apache-2.0", "https://github.com/rust-lang/reference/blob/master"),
                              ("go-docs", "go", "BSD-3-Clause", "https://github.com/golang/website/blob/master"),
                              ("typescript-handbook", "typescript-handbook", "CC BY 4.0", "https://github.com/microsoft/TypeScript-Website/blob/v2")):
        if (sd / d).is_dir():
            shards["official"].append({"type": "tree", "dir": str(sd / d), "shard": "official", "book": book, "licence": lic, "url": url})
    if (sd / "python-docs").is_dir():
        shards["official"].append({"type": "html", "dir": str(sd / "python-docs"), "shard": "official", "book": "python-docs",
                                   "licence": "PSF-2.0", "url": "https://docs.python.org/3"})
    if (sd / "rfc").is_dir():
        shards["rfc"].append({"type": "rfc", "dir": str(sd / "rfc"), "shard": "rfc"})
    # Apple's documentation: only on the machine that has Xcode, in a shard flagged local_only (docs_index/xcode.py)
    if xcode_dir:
        shards["swiftui-xcode"] = [{"type": "docc", "dir": xcode_dir, "shard": "swiftui-xcode", "local_only": True}]
    return {"shards": {k: v for k, v in shards.items() if v}, "missing": [k for k, v in shards.items() if not v]}


def _plan_hash(inputs: list[dict]) -> str:
    return hashlib.sha1(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:12]


def _gen(inputs: list[dict], cursor: Optional[str], workers: int) -> Iterator[tuple[str, list[dict]]]:
    """Yield (cursor-after, units). Cursor = '<input index>:<position>'."""
    k0, pos0 = (int(x) for x in cursor.split(":")) if cursor else (0, 0)
    pool = mp.Pool(workers) if workers > 1 else None
    try:
        for k in range(k0, len(inputs)):
            inp = inputs[k]
            start = pos0 if k == k0 else 0
            if inp["type"] in ("so", "se"):
                # Stack Exchange: read CLUSTER by cluster (file order). Entry order would decompress a different
                # cluster for almost every page (measured: terabytes of reads for one pass over Stack Overflow).
                ranges = [r for r in zimscan.cluster_ranges(inp["zim"], 40) if r[1] > start]
                jobs = [(inp["zim"], max(a, start), b, inp) for a, b in ranges]
                it = pool.imap(sources.parse_zim_clusters, jobs, chunksize=1) if pool else map(sources.parse_zim_clusters, jobs)
                for (zp, a, b, _), units in zip(jobs, it):
                    yield f"{k}:{b}", units
                yield f"{k + 1}:0", []
            elif inp["type"] == "ref":
                # documentation: entry order is fine (small ZIMs, in page cache); small ranges so a stop request
                # is honoured within seconds
                ranges = [r for r in sources.zim_ranges(inp["zim"], 400) if r[1] > start]
                jobs = [(inp["zim"], max(a, start), b, inp) for a, b in ranges]
                it = pool.imap(sources.parse_zim_range, jobs, chunksize=1) if pool else map(sources.parse_zim_range, jobs)
                for (zp, a, b, _), units in zip(jobs, it):
                    yield f"{k}:{b}", units
                yield f"{k + 1}:0", []
            elif inp["type"] == "tree":
                for cur, units in sources.iter_tree(inp["dir"], shard=inp["shard"], book=inp["book"], licence=inp["licence"],
                                                    url_base=inp["url"], start=start, exclude=inp.get("exclude", "")):
                    yield f"{k}:{cur}", units
                yield f"{k + 1}:0", []
            elif inp["type"] == "html":
                for cur, units in sources.iter_html_dir(inp["dir"], shard=inp["shard"], book=inp["book"], licence=inp["licence"],
                                                         url_base=inp["url"], start=start):
                    yield f"{k}:{cur}", units
                yield f"{k + 1}:0", []
            elif inp["type"] == "rfc":
                for cur, units in sources.iter_rfc(inp["dir"], start=start):
                    yield f"{k}:{cur}", units
                yield f"{k + 1}:0", []
            elif inp["type"] == "sodump":
                from .so_dump import SoDump
                d = SoDump(inp["posts"], inp.get("users"), inp["staging"], langs=set(inp["langs"]) if inp.get("langs") else None,
                           min_score=inp.get("min_score", 5), tier=inp.get("tier", "full"), site=inp.get("site", "so"),
                           all_tags=bool(inp.get("all_tags")), progress=print)
                d.prepare()
                for cur, units in d.units(start=start, hot_only=bool(inp.get("hot_only"))):
                    yield f"{k}:{cur}", units
                yield f"{k + 1}:0", []
            elif inp["type"] == "docc":
                from .xcode import iter_docc
                for cur, units in iter_docc(inp["dir"], start=start):
                    yield f"{k}:{cur}", units
                yield f"{k + 1}:0", []
            elif inp["type"] == "tldr":
                for cur, units in sources.iter_tldr(inp["zip"], start=start):
                    yield f"{k}:{cur}", units
                yield f"{k + 1}:0", []
    finally:
        if pool:
            pool.terminate()


def build_shard(source: str, inputs: list[dict], out: str, *, embedder: Optional[Embedder], workers: int = 1,
                checkpoint_units: int = 2000, deadline: Optional[float] = None, max_units: Optional[int] = None,
                log=print, guard=None) -> int:
    outp = Path(out)
    plan_id = _plan_hash(inputs)
    w = ShardWriter(outp, source)
    prev_plan = w.db.execute("SELECT v FROM meta WHERE k='plan'").fetchone()
    if prev_plan and prev_plan[0] != plan_id:
        log(f"[{source}] plan changed since the checkpoint: restarting this shard")
        w.db.close(); w._vec.close(); w._scale.close()
        for p in (w.p_db, w.p_vec, w.p_scale):
            p.unlink(missing_ok=True)
        w = ShardWriter(outp, source)
    w.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('plan',?)", (plan_id,))
    old: Optional[Shard] = None
    old_map: dict[str, tuple[str, int, int]] = {}
    if (outp / f"{source}.manifest.json").exists():
        old = Shard(outp, source)
        if embedder is not None and old.embedder not in (None, embedder.name):
            log(f"[{source}] embedder changed ({old.embedder} -> {embedder.name}): vectors will not be reused")
            old_map = {}
        else:
            old_map = {i: (h, hv, n + 1) for n, (i, h, hv) in enumerate(old.iter_hashes())}
    cursor = w.cursor()
    log(f"[{source}] start cursor={cursor} units_so_far={w.count} old_units={len(old_map)}")
    t0, n_new, n_reused, n_embedded = time.time(), 0, 0, 0
    since_ck = 0
    status = 0
    last_cursor = cursor or "0:0"
    try:
        pre = guard.reason() if guard else None
        if pre:
            log(f"[{source}] not starting: {pre}")
        for cur, units in (iter(()) if pre else _gen(inputs, cursor, workers)):
            pending: list[tuple[dict, Optional[np.ndarray]]] = []
            need: list[int] = []
            for u in units:
                u["hash"] = unit_hash(u)
                o = old_map.get(u["id"])
                vec = None
                if o and o[0] == u["hash"] and o[1] and old is not None:
                    vec = old.vector(o[2])
                    if vec is not None:
                        n_reused += 1
                pending.append((u, vec))
                if vec is None and embedder is not None:
                    need.append(len(pending) - 1)
            if need:
                try:
                    vecs = embedder.embed([f"{pending[i][0]['title']}\n{pending[i][0]['text']}" for i in need])
                except EmbedError as e:
                    log(f"[{source}] {e}; stopping at the last checkpoint")
                    status = 2
                    break
                for j, i in enumerate(need):
                    pending[i] = (pending[i][0], vecs[j])
                n_embedded += len(need)
            for u, vec in pending:
                w.add(u, vec)
                n_new += 1
                since_ck += 1
            last_cursor = cur
            if since_ck >= checkpoint_units:
                w.checkpoint(cur)
                since_ck = 0
                rate = n_new / max(time.time() - t0, 1e-6)
                log(f"[{source}] cursor={cur} units={w.count} ({rate:.1f} u/s, embedded {n_embedded}, reused {n_reused})")
            why = guard.reason() if guard else None
            if why:
                log(f"[{source}] stopping: {why}")
            if STOP["flag"] or why or (deadline and time.time() > deadline) or (max_units and n_new >= max_units):
                status = EX_RESUME
                break
        else:
            status = EX_RESUME if pre else 0
    finally:
        w.checkpoint(last_cursor)
    if status == 0:
        names = sorted({Path(i.get("zim") or i.get("zip") or i.get("dir") or i.get("posts")).name for i in inputs})
        books = sorted({i.get("book") or i.get("site") or i["shard"] for i in inputs})
        lic = {}
        for r in w.db.execute("SELECT book, licence, COUNT(*) FROM unit GROUP BY book, licence"):
            lic.setdefault(r[0], {})[r[1]] = r[2]
        kw_only = w.db.execute("SELECT COUNT(*) FROM unit WHERE has_vec=0").fetchone()[0]
        m = w.finalize({"family": source, "inputs": names, "books": books, "licences": lic,
                        "embedder": embedder.name if embedder and kw_only < w.count else None,
                        "keyword_only_units": kw_only,
                        **({"local_only": True} if any(i.get("local_only") for i in inputs) else {})})
        log(f"[{source}] FINISHED units={m['units']} bytes={m['bytes']} in {time.time() - t0:.0f}s")
    else:
        log(f"[{source}] STOPPED (exit {status}) at {last_cursor}, units={w.count}; run again to resume")
        w.db.close()
    return status


def _hhmm_deadline(s: Optional[str]) -> Optional[float]:
    if not s:
        return None
    hh, mm = (int(x) for x in s.split(":"))
    now = time.localtime()
    t = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hh, mm, 0, 0, 0, -1))
    return t if t > time.time() else t + 86400


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--zim-dir", default=os.getenv("DOCS_ZIM_DIR", ""), help="folder(s) with ZIMs, separated by `:`")
    ap.add_argument("--src-dir", default=os.getenv("DOCS_SRC_DIR", ""))
    ap.add_argument("--xcode-dir", default=os.getenv("DOCS_XCODE_DIR", ""),
                    help="folder with Xcode's DocC render JSON (macOS): builds the LOCAL-ONLY shard swiftui-xcode")
    ap.add_argument("--so-posts", default=os.getenv("DOCS_SO_POSTS", ""), help="Stack Exchange dump Posts (.7z, .gz or .xml): builds `so` from the dump instead of the ZIM")
    ap.add_argument("--so-users", default=os.getenv("DOCS_SO_USERS", ""), help="the dump's Users file (author names)")
    ap.add_argument("--so-staging", default=os.getenv("DOCS_SO_STAGING", ""), help="local fast disk folder for the dump staging (a few GB; never a FUSE share)")
    ap.add_argument("--so-langs", default="", help="comma subset of the tag perimeter (default: all)")
    ap.add_argument("--so-tier", choices=("full", "hot"), default="full")
    ap.add_argument("--so-hot-only", action="store_true", help="emit only the hot questions of the staging (first, smaller build; a later full build reuses their vectors)")
    ap.add_argument("--max-gpu-minutes", type=float, help="stop (checkpoint, exit 75) when the embedder has worked this long in this run")
    ap.add_argument("--load-max", type=float, default=guards.LOAD_MAX, help="stop when the 1-minute load average is above this")
    ap.add_argument("--gpu-min-free-mib", type=int, default=guards.GPU_MIN_FREE_MIB, help="stop when GPU 0 has less free memory than this")
    ap.add_argument("--no-gpu-check", action="store_true", help="do not ask nvidia-smi (a box with no GPU)")
    ap.add_argument("--plan", help="JSON plan (default: discover from --zim-dir/--src-dir)")
    ap.add_argument("--shards", default="", help="comma list; default all in the plan")
    ap.add_argument("--embed-url", default=os.getenv("EMBED_BASE_URL", ""))
    ap.add_argument("--embed-model", default=os.getenv("EMBED_MODEL", "eri-embed"))
    ap.add_argument("--embed-key", default=os.getenv("EMBED_API_KEY", "none"))
    ap.add_argument("--embed-id", default=os.getenv("DOCS_EMBED_ID", "bge-m3-fp16"),
                    help="name of the vector space recorded in the manifest (same value for build and service)")
    ap.add_argument("--no-embed", action="store_true", help="keyword-only shard (no vectors)")
    ap.add_argument("--rate", type=float, default=0.0, help="max embedded units per second (0 = unlimited)")
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--workers", type=int, default=2, help="parser processes (ZIM sources)")
    ap.add_argument("--window-end", help="HH:MM local time: stop cleanly (checkpoint) at that time")
    ap.add_argument("--max-units", type=int)
    ap.add_argument("--checkpoint", type=int, default=2000)
    ap.add_argument("--dry-run", action="store_true", help="print the plan and exit")
    a = ap.parse_args(argv)

    so_dump = None
    if a.so_posts:
        if not a.so_staging:
            print("--so-posts needs --so-staging (a local fast disk folder)", file=sys.stderr)
            return 2
        so_dump = {"posts": a.so_posts, "users": a.so_users or None, "staging": a.so_staging, "tier": a.so_tier,
                   "langs": [x for x in a.so_langs.split(",") if x],
                   **({"hot_only": True} if a.so_hot_only else {})}
    plan = json.loads(Path(a.plan).read_text()) if a.plan else default_plan(a.zim_dir, a.src_dir, a.xcode_dir, so_dump)
    want = [s for s in a.shards.split(",") if s] or list(plan["shards"])
    if a.dry_run:
        print(json.dumps({k: plan["shards"].get(k) for k in want}, indent=1))
        print("missing:", plan.get("missing"))
        return 0
    try:
        guards.refuse_fuse(a.out)
        lock = guards.single_stream(a.out)         # one stream at a time; kept alive by this reference
    except guards.AlreadyRunning as e:
        print(str(e))
        return 0
    except RuntimeError as e:
        print(f"eri-docs: {e}", file=sys.stderr)
        return 2
    emb = None
    if not a.no_embed and a.embed_url:
        emb = Embedder(a.embed_url, a.embed_model, a.embed_key, batch=a.batch, max_units_per_s=a.rate, embed_id=a.embed_id)
        if not emb.alive():
            print("embedder not answering: build stops (use --no-embed for a keyword-only shard)", file=sys.stderr)
            return 2
    elif not a.no_embed:
        print("no --embed-url: building keyword-only shards", file=sys.stderr)
    signal.signal(signal.SIGTERM, lambda *_: STOP.update(flag=True))
    signal.signal(signal.SIGINT, lambda *_: STOP.update(flag=True))
    deadline = _hhmm_deadline(a.window_end)
    guard = guards.Guard(load_max=a.load_max, gpu_min_free=a.gpu_min_free_mib, check_gpu=not a.no_gpu_check and emb is not None,
                         max_gpu_seconds=a.max_gpu_minutes * 60 if a.max_gpu_minutes else None,
                         gpu_seconds=lambda: emb.seconds if emb else 0.0)
    rc = 0
    for s in want:
        if s not in plan["shards"]:
            print(f"[{s}] not in plan (inputs missing on disk), skipped")
            continue
        r = build_shard(s, plan["shards"][s], a.out, embedder=emb, workers=a.workers, checkpoint_units=a.checkpoint,
                        deadline=deadline, max_units=a.max_units, guard=guard)
        rc = max(rc, r)
        if r:
            break
    if rc == 0 and "so" in want and (Path(a.out) / "so.manifest.json").exists():
        from .derive import derive_hot
        derive_hot(a.out)                      # the `lite` pack's Stack Overflow tier
    write_root_manifest(a.out)
    del lock
    return rc


def write_root_manifest(out: str) -> None:
    o = Path(out)
    shards = {}
    for p in sorted(o.glob("*.manifest.json")):
        m = json.loads(p.read_text())
        shards[m["source"]] = {k: m.get(k) for k in ("units", "sha256", "built", "embedder", "bytes", "schema", "local_only")}
    (o / "manifest.json").write_text(json.dumps({"shards": shards}, indent=1, sort_keys=True))


if __name__ == "__main__":
    sys.exit(main())
