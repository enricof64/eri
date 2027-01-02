#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Folder manifest and comparison with an ERI Files space (docs/dev/eri-files-finder.md, "Leaving the system cloud drive").

Standard library only. Two steps, both READ-ONLY with respect to the folder and to the server:

  folder-manifest.py scan DIR --out manifest.json        hash every file of DIR (count, bytes, BLAKE3)
  folder-manifest.py compare manifest.json --server URL --space NAME      compare with the `tree` listing of a space
  folder-manifest.py compare manifest.json --tree-file tree.json          the same, from a saved listing (no network)

Output rules: the log (stdout / stderr) carries counts, codes and the verdict only. File names live only in the manifest file, in the
optional report file and in the optional saved tree, all written with mode 0600 on the machine of the person who runs this. The token
comes from the environment variable ERI_FILES_TOKEN or from a file (--token-file) that only its owner can read; it is never printed.

Files that are placeholders (content not on this disk, so no hash can be computed) are listed, counted and make the verdict NOT PASS.
Exit code: 0 PASS, 1 NOT PASS, 2 usage or environment error.
"""
import argparse
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

VERSION = 1
SF_DATALESS = 0x40000000  # st_flags bit the system sets on a file whose bytes are not on this disk
JUNK = {".DS_Store"}

# ---------------------------------------------------------------------------------------------- BLAKE3 (pure Python fallback)

_IV = (0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A, 0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19)
_PERM = (2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8)
_M = 0xFFFFFFFF
_CHUNK_START, _CHUNK_END, _PARENT, _ROOT = 1, 2, 4, 8


def _rotr(x, n):
    return ((x >> n) | (x << (32 - n))) & _M


def _g(s, a, b, c, d, mx, my):
    s[a] = (s[a] + s[b] + mx) & _M
    s[d] = _rotr(s[d] ^ s[a], 16)
    s[c] = (s[c] + s[d]) & _M
    s[b] = _rotr(s[b] ^ s[c], 12)
    s[a] = (s[a] + s[b] + my) & _M
    s[d] = _rotr(s[d] ^ s[a], 8)
    s[c] = (s[c] + s[d]) & _M
    s[b] = _rotr(s[b] ^ s[c], 7)


def _compress(cv, words, counter, block_len, flags):
    s = list(cv) + list(_IV[:4]) + [counter & _M, (counter >> 32) & _M, block_len, flags]
    m = list(words)
    for r in range(7):
        _g(s, 0, 4, 8, 12, m[0], m[1])
        _g(s, 1, 5, 9, 13, m[2], m[3])
        _g(s, 2, 6, 10, 14, m[4], m[5])
        _g(s, 3, 7, 11, 15, m[6], m[7])
        _g(s, 0, 5, 10, 15, m[8], m[9])
        _g(s, 1, 6, 11, 12, m[10], m[11])
        _g(s, 2, 7, 8, 13, m[12], m[13])
        _g(s, 3, 4, 9, 14, m[14], m[15])
        if r < 6:
            m = [m[i] for i in _PERM]
    for i in range(8):
        s[i] ^= s[i + 8]
        s[i + 8] ^= cv[i]
    return s


def _words(block):
    return struct.unpack("<16I", bytes(block).ljust(64, b"\0"))


class _Output:
    def __init__(self, cv, words, counter, block_len, flags):
        self.cv, self.words, self.counter, self.block_len, self.flags = cv, words, counter, block_len, flags

    def chaining_value(self):
        return _compress(self.cv, self.words, self.counter, self.block_len, self.flags)[:8]

    def root_hex(self):
        out = _compress(self.cv, self.words, 0, self.block_len, self.flags | _ROOT)[:8]
        return struct.pack("<8I", *out).hex()


class _Chunk:
    def __init__(self, counter):
        self.cv, self.counter, self.block, self.done = list(_IV), counter, bytearray(), 0

    def length(self):
        return 64 * self.done + len(self.block)

    def _start(self):
        return _CHUNK_START if self.done == 0 else 0

    def update(self, data):
        view = memoryview(data)
        while len(view):
            if len(self.block) == 64:
                self.cv = _compress(self.cv, _words(self.block), self.counter, 64, self._start())[:8]
                self.done += 1
                self.block = bytearray()
            take = min(64 - len(self.block), len(view))
            self.block += view[:take]
            view = view[take:]

    def output(self):
        return _Output(self.cv, _words(self.block), self.counter, len(self.block), self._start() | _CHUNK_END)


def _parent(left, right):
    return _Output(list(_IV), list(left) + list(right), 0, 64, _PARENT)


class Blake3Py:
    """The default 256-bit BLAKE3 (no key), streaming. Slow (pure Python): `hash_file` prefers a faster tool when one is installed."""

    def __init__(self):
        self.chunk, self.stack = _Chunk(0), []

    def update(self, data):
        view = memoryview(data)
        while len(view):
            if self.chunk.length() == 1024:
                cv = self.chunk.output().chaining_value()
                total = self.chunk.counter + 1
                while total & 1 == 0:
                    cv = _parent(self.stack.pop(), cv).chaining_value()
                    total >>= 1
                self.stack.append(cv)
                self.chunk = _Chunk(self.chunk.counter + 1)
            take = min(1024 - self.chunk.length(), len(view))
            self.chunk.update(view[:take])
            view = view[take:]

    def hexdigest(self):
        out = self.chunk.output()
        for left in reversed(self.stack):
            out = _parent(left, out.chaining_value())
        return out.root_hex()


def _hash_py(path):
    h = Blake3Py()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _pick_hasher():
    """The fastest available: the `blake3` module, then the `b3sum` tool, then the pure Python code above."""
    try:
        import blake3  # type: ignore

        def fast(path):
            h = blake3.blake3()
            with open(path, "rb") as f:
                while True:
                    b = f.read(1 << 20)
                    if not b:
                        break
                    h.update(b)
            return h.hexdigest()

        return fast, "blake3 module"
    except ImportError:
        pass
    exe = shutil.which("b3sum")
    if exe:
        def tool(path):
            r = subprocess.run([exe, "--no-names", str(path)], capture_output=True, text=True, timeout=3600)
            if r.returncode != 0 or len(r.stdout.strip()) != 64:
                raise OSError("b3sum failed")
            return r.stdout.strip()

        return tool, "b3sum"
    return _hash_py, "pure Python (slow on large folders)"


# ---------------------------------------------------------------------------------------------- scan

def norm(rel):
    """Names compare equal whatever the Unicode form the disk stores (the Mac's disk decomposes, the server keeps what it was given)."""
    return unicodedata.normalize("NFC", rel)


def is_placeholder(path, st, stub_suffixes=()):
    """True when the file's bytes are not on this disk (the system cloud service keeps only a stub), so it cannot be hashed."""
    if getattr(st, "st_flags", 0) & SF_DATALESS:
        return True
    return any(os.path.basename(path).endswith(s) for s in stub_suffixes)


def write_private(path, obj):
    """A file only its owner can read: it holds names."""
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(data)
    os.chmod(path, 0o600)


def scan(root, hasher, stub_suffixes=(), include_junk=False, progress=None):
    files, placeholders, unreadable, skipped = [], [], [], 0
    for cur, dirs, names in os.walk(root, followlinks=False):
        skipped += sum(1 for d in dirs if os.path.islink(os.path.join(cur, d)))   # a link to a folder is not followed
        dirs.sort()
        for n in sorted(names):
            p = os.path.join(cur, n)
            rel = norm(os.path.relpath(p, root).replace(os.sep, "/"))
            if not include_junk and n in JUNK:
                skipped += 1
                continue
            try:
                st = os.lstat(p)
            except OSError:
                unreadable.append(rel)
                continue
            if not stat.S_ISREG(st.st_mode):
                skipped += 1      # links, sockets: not content
                continue
            if is_placeholder(p, st, stub_suffixes):
                placeholders.append(rel)
                continue
            try:
                h = hasher(p)
            except OSError:
                unreadable.append(rel)
                continue
            files.append({"path": rel, "size": st.st_size, "hash": h})
            if progress:
                progress(len(files))
    return {
        "version": VERSION, "algo": "blake3", "count": len(files), "bytes": sum(f["size"] for f in files),
        "files": files, "placeholders": placeholders, "unreadable": unreadable, "skipped": skipped,
    }


# ---------------------------------------------------------------------------------------------- compare

def compare(manifest, tree):
    """Both are `{"files": [{"path", "size", "hash"}]}`. Returns the lists of paths for the report."""
    mine = {norm(f["path"]): f for f in manifest["files"]}
    theirs = {norm(f["path"]): f for f in tree["files"]}
    missing = sorted(p for p in mine if p not in theirs)
    extra = sorted(p for p in theirs if p not in mine)
    differing, unverified = [], []
    for p, f in mine.items():
        t = theirs.get(p)
        if t is None:
            continue
        if not t.get("hash"):
            unverified.append(p)
        elif t["hash"].lower() != f["hash"].lower() or int(t["size"]) != int(f["size"]):
            differing.append(p)
    return {
        "missing": missing, "extra": extra, "differing": sorted(differing), "unverified": sorted(unverified),
        "placeholders": sorted(manifest.get("placeholders", [])), "unreadable": sorted(manifest.get("unreadable", [])),
    }


def verdict(result, strict_extra=False):
    bad = [k for k in ("missing", "differing", "placeholders", "unverified", "unreadable") if result[k]]
    if strict_extra and result["extra"]:
        bad.append("extra")
    return not bad


# ---------------------------------------------------------------------------------------------- server (GET only)

class ServerError(Exception):
    pass


def read_token(token_file=None, environ=os.environ):
    if token_file:
        st = os.stat(token_file)
        if st.st_mode & 0o077:
            raise ServerError("the token file must be readable by its owner only (chmod 600)")
        with open(token_file, encoding="utf-8") as f:
            t = f.read().strip()
    else:
        t = environ.get("ERI_FILES_TOKEN", "").strip()
    if not t:
        raise ServerError("no token: set ERI_FILES_TOKEN or pass --token-file")
    return t


def _check_url(server, allow_plain_http):
    u = urllib.parse.urlparse(server)
    if u.scheme == "https":
        return
    loopback = (u.hostname or "") in ("localhost", "127.0.0.1", "::1")
    if u.scheme == "http" and (loopback or allow_plain_http):
        return
    raise ServerError("plain http would send the token in the clear: use https")


def fetch_tree(server, space, token, allow_plain_http=False, opener=None, page=500):
    """Walk the space with `GET /v1/files/{space}/tree` (read only) and return `{"files": [...]}` with paths relative to the root."""
    _check_url(server, allow_plain_http)
    opener = opener or urllib.request.urlopen
    base = server.rstrip("/") + "/v1/files/" + urllib.parse.quote(space, safe="")

    def get(params):
        url = base + "/tree?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/json"}, method="GET")
        try:
            with opener(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise ServerError("the server answered HTTP %d" % e.code) from None
        except (urllib.error.URLError, OSError, ValueError):
            raise ServerError("the server could not be reached or answered something unreadable") from None

    files, todo = [], [("", None)]       # (relative prefix, folder id; None = the root)
    while todo:
        prefix, folder = todo.pop()
        after = None
        while True:
            q = {"limit": page}
            if folder:
                q["parent"] = folder
            if after:
                q["after"] = after
            j = get(q)
            for it in j.get("items", []):
                rel = prefix + it["name"]
                if it.get("is_dir"):
                    todo.append((rel + "/", it["id"]))
                else:
                    files.append({"path": rel, "size": int(it.get("size") or 0), "hash": it.get("hash") or ""})
            after = j.get("next")
            if not after:
                break
    return {"files": files}


# ---------------------------------------------------------------------------------------------- command line

def _load(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d, dict) or not isinstance(d.get("files"), list):
        raise ValueError("not a manifest or tree file")
    return d


def cmd_scan(a):
    out, err = sys.stdout, sys.stderr
    if not os.path.isdir(a.dir):
        print("error: not a folder", file=err)
        return 2
    hasher, how = _pick_hasher()
    print("hashing with: " + how, file=err)
    m = scan(a.dir, hasher, a.stub_suffix or (), a.include_junk)
    print("files: %d  bytes: %d  placeholders: %d  unreadable: %d  skipped: %d"
          % (m["count"], m["bytes"], len(m["placeholders"]), len(m["unreadable"]), m["skipped"]), file=out)
    if a.dry_run:
        print("dry run: no manifest written", file=out)
    else:
        write_private(a.out, m)
        print("manifest written (mode 0600)", file=out)
    if m["placeholders"]:
        print("WARNING: %d placeholder file(s) are not on this disk and cannot be hashed: download them first" % len(m["placeholders"]), file=out)
    return 0


def cmd_compare(a):
    out, err = sys.stdout, sys.stderr
    try:
        manifest = _load(a.manifest)
        if a.tree_file:
            tree = _load(a.tree_file)
        else:
            if not (a.server and a.space):
                print("error: give --tree-file, or --server and --space", file=err)
                return 2
            tree = fetch_tree(a.server, a.space, read_token(a.token_file), a.allow_plain_http)
            if a.save_tree:
                write_private(a.save_tree, tree)
    except (ServerError, OSError, ValueError) as e:
        print("error: %s" % e, file=err)
        return 2
    r = compare(manifest, tree)
    ok = verdict(r, a.strict_extra)
    print("local files: %d  bytes: %d" % (len(manifest["files"]), sum(f["size"] for f in manifest["files"])), file=out)
    print("space files: %d  bytes: %d" % (len(tree["files"]), sum(int(f["size"]) for f in tree["files"])), file=out)
    for k in ("missing", "differing", "extra", "placeholders", "unverified", "unreadable"):
        print("%s: %d" % (k, len(r[k])), file=out)
    if r["placeholders"]:
        print("WARNING: placeholder files cannot be hashed; download them and scan again", file=out)
    if r["extra"] and not a.strict_extra:
        print("note: files only in the space do not fail the check (they may come from other devices)", file=out)
    if a.report:
        write_private(a.report, r)
        print("report with names written (mode 0600)", file=out)
    print("VERDICT: " + ("PASS" if ok else "NOT PASS"), file=out)
    return 0 if ok else 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="hash a folder into a manifest")
    s.add_argument("dir")
    s.add_argument("--out", default="manifest.json")
    s.add_argument("--dry-run", action="store_true", help="count and hash, write nothing")
    s.add_argument("--stub-suffix", action="append", help="a file-name suffix that marks a placeholder (repeatable)")
    s.add_argument("--include-junk", action="store_true", help="do not skip .DS_Store")
    c = sub.add_parser("compare", help="compare a manifest with the tree of a space (read only)")
    c.add_argument("manifest")
    c.add_argument("--server")
    c.add_argument("--space")
    c.add_argument("--token-file")
    c.add_argument("--tree-file", help="a saved tree listing instead of the network")
    c.add_argument("--save-tree", help="write the fetched listing here (mode 0600)")
    c.add_argument("--report", help="write the names of every difference here (mode 0600)")
    c.add_argument("--strict-extra", action="store_true", help="files only in the space also fail the check")
    c.add_argument("--allow-plain-http", action="store_true")
    a = p.parse_args(argv)
    return cmd_scan(a) if a.cmd == "scan" else cmd_compare(a)


if __name__ == "__main__":
    sys.exit(main())
