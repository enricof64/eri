# SPDX-License-Identifier: MPL-2.0
"""Shared read-only toolchain cache for the sandboxes (SPEC §135).

The operator fills a host directory (CODE_TOOLCHAINS_DIR) with
`scripts/toolchains_fill.py`: JDKs, the Android SDK, Gradle distributions and
a warm dependency cache, Node, Python, Go, Rust and a few CLIs. Its layout:

    <dir>/store/<item>-<key>/   immutable items (never modified once complete)
    <dir>/gens/<id>/            a view: relative symlinks into store/ + bin/
    <dir>/current -> gens/<id>  swapped atomically (rename over the symlink)

Every sandbox gets `<dir>` bind-mounted READ-ONLY at /opt/eri-toolchains (a
session cannot poison another one) plus a per-session WRITABLE cache dir
(`<state>/sessions/<sid>/cache`) at ~/.cache, and environment variables that
point the tools at the read-only part first:

    JDK      JAVA_HOME = jdk/default, ERI_JDK_<n> / JAVA_HOME_<n>_X64 per major
    Android  ANDROID_HOME = ANDROID_SDK_ROOT = android-sdk (read-only)
    Gradle   GRADLE_USER_HOME = ~/.cache/gradle (writable), GRADLE_RO_DEP_CACHE
             = gradle/ro-cache (Gradle's read-only dependency cache); the
             wrapper finds the cached distributions through per-session links
    npm      npm_config_cache = ~/.cache/npm, seeded once per session with a
             copy of node/npm-cache, npm_config_prefer_offline=true
    Python   python3.X on PATH (uv and pip find them), UV_CACHE_DIR writable,
             UV_FIND_LINKS / PIP_FIND_LINKS = python/wheels
    Go       GOPROXY = file://…/go/proxy first, GOPATH writable
    Swift    swift/root/usr/bin on PATH (xtool is in bin/); the iOS SDK is the item `ios-sdk`
    Rust     the stable toolchain's bin on PATH, CARGO_HOME writable (links
             with the C toolchain baked into the code-sandbox image itself,
             not this mount: rustup's minimal profile ships no linker)

Only what exists is wired (the runner looks at the directory, which it sees
read-only at CODE_TOOLCHAINS_RUNNER_DIR, default = the host path). A missing
or empty directory = feature off: the sandbox starts exactly as before.
A tool missing from the cache is downloaded by the session into its writable
area, as before; `misses()` spots those downloads in the tool output so the
operator can extend the manifest (`toolchain-misses.jsonl` in the state dir).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from typing import Iterable, List, Optional, Set, Tuple

from .config import Settings

log = logging.getLogger("code_runner.toolchains")

MOUNT = "/opt/eri-toolchains"
CURRENT = f"{MOUNT}/current"
CACHE = "/home/agent/.cache"            # = sandbox.HOME + "/.cache"
LOCK_FILE = "eri-toolchains.json"
MISSES_FILE = "toolchain-misses.jsonl"

_warned: Set[str] = set()


@dataclass(frozen=True)
class View:
    """What the current generation offers (runner-side scan)."""
    generation: str = ""
    jdks: Tuple[int, ...] = ()
    jdk_default: Optional[int] = None
    android: bool = False
    gradle: Tuple[str, ...] = ()
    gradle_default: str = ""
    gradle_ro_cache: bool = False
    node: Tuple[int, ...] = ()
    node_default: Optional[int] = None
    npm_seed: bool = False
    npm_seed_bytes: int = 0
    pythons: Tuple[str, ...] = ()
    wheels: bool = False
    go: bool = False
    go_proxy: bool = False
    rust: bool = False
    swift: bool = False
    bin: bool = False


def _ver_key(v: str) -> Tuple[int, ...]:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v))


def _subdirs(path: str) -> List[str]:
    try:
        return sorted(n for n in os.listdir(path) if n != "default" and os.path.isdir(os.path.join(path, n)))
    except OSError:
        return []


def _default(path: str) -> str:
    """The target name of a `default` sibling link (`jdk/default -> 21`)."""
    try:
        return os.path.basename(os.readlink(os.path.join(path, "default")).rstrip("/"))
    except OSError:
        return ""


def runner_dir(s: Settings) -> str:
    return (s.toolchains_runner_dir or s.toolchains_dir).rstrip("/")


def view(s: Settings) -> Optional[View]:
    """The current generation, or None = feature off (unset, missing, empty)."""
    if not s.toolchains_dir:
        return None
    cur = os.path.join(runner_dir(s), "current")
    if not os.path.isdir(cur):
        if cur not in _warned:
            _warned.add(cur)
            log.warning("toolchains: CODE_TOOLCHAINS_DIR is set but %s is missing: shared toolchains off", cur)
        return None
    lock = {}
    try:
        with open(os.path.join(cur, LOCK_FILE), encoding="utf-8") as f:
            lock = json.load(f)
    except (OSError, ValueError):
        pass
    jdks = tuple(sorted(int(n) for n in _subdirs(os.path.join(cur, "jdk")) if n.isdigit()
                        and os.path.isfile(os.path.join(cur, "jdk", n, "bin", "java"))))
    d = _default(os.path.join(cur, "jdk"))
    jdk_default = int(d) if d.isdigit() and int(d) in jdks else (jdks[-1] if jdks else None)
    gradle = tuple(sorted((n for n in _subdirs(os.path.join(cur, "gradle", "dists"))
                           if os.path.isfile(os.path.join(cur, "gradle", "dists", n, "bin", "gradle"))),
                          key=_ver_key))
    gd = os.path.basename(_default(os.path.join(cur, "gradle")))
    node = tuple(sorted(int(n) for n in _subdirs(os.path.join(cur, "node")) if n.isdigit()
                        and os.path.isfile(os.path.join(cur, "node", n, "bin", "node"))))
    nd = _default(os.path.join(cur, "node"))
    pythons = tuple(sorted((n for n in _subdirs(os.path.join(cur, "python")) if re.fullmatch(r"\d+\.\d+", n)),
                           key=_ver_key))
    items = lock.get("items") if isinstance(lock.get("items"), dict) else {}
    npm_bytes = int((items.get("npm-cache") or {}).get("size_bytes") or 0)
    return View(
        generation=str(lock.get("generation") or os.path.basename(os.path.realpath(cur))),
        jdks=jdks, jdk_default=jdk_default,
        android=os.path.isdir(os.path.join(cur, "android-sdk", "platform-tools"))
        or os.path.isdir(os.path.join(cur, "android-sdk", "platforms")),
        gradle=gradle, gradle_default=gd if gd in gradle else (gradle[-1] if gradle else ""),
        gradle_ro_cache=os.path.isdir(os.path.join(cur, "gradle", "ro-cache", "modules-2")),
        node=node, node_default=int(nd) if nd.isdigit() and int(nd) in node else (node[-1] if node else None),
        npm_seed=os.path.isdir(os.path.join(cur, "node", "npm-cache")), npm_seed_bytes=npm_bytes,
        pythons=pythons,
        wheels=os.path.isdir(os.path.join(cur, "python", "wheels")),
        go=os.path.isfile(os.path.join(cur, "go", "root", "bin", "go")),
        go_proxy=os.path.isdir(os.path.join(cur, "go", "proxy")),
        rust=os.path.isfile(os.path.join(cur, "rust", "toolchain", "bin", "cargo")),
        swift=os.path.isfile(os.path.join(cur, "swift", "root", "usr", "bin", "swift")),
        bin=os.path.isdir(os.path.join(cur, "bin")),
    )


def env(s: Settings, v: View) -> List[str]:
    """`K=V` pairs for the sandbox. The image's PATH comes first (Pi runs on
    the image's node; the image's python3 stays the default)."""
    c = CURRENT
    path = [s.sandbox_base_path]
    if v.bin:
        path.append(f"{c}/bin")
    if v.jdk_default is not None:
        path.append(f"{c}/jdk/default/bin")
    if v.gradle:
        path.append(f"{c}/gradle/default/bin")
    if v.android:
        path += [f"{c}/android-sdk/cmdline-tools/latest/bin", f"{c}/android-sdk/platform-tools"]
    if v.node_default is not None:
        path.append(f"{c}/node/default/bin")
    if v.go:
        path.append(f"{c}/go/root/bin")
    if v.rust:
        path.append(f"{c}/rust/toolchain/bin")
    if v.swift:
        path.append(f"{c}/swift/root/usr/bin")
    path += [f"{CACHE}/go/bin", f"{CACHE}/cargo/bin", f"{CACHE}/npm-global/bin"]
    out = [f"PATH={':'.join(path)}", f"ERI_TOOLCHAINS={c}", f"XDG_CACHE_HOME={CACHE}",
           f"GRADLE_USER_HOME={CACHE}/gradle", f"npm_config_cache={CACHE}/npm",
           "npm_config_prefer_offline=true", f"npm_config_prefix={CACHE}/npm-global",
           f"npm_config_store_dir={CACHE}/pnpm-store", f"UV_CACHE_DIR={CACHE}/uv",
           f"PIP_CACHE_DIR={CACHE}/pip", f"GOPATH={CACHE}/go", f"GOCACHE={CACHE}/go-build",
           # /tmp is a noexec tmpfs: `go run`/`go test` binaries go to disk
           f"GOTMPDIR={CACHE}/go-tmp",
           f"CARGO_HOME={CACHE}/cargo"]
    if v.jdk_default is not None:
        out.append(f"JAVA_HOME={c}/jdk/default")
        for n in v.jdks:
            out += [f"ERI_JDK_{n}={c}/jdk/{n}", f"JAVA_HOME_{n}_X64={c}/jdk/{n}"]
    if v.android:
        out += [f"ANDROID_HOME={c}/android-sdk", f"ANDROID_SDK_ROOT={c}/android-sdk"]
    if v.gradle_ro_cache:
        out.append(f"GRADLE_RO_DEP_CACHE={c}/gradle/ro-cache")
    if v.wheels:
        out += [f"UV_FIND_LINKS={c}/python/wheels", f"PIP_FIND_LINKS={c}/python/wheels"]
    if v.go_proxy:
        out.append(f"GOPROXY=file://{c}/go/proxy,https://proxy.golang.org,direct")
    return out


def docker_args(s: Settings, v: View, cache_host_dir: str) -> List[str]:
    """The extra `docker run` flags: the read-only mount, the per-session
    writable cache, the environment."""
    argv = ["-v", f"{s.toolchains_dir.rstrip('/')}:{MOUNT}:ro", "-v", f"{cache_host_dir}:{CACHE}:rw"]
    for e in env(s, v):
        argv += ["-e", e]
    return argv


# ── the per-session writable cache ──────────────────────────────────────────

def wrapper_hash(url: str) -> str:
    """The directory name the Gradle wrapper uses for a distribution URL
    (PathAssembler: MD5 of the URI string, base 36)."""
    n = int.from_bytes(hashlib.md5(url.encode("utf-8")).digest(), "big")
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while n:
        n, r = divmod(n, 36)
        out = digits[r] + out
    return out or "0"


def _wrapper_urls(version: str) -> List[Tuple[str, str]]:
    """(dist name, URL) pairs a project's gradle-wrapper.properties may name."""
    out = []
    for flavour in ("bin", "all"):
        name = f"gradle-{version}-{flavour}"
        out.append((name, f"https://services.gradle.org/distributions/{name}.zip"))
    return out


def _chown(paths: Iterable[str], s: Settings) -> None:
    if os.geteuid() != 0:
        return
    for p in paths:
        try:
            os.lchown(p, s.file_uid, s.file_gid)
        except OSError:
            pass


def _mkdirs(path: str, s: Settings, top: str) -> None:
    """mkdir -p, handing every created level (up to `top`) to the share uid."""
    created = []
    p = path
    while not os.path.isdir(p) and p.startswith(top):
        created.append(p)
        p = os.path.dirname(p)
    os.makedirs(path, exist_ok=True)
    _chown(reversed(created), s)


def prepare_cache(s: Settings, v: View, cache_dir: str) -> None:
    """Create/refresh the session's writable cache (runner side). Idempotent;
    cheap after the first call (the npm seed is copied once)."""
    top = os.path.dirname(cache_dir)
    _mkdirs(cache_dir, s, top)
    for sub in ("gradle", "npm", "uv", "pip", "go", "go-tmp", "cargo", "npm-global", "pnpm-store"):
        _mkdirs(os.path.join(cache_dir, sub), s, top)
    gh = os.path.join(cache_dir, "gradle")
    if v.jdks:
        props = os.path.join(gh, "gradle.properties")
        paths = ",".join(f"{CURRENT}/jdk/{n}" for n in v.jdks)
        lines = []
        try:
            with open(props, encoding="utf-8") as f:
                lines = [ln for ln in f.read().splitlines()
                         if not ln.startswith("org.gradle.java.installations.paths=")]
        except OSError:
            pass
        lines.append(f"org.gradle.java.installations.paths={paths}")
        with open(props, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        _chown([props], s)
    # The wrapper locks <dist>.zip.lck before looking at the dist, so the dist
    # dir must be writable: a per-session dir holding a link to the read-only
    # distribution and the `.ok` marker that says "already unpacked".
    for ver in v.gradle:
        for name, url in _wrapper_urls(ver):
            d = os.path.join(gh, "wrapper", "dists", name, wrapper_hash(url))
            _mkdirs(d, s, top)
            link = os.path.join(d, f"gradle-{ver}")
            target = f"{CURRENT}/gradle/dists/{ver}"
            if os.path.islink(link) and os.readlink(link) != target:
                os.remove(link)
            if not os.path.lexists(link):
                os.symlink(target, link)
                _chown([link], s)
            ok = os.path.join(d, f"{name}.zip.ok")
            if not os.path.exists(ok):
                open(ok, "w").close()
                _chown([ok], s)
    npm = os.path.join(cache_dir, "npm")
    marker = os.path.join(cache_dir, ".npm-seeded")
    seed = os.path.join(runner_dir(s), "current", "node", "npm-cache")
    if v.npm_seed and not os.path.exists(marker):
        if v.npm_seed_bytes > s.toolchains_npm_seed_mb * 1024 * 1024:
            log.info("toolchains: npm seed of %d MB over CODE_TOOLCHAINS_NPM_SEED_MB, not copied",
                     v.npm_seed_bytes // (1024 * 1024))
        else:
            shutil.copytree(seed, npm, symlinks=True, dirs_exist_ok=True)
            if os.geteuid() == 0:
                for dirpath, dirnames, filenames in os.walk(npm):
                    _chown([dirpath] + [os.path.join(dirpath, x) for x in dirnames + filenames], s)
        open(marker, "w").close()


# ── the agent's guidance ────────────────────────────────────────────────────

def _span(xs: Iterable[object]) -> str:
    return "/".join(str(x) for x in xs)


def note(v: View) -> str:
    c = CURRENT
    have = []
    if v.jdks:
        have.append(f"JDK {_span(v.jdks)} (JAVA_HOME = JDK {v.jdk_default}; for one command pick another with "
                    f"`JAVA_HOME=$ERI_JDK_{v.jdks[0]} ./gradlew …`; Gradle toolchains already see all of them)")
    if v.android:
        have.append("the Android SDK (ANDROID_HOME, read-only: platforms and build-tools are preinstalled, "
                    "sdkmanager cannot add packages there)")
    if v.gradle:
        have.append(f"Gradle {_span(v.gradle)} (`gradle` = {v.gradle_default}; ./gradlew finds these "
                    "distributions without downloading)"
                    + ("; a read-only dependency cache via GRADLE_RO_DEP_CACHE" if v.gradle_ro_cache else ""))
    if v.node:
        have.append(f"Node {_span(v.node)} in {c}/node/<major>/bin (with npm, pnpm, yarn; `node` stays the "
                    "image's own)" + ("; npm prefers its warm offline cache" if v.npm_seed else ""))
    if v.pythons:
        have.append(f"Python {_span(v.pythons)} as python3.X on PATH (uv/pip find them: `uv venv -p 3.12`)"
                    + ("; common wheels via UV_FIND_LINKS/PIP_FIND_LINKS" if v.wheels else ""))
    if v.go:
        have.append("Go" + (" (GOPROXY reads the local module cache first)" if v.go_proxy else ""))
    if v.rust:
        have.append("Rust stable (cargo, rustc on PATH)")
    if not have:
        return ""
    return ("Toolchains: a shared read-only cache is mounted at " + c + " and the environment already points "
            "at it: " + "; ".join(have) + ". Use these before downloading anything, and never install a JDK, "
            "Android SDK, Gradle, Node, Python, Go or Rust into /work. Writable per-session caches live "
            "under ~/.cache (GRADLE_USER_HOME, npm, uv, pip, Go, Cargo). /opt/eri-toolchains is read-only: "
            "when something is missing, download it into ~/.cache (never /work) and say in your final answer "
            "which toolchain or dependency was missing, so the owner can add it to the shared cache.")


# ── toolchain misses ────────────────────────────────────────────────────────

_OUTPUT_MISSES: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("gradle-dist", re.compile(r"Downloading https://services\.gradle\.org/distributions/(gradle-[\w.\-]+?)\.zip")),
    ("maven", re.compile(r"Could not (?:resolve|find|GET)[^\n]*?\b([\w.\-]+:[\w.\-]+:[\w.\-+\[\]]+)")),
    ("android-sdk", re.compile(r"Failed to find (?:Build Tools? revision|Platform SDK with path:|target with hash string)"
                               r" '?([\w.;\-]+)")),
    ("android-sdk", re.compile(r"(?:Installing|Downloading) (?:Android SDK )?(Build-Tools [\d.]+|"
                               r"SDK Platform [\w.\-]+|Android SDK Platform [\w.\-]+)")),
    ("go-module", re.compile(r"go: downloading (\S+ v\S+)")),
    ("python", re.compile(r"Downloading (cpython-[\d.]+)")),
    ("pypi", re.compile(r"No matching distribution found for ([\w.\-\[\]<>=!~,]+)")),
    ("pypi", re.compile(r"Because ([\w.\-]+) was not found in the (?:package registry|provided package locations)")),
    ("npm", re.compile(r"request to https://registry\.npmjs\.org/(\S+?) failed")),
    ("npm", re.compile(r"ENOTCACHED[^\n]*?(?:request to )?https://registry\.npmjs\.org/(\S+)")),
    ("rust", re.compile(r"info: (?:syncing channel updates for|downloading component) '([^']+)'")),
    ("crate", re.compile(r"^\s*Downloaded (\S+ v\S+)", re.MULTILINE)),
)

_COMMAND_MISSES: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("android-sdk", re.compile(r"sdkmanager\b[^\n|;&]*?[\"']?((?:platforms|build-tools|ndk|cmake|"
                               r"platform-tools|cmdline-tools)(?:;[\w.\-]+)?)")),
    ("jdk", re.compile(r"https?://(?:api\.adoptium\.net|github\.com/adoptium|download\.java\.net|"
                       r"corretto\.aws|cdn\.azul\.com|download\.oracle\.com)\S*")),
    ("android-sdk", re.compile(r"https?://dl\.google\.com/android/repository/\S+")),
    ("gradle-dist", re.compile(r"https?://services\.gradle\.org/distributions/\S+")),
    ("node", re.compile(r"https?://nodejs\.org/dist/\S+")),
    ("go", re.compile(r"https?://(?:go\.dev|golang\.org|dl\.google\.com/go)/dl\S*|https?://dl\.google\.com/go/\S+")),
    ("rust", re.compile(r"https?://(?:sh\.rustup\.rs|static\.rust-lang\.org)\S*")),
    ("python", re.compile(r"uv python install\s+([\w.\- ]+)")),
)

MAX_MISSES = 50


def misses(command: str, output: str) -> List[Tuple[str, str]]:
    """(tool, item) pairs of what a bash step had to download or could not
    find. Heuristic, deduplicated, in order of appearance."""
    out: List[Tuple[str, str]] = []
    seen = set()
    for text, table in ((command or "", _COMMAND_MISSES), (output or "", _OUTPUT_MISSES)):
        for tool, rx in table:
            for m in rx.finditer(text):
                item = (m.group(1) if m.groups() else m.group(0)).strip().strip("'\"").rstrip(".,;:)")[:200]
                if (tool, item) not in seen:
                    seen.add((tool, item))
                    out.append((tool, item))
    return out[:MAX_MISSES]


def record_misses(s: Settings, sid: str, found: List[Tuple[str, str]]) -> None:
    """One log line per miss + a JSON line in <state>/toolchain-misses.jsonl."""
    if not found:
        return
    now = time.time()
    try:
        with open(os.path.join(s.state_dir, MISSES_FILE), "a", encoding="utf-8") as f:
            for tool, item in found:
                log.info("toolchain miss: session=%s tool=%s item=%s", sid[:12], tool, item)
                f.write(json.dumps({"ts": round(now, 3), "session": sid[:12], "tool": tool, "item": item}) + "\n")
    except OSError as e:
        log.warning("toolchain miss log not written: %s", e)
