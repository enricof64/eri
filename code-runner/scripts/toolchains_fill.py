#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Fill the shared read-only toolchain cache of ERI Code (SPEC §135).

Run by the OPERATOR on the host, in a throwaway container with a normal
network (never inside a sandbox), e.g. with the code-sandbox image:

    docker run --rm -v <toolchains parent>:/out \\
      -v <repo>/code-runner:/filler:ro <code-sandbox image> \\
      python3 /filler/scripts/toolchains_fill.py --root /out/tc \\
        --manifest /filler/toolchains/toolchains.yaml --accept-android-licenses

Layout written under --root (code_runner/toolchains.py reads it):

    store/<item>-<key>/    one immutable item per (tool, resolved version);
                           built in store/.tmp-*, renamed when complete
    gens/<id>/             a view of relative symlinks into store/ + bin/ +
                           eri-toolchains.json (items, versions, sizes)
    current -> gens/<id>   swapped atomically (symlink + rename)

Idempotent: an item whose key (resolved version, URL, checksum, options)
already exists is not downloaded again. Warm caches (Gradle dependencies,
npm, wheels, Go modules) are rebuilt incrementally: copied from the
previous item, topped up, published as a new item. Running sandboxes keep
seeing complete files: nothing in store/ is modified in place, and the
previous generations stay until --keep newer ones exist.

Needs: Python 3.10+ with PyYAML, `cp`, network. Writes only under --root
(and a temporary work dir, --work, default <root>/.work).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

ARCH = "x64"
UA = "eri-toolchains-fill/1"
DIST_GRADLE = "https://services.gradle.org"
ANDROID_REPO = "https://dl.google.com/android/repository/"
PRERELEASE = re.compile(r"(?i)[.\-_](alpha|beta|rc|cr|m|eap|dev|snapshot|preview|pre)[.\-_]?\d*")


class FillError(Exception):
    pass


# ── manifest ────────────────────────────────────────────────────────────────

@dataclass
class Manifest:
    jdk_versions: List[int] = field(default_factory=list)
    jdk_default: Optional[int] = None
    android_packages: List[str] = field(default_factory=list)
    android_cmdline: str = "latest"
    gradle_versions: List[str] = field(default_factory=list)
    gradle_default: str = ""
    gradle_warm_jvm: List[str] = field(default_factory=list)
    gradle_warm_android: List[str] = field(default_factory=list)
    gradle_warm_projects: List[str] = field(default_factory=list)
    node_versions: List[int] = field(default_factory=list)
    node_default: Optional[int] = None
    node_globals: List[str] = field(default_factory=list)
    node_warm: List[str] = field(default_factory=list)
    uv: str = ""
    python_versions: List[str] = field(default_factory=list)
    python_wheels: List[str] = field(default_factory=list)
    go_version: str = ""
    go_modules: List[str] = field(default_factory=list)
    rust_channel: str = ""
    rust_components: List[str] = field(default_factory=list)
    rust_targets: List[str] = field(default_factory=list)
    cli: Dict[str, Dict[str, str]] = field(default_factory=dict)
    swift_version: str = ""
    swift_platform: str = "debian12"
    swift_sha256: str = ""
    xtool_version: str = ""


def _strs(v: Any, what: str) -> List[str]:
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, (str, int, float)) for x in v):
        raise FillError(f"{what} must be a list of strings")
    return [str(x).strip() for x in v if str(x).strip()]


def _ints(v: Any, what: str) -> List[int]:
    out = []
    for x in _strs(v, what):
        if not x.isdigit():
            raise FillError(f"{what}: {x!r} is not a major version number")
        out.append(int(x))
    return out


def _sec(d: Dict[str, Any], key: str) -> Dict[str, Any]:
    v = d.get(key) or {}
    if not isinstance(v, dict):
        raise FillError(f"{key} must be a mapping")
    return v


_COORD = re.compile(r"^[\w.\-]+:[\w.\-]+(:[\w.\-+\[\],()]+)?$")
_PKG = re.compile(r"^[\w.\-]+(;[\w.\-]+)*$")


def parse_manifest(data: Any) -> Manifest:
    """Validate the YAML document (already loaded) into a Manifest."""
    if not isinstance(data, dict):
        raise FillError("the manifest must be a mapping")
    if data.get("schema") != 1:
        raise FillError("unsupported manifest schema (expected schema: 1)")
    m = Manifest()
    jdk = _sec(data, "jdk")
    if jdk.get("vendor", "temurin") != "temurin":
        raise FillError("jdk.vendor: only temurin is supported")
    m.jdk_versions = _ints(jdk.get("versions"), "jdk.versions")
    if jdk.get("default") is not None:
        m.jdk_default = int(jdk["default"])
        if m.jdk_default not in m.jdk_versions:
            raise FillError("jdk.default must be one of jdk.versions")
    elif m.jdk_versions:
        m.jdk_default = max(m.jdk_versions)
    android = _sec(data, "android")
    m.android_cmdline = str(android.get("cmdline_tools", "latest"))
    m.android_packages = _strs(android.get("packages"), "android.packages")
    for p in m.android_packages:
        if not _PKG.match(p):
            raise FillError(f"android.packages: invalid package {p!r}")
    gradle = _sec(data, "gradle")
    m.gradle_versions = _strs(gradle.get("versions"), "gradle.versions")
    m.gradle_default = str(gradle.get("default") or (m.gradle_versions[0] if m.gradle_versions else ""))
    if m.gradle_default and m.gradle_default not in m.gradle_versions:
        raise FillError("gradle.default must be one of gradle.versions")
    warm = _sec(gradle, "warm")
    m.gradle_warm_jvm = _strs(warm.get("jvm"), "gradle.warm.jvm")
    m.gradle_warm_android = _strs(warm.get("android"), "gradle.warm.android")
    for c in m.gradle_warm_jvm + m.gradle_warm_android:
        if not _COORD.match(c):
            raise FillError(f"gradle.warm: invalid coordinate {c!r}")
    m.gradle_warm_projects = _strs(warm.get("projects"), "gradle.warm.projects")
    node = _sec(data, "node")
    m.node_versions = _ints(node.get("versions"), "node.versions")
    m.node_default = int(node["default"]) if node.get("default") is not None else (
        max(m.node_versions) if m.node_versions else None)
    if m.node_default is not None and m.node_default not in m.node_versions:
        raise FillError("node.default must be one of node.versions")
    m.node_globals = _strs(node.get("globals"), "node.globals")
    m.node_warm = _strs(node.get("warm"), "node.warm")
    py = _sec(data, "python")
    m.uv = str(py.get("uv") or ("latest" if py.get("versions") else ""))
    m.python_versions = _strs(py.get("versions"), "python.versions")
    for v in m.python_versions:
        if not re.fullmatch(r"3\.\d+", v):
            raise FillError(f"python.versions: {v!r} is not 3.X")
    m.python_wheels = _strs(py.get("wheels"), "python.wheels")
    go = _sec(data, "go")
    m.go_version = str(go.get("version") or "")
    m.go_modules = _strs(go.get("modules"), "go.modules")
    rust = _sec(data, "rust")
    m.rust_channel = str(rust.get("channel") or "")
    m.rust_components = _strs(rust.get("components"), "rust.components")
    m.rust_targets = _strs(rust.get("targets"), "rust.targets")
    swift = _sec(data, "swift")
    m.swift_version = str(swift.get("version") or "")
    m.swift_platform = str(swift.get("platform") or "debian12")
    m.swift_sha256 = str(swift.get("sha256") or "").lower()
    if m.swift_version:
        if not re.fullmatch(r"\d+(\.\d+){1,2}", m.swift_version):
            raise FillError(f"swift.version: {m.swift_version!r} is not X.Y[.Z] (it must match the Xcode of the iOS SDK)")
        if not re.fullmatch(r"[0-9a-f]{64}", m.swift_sha256):
            raise FillError("swift.sha256: the pinned SHA-256 of the tarball is required "
                            "(swift.org publishes only a GPG signature: verify it once, pin the hash)")
        if not re.fullmatch(r"[a-z0-9]+", m.swift_platform):
            raise FillError(f"swift.platform: invalid {m.swift_platform!r}")
    xtool = _sec(data, "xtool")
    m.xtool_version = str(xtool.get("version") or "")
    for name, spec in _sec(data, "cli").items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.\-]*", str(name)):
            raise FillError(f"cli: invalid name {name!r}")
        if not isinstance(spec, dict) or not str(spec.get("url", "")).startswith("https://"):
            raise FillError(f"cli.{name}: an https url is required")
        if not (spec.get("sha256") or spec.get("sha256_url")):
            raise FillError(f"cli.{name}: sha256 or sha256_url is required")
        m.cli[str(name)] = {k: str(v) for k, v in spec.items()}
    return m


def load_manifest(path: str) -> Manifest:
    import yaml  # PyYAML: in the code-sandbox image and the CI lock
    with open(path, encoding="utf-8") as f:
        return parse_manifest(yaml.safe_load(f))


# ── store / generations ─────────────────────────────────────────────────────

def key_of(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:12]


def du(path: str) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                st = os.lstat(os.path.join(dirpath, f))
                total += st.st_blocks * 512 if hasattr(st, "st_blocks") else st.st_size
            except OSError:
                pass
    return total


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


class Store:
    """Immutable items + generations under one root."""

    def __init__(self, root: str, log: Callable[[str], None] = print):
        self.root = os.path.abspath(root)
        self.store = os.path.join(self.root, "store")
        self.gens = os.path.join(self.root, "gens")
        self.current = os.path.join(self.root, "current")
        self.log = log
        os.makedirs(self.store, exist_ok=True)
        os.makedirs(self.gens, exist_ok=True)

    def item_dir(self, name: str, key: str) -> str:
        return os.path.join(self.store, f"{name}-{key}")

    def has(self, name: str, key: str) -> bool:
        return os.path.isfile(os.path.join(self.item_dir(name, key), ".eri-item.json"))

    def build(self, name: str, key: str, fn: Callable[[str], Optional[Dict[str, Any]]],
              seed: Optional[str] = None) -> Tuple[str, Dict[str, Any]]:
        """The complete item dir; `fn(tmp)` fills a temporary dir (optionally
        a copy of `seed`), which is renamed into place only when fn returns.
        A failure leaves no item behind."""
        final = self.item_dir(name, key)
        meta_path = os.path.join(final, ".eri-item.json")
        if os.path.isfile(meta_path):
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
            self.log(f"  = {name}: cached ({human(int(meta.get('size_bytes', 0)))})")
            return final, meta
        if os.path.exists(final):                 # half-written by an old version: replace
            shutil.rmtree(final)
        tmp = os.path.join(self.store, f".tmp-{name}-{key}-{os.getpid()}")
        if os.path.exists(tmp):
            shutil.rmtree(tmp)
        if seed and os.path.isdir(seed):
            copy_tree(seed, tmp)
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(tmp, ".eri-item.json"))
        else:
            os.makedirs(tmp)
        t0 = time.monotonic()
        try:
            extra = fn(tmp) or {}
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        meta = {"name": name, "key": key, "created": now_iso(), **extra}
        meta["size_bytes"] = du(tmp)
        with open(os.path.join(tmp, ".eri-item.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        os.rename(tmp, final)
        self.log(f"  + {name}: {human(meta['size_bytes'])} in {time.monotonic() - t0:.0f}s")
        return final, meta

    def current_lock(self) -> Dict[str, Any]:
        try:
            with open(os.path.join(self.current, "eri-toolchains.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def previous_item(self, name: str) -> Optional[str]:
        """The store dir of `name` in the current generation (warm-cache seed)."""
        it = (self.current_lock().get("items") or {}).get(name) or {}
        p = os.path.join(self.store, f"{name}-{it.get('key')}") if it.get("key") else ""
        return p if p and os.path.isdir(p) else None

    def publish(self, links: Dict[str, str], bin_links: Dict[str, str], lock: Dict[str, Any],
                gen_id: Optional[str] = None,
                extras: Optional[Any] = None,
                smoke: Optional[Callable[[str], None]] = None) -> str:
        """Write a new generation and point `current` at it atomically.
        extras: extra files written INTO the generation (the agent catalog).
        smoke: called with the new generation's directory BEFORE `current`
        moves; if it raises, the generation is removed and `current` stays.
        links: view path -> absolute target (a store path, or a view-relative
        `@sibling` link such as jdk/default -> @21); bin_links: bin/<name> ->
        absolute target."""
        gen_id = gen_id or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        final = os.path.join(self.gens, gen_id)
        n = 1
        while os.path.exists(final):
            n += 1
            final = os.path.join(self.gens, f"{gen_id}-{n}")
        gen_id = os.path.basename(final)
        tmp = os.path.join(self.gens, f".tmp-{gen_id}")
        if os.path.exists(tmp):
            shutil.rmtree(tmp)
        os.makedirs(tmp)
        everything = dict(links)
        everything.update({f"bin/{k}": v for k, v in bin_links.items()})
        for rel, target in sorted(everything.items()):
            if rel.startswith("/") or ".." in rel.split("/"):
                raise FillError(f"bad view path {rel!r}")
            link = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(link), exist_ok=True)
            if target.startswith("@"):
                dest = target[1:]
            else:
                if not os.path.abspath(target).startswith(self.root + "/"):
                    raise FillError(f"link target outside the root: {target}")
                # relative to the FINAL location (same depth as tmp)
                dest = os.path.relpath(target, os.path.dirname(os.path.join(final, rel)))
            os.symlink(dest, link)
        os.makedirs(os.path.join(tmp, "bin"), exist_ok=True)
        lock = {**lock, "schema": 1, "generation": gen_id, "created": now_iso()}
        with open(os.path.join(tmp, "eri-toolchains.json"), "w", encoding="utf-8") as f:
            json.dump(lock, f, indent=1, sort_keys=True)
        if callable(extras):               # needs the final generation id
            extras = extras(gen_id)
        for name, text in sorted((extras or {}).items()):
            if "/" in name or name.startswith("."):
                raise FillError(f"bad extra file name {name!r}")
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                f.write(text)
        os.rename(tmp, final)
        if smoke is not None:
            try:
                smoke(final)
            except BaseException:
                shutil.rmtree(final, ignore_errors=True)    # `current` still points at the old one
                raise
        swap_symlink(self.current, os.path.join("gens", gen_id))
        return gen_id

    def generations(self) -> List[str]:
        return sorted(n for n in os.listdir(self.gens) if not n.startswith("."))

    def prune(self, keep: int = 3) -> List[str]:
        """Drop all but the newest `keep` generations (never `current`) and the
        store items no kept generation references. Returns what was removed."""
        removed = []
        cur = os.path.basename(os.path.realpath(self.current)) if os.path.islink(self.current) else ""
        gens = self.generations()
        kept = set(gens[-max(1, keep):]) | ({cur} if cur else set())
        for g in gens:
            if g not in kept:
                shutil.rmtree(os.path.join(self.gens, g), ignore_errors=True)
                removed.append(f"gens/{g}")
        used = set()
        for g in kept:
            try:
                with open(os.path.join(self.gens, g, "eri-toolchains.json"), encoding="utf-8") as f:
                    items = json.load(f).get("items") or {}
            except (OSError, ValueError):
                continue
            used |= {f"{n}-{it.get('key')}" for n, it in items.items()}
        for n in os.listdir(self.store):
            p = os.path.join(self.store, n)
            if n.startswith(".tmp-"):
                if time.time() - os.path.getmtime(p) > 86400:
                    shutil.rmtree(p, ignore_errors=True)
                    removed.append(f"store/{n}")
                continue
            if n not in used:
                shutil.rmtree(p, ignore_errors=True)
                removed.append(f"store/{n}")
        return removed


def swap_symlink(path: str, target: str) -> None:
    """Point the symlink `path` at `target` atomically (rename over it)."""
    tmp = f"{path}.tmp-{os.getpid()}"
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, path)


def copy_tree(src: str, dst: str) -> None:
    """Full copy (never hard links: Gradle and npm update some files in place)."""
    r = subprocess.run(["cp", "-a", "--reflink=auto", src, dst], capture_output=True, text=True)
    if r.returncode != 0:
        shutil.copytree(src, dst, symlinks=True)


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


# ── network ─────────────────────────────────────────────────────────────────

def http_get(url: str, timeout: float = 60) -> bytes:
    last: Optional[Exception] = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (attempt + 1))
    raise FillError(f"GET {url}: {last}")


def http_json(url: str) -> Any:
    return json.loads(http_get(url).decode("utf-8"))


def download(url: str, dest: str, sha256: str = "", sha1: str = "") -> str:
    """Stream `url` to `dest`, verifying the checksum (mandatory)."""
    if not (sha256 or sha1):
        raise FillError(f"no checksum for {url}")
    want = (sha256 or sha1).lower()
    for attempt in range(3):
        h = hashlib.sha256() if sha256 else hashlib.sha1()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
        except Exception as e:  # noqa: BLE001
            if attempt == 2:
                raise FillError(f"download {url}: {e}")
            time.sleep(3 * (attempt + 1))
            continue
        if h.hexdigest() != want:
            os.remove(dest)
            raise FillError(f"checksum mismatch for {url}: {h.hexdigest()} != {want}")
        return dest
    raise FillError(f"download {url} failed")


def sha_from_text(text: str, filename: str = "") -> str:
    """The SHA-256 for `filename` in a `sha256sum`-style file (or the only one)."""
    for line in text.splitlines():
        parts = line.strip().split()
        if not parts or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            continue
        if not filename or len(parts) == 1 or parts[-1].lstrip("*").split("/")[-1] == filename:
            return parts[0].lower()
    raise FillError(f"no SHA-256 for {filename or 'the file'}")


def extract(archive: str, dest: str, strip: int = 0) -> None:
    """Unpack a .tar.gz/.tar.xz/.zip into dest (no absolute or escaping
    member; zip exec bits kept), dropping `strip` leading path components."""
    os.makedirs(dest, exist_ok=True)
    real = os.path.realpath(dest)

    def target(name: str) -> Optional[str]:
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if ".." in parts or name.startswith("/"):
            raise FillError(f"unsafe archive member {name!r}")
        parts = parts[strip:]
        return os.path.join(real, *parts) if parts else None

    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                t = target(info.filename)
                if t is None:
                    continue
                mode = (info.external_attr >> 16) & 0o7777
                is_link = ((info.external_attr >> 16) & 0o170000) == 0o120000
                if info.is_dir():
                    os.makedirs(t, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(t), exist_ok=True)
                if is_link:
                    link = z.read(info).decode()
                    resolved = os.path.normpath(os.path.join(os.path.dirname(t), link))
                    if link.startswith("/") or not resolved.startswith(real + "/"):
                        raise FillError(f"unsafe symlink {info.filename} -> {link}")
                    os.symlink(link, t)
                    continue
                with z.open(info) as src, open(t, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(t, (mode & 0o755) or 0o644)
        return
    with tarfile.open(archive) as tf:
        for member in tf.getmembers():
            t = target(member.name)
            if t is None:
                continue
            if member.issym() or member.islnk():
                link = member.linkname
                base = os.path.dirname(t) if member.issym() else real
                resolved = os.path.realpath(os.path.join(base, link if member.issym()
                                                         else "/".join(link.split("/")[strip:])))
                if not (resolved == real or resolved.startswith(real + "/")):
                    raise FillError(f"unsafe link {member.name} -> {link}")
            if member.isdev() or member.isfifo():
                continue
            member.name = os.path.relpath(t, real)
            if member.islnk():
                member.linkname = "/".join(member.linkname.split("/")[strip:])
            member.mode &= 0o755 if member.isfile() or member.isdir() else 0o777
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            tf.extract(member, real, set_attrs=True, filter="fully_trusted")


def run(argv: List[str], env: Optional[Dict[str, str]] = None, cwd: Optional[str] = None,
        timeout: float = 7200, check: bool = True) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e.update(env or {})
    r = subprocess.run(argv, env=e, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise FillError(f"{' '.join(argv[:4])}… rc={r.returncode}: {(r.stdout + r.stderr)[-1500:]}")
    return r


# ── resolvers (online metadata only) ────────────────────────────────────────

def resolve_jdk(major: int) -> Dict[str, str]:
    url = (f"https://api.adoptium.net/v3/assets/latest/{major}/hotspot?architecture={ARCH}"
           "&image_type=jdk&os=linux&vendor=eclipse")
    data = http_json(url)
    if not data:
        raise FillError(f"Temurin {major}: no release")
    pkg = data[0]["binary"]["package"]
    return {"version": data[0].get("release_name") or data[0]["version"]["semver"],
            "url": pkg["link"], "sha256": pkg["checksum"], "file": pkg["name"]}


def resolve_gradle(version: str) -> Dict[str, str]:
    if version == "latest":
        version = http_json(f"{DIST_GRADLE}/versions/current")["version"]
    url = f"{DIST_GRADLE}/distributions/gradle-{version}-bin.zip"
    sha = http_get(url + ".sha256").decode().strip().split()[0]
    return {"version": version, "url": url, "sha256": sha}


def resolve_node(major: int) -> Dict[str, str]:
    base = f"https://nodejs.org/dist/latest-v{major}.x/"
    sums = http_get(base + "SHASUMS256.txt").decode()
    m = re.search(rf"^([0-9a-f]{{64}})\s+(node-v({major}\.[\d.]+)-linux-{ARCH}\.tar\.gz)$", sums, re.M)
    if not m:
        raise FillError(f"Node {major}: no linux-{ARCH} tarball")
    return {"version": m.group(3), "url": f"https://nodejs.org/dist/v{m.group(3)}/{m.group(2)}",
            "sha256": m.group(1)}


def resolve_go(version: str) -> Dict[str, str]:
    rel = http_json("https://go.dev/dl/?mode=json&include=all" if version != "latest"
                    else "https://go.dev/dl/?mode=json")
    for r in rel:
        if version != "latest" and r["version"] != f"go{version.removeprefix('go')}":
            continue
        if not r.get("stable"):
            continue
        for f in r["files"]:
            if f["os"] == "linux" and f["arch"] == "amd64" and f["kind"] == "archive":
                return {"version": r["version"], "url": "https://go.dev/dl/" + f["filename"],
                        "sha256": f["sha256"]}
    raise FillError(f"Go {version}: not found")


def resolve_uv(version: str) -> Dict[str, str]:
    if version == "latest":
        version = http_json("https://api.github.com/repos/astral-sh/uv/releases/latest")["tag_name"]
    name = "uv-x86_64-unknown-linux-gnu.tar.gz"
    url = f"https://github.com/astral-sh/uv/releases/download/{version}/{name}"
    return {"version": version, "url": url, "sha256": sha_from_text(http_get(url + ".sha256").decode(), name)}


def resolve_rust(channel: str) -> Dict[str, str]:
    toml = http_get(f"https://static.rust-lang.org/dist/channel-rust-{channel}.toml", timeout=120).decode()
    m = re.search(r'\[pkg\.rust\]\s*\nversion = "([^"]+)"', toml)
    if not m:
        raise FillError(f"Rust {channel}: version not found")
    init = "https://static.rust-lang.org/rustup/dist/x86_64-unknown-linux-gnu/rustup-init"
    return {"version": m.group(1).split(" (")[0], "url": init,
            "sha256": sha_from_text(http_get(init + ".sha256").decode())}


def resolve_swift(version: str, platform: str, sha256: str) -> Dict[str, str]:
    """swift.org Linux toolchain. The checksum is PINNED in the manifest (swift.org
    publishes a detached GPG signature, not a hash): whoever bumps the version
    verifies the .sig once and pins the SHA-256."""
    name = f"swift-{version}-RELEASE-{platform}.tar.gz"
    url = f"https://download.swift.org/swift-{version}-release/{platform}/swift-{version}-RELEASE/{name}"
    return {"version": version, "url": url, "sha256": sha256, "file": name}


def resolve_xtool(version: str) -> Dict[str, str]:
    """xtool-org/xtool GitHub release; the checksum is the asset digest the API reports."""
    api = "https://api.github.com/repos/xtool-org/xtool/releases/" + (
        "latest" if version in ("", "latest") else f"tags/{version}")
    rel = http_json(api)
    asset = f"xtool-{'x86_64' if ARCH == 'x64' else ARCH}.AppImage"
    for a in rel.get("assets") or []:
        if a.get("name") == asset:
            digest = str(a.get("digest") or "")
            if not digest.startswith("sha256:"):
                raise FillError(f"xtool {rel.get('tag_name')}: the release API gives no SHA-256 for {asset}")
            return {"version": rel["tag_name"], "url": a["browser_download_url"], "sha256": digest[7:]}
    raise FillError(f"xtool: no {asset} in release {rel.get('tag_name')}")


def resolve_cmdline_tools() -> Dict[str, str]:
    xml = http_get(ANDROID_REPO + "repository2-3.xml", timeout=120)
    root = ET.fromstring(xml)
    best = None
    for pkg in root.iter():
        if not pkg.tag.endswith("remotePackage") or pkg.get("path") != "cmdline-tools;latest":
            continue
        chan = pkg.find("channelRef")
        if chan is not None and chan.get("ref") != "channel-0":
            continue
        for arch in pkg.iter():
            if not arch.tag.endswith("archive"):
                continue
            hos = [e.text for e in arch.iter() if e.tag.endswith("host-os")]
            if hos and hos[0] != "linux":
                continue
            comp = [e for e in arch.iter() if e.tag.endswith("complete")][0]
            url = [e.text for e in comp.iter() if e.tag.endswith("url")][0]
            sha1 = [e.text for e in comp.iter() if e.tag.endswith("checksum")][0]
            revision = [e for e in pkg if e.tag.endswith("revision")]
            rev = ".".join(e.text for e in (list(revision[0]) if revision else []) if e.text)
            best = {"version": rev, "url": ANDROID_REPO + url, "sha1": sha1}
    if not best:
        raise FillError("Android cmdline-tools;latest not found in the repository XML")
    return best


# ── installers ──────────────────────────────────────────────────────────────

class Filler:
    def __init__(self, store: Store, work: str, accept_licenses: bool = False, dry_run: bool = False,
                 warm: bool = True, log: Callable[[str], None] = print):
        self.st = store
        self.work = work
        self.accept_licenses = accept_licenses
        self.dry = dry_run
        self.warm = warm
        self.log = log
        self.items: Dict[str, Dict[str, Any]] = {}     # name -> lock entry
        self.links: Dict[str, str] = {}
        self.bin: Dict[str, str] = {}
        self.paths: Dict[str, str] = {}                 # name -> store dir (for later steps)

    def _keep(self, name: str, path: str, meta: Dict[str, Any], version: str = "") -> str:
        self.items[name] = {"key": meta["key"], "version": version or meta.get("version", ""),
                            "size_bytes": int(meta.get("size_bytes", 0))}
        self.paths[name] = path
        return path

    def _plan(self, name: str, info: Dict[str, Any]) -> bool:
        if self.dry:
            self.log(f"  ? {name}: {info.get('version', '')} {info.get('url', '')}")
            self.items[name] = {"key": "dry-run", "version": info.get("version", "")}
        return self.dry

    def _tmpfile(self, name: str) -> str:
        os.makedirs(self.work, exist_ok=True)
        return os.path.join(self.work, name)

    # each step: resolve -> key -> build (skipped when cached) -> links
    def jdk(self, major: int, default: bool) -> None:
        info = resolve_jdk(major)
        if self._plan(f"jdk-{major}", info):
            return
        key = key_of(info["url"], info["sha256"])

        def fill(tmp: str) -> Dict[str, Any]:
            a = download(info["url"], self._tmpfile(info["file"]), sha256=info["sha256"])
            extract(a, tmp, strip=1)
            os.remove(a)
            return {"version": info["version"]}
        p = self._keep(f"jdk-{major}", *self.st.build(f"jdk-{major}", key, fill))
        self.links[f"jdk/{major}"] = p
        if default:
            self.links["jdk/default"] = f"@{major}"

    def gradle(self, version: str, default: bool) -> str:
        info = resolve_gradle(version)
        v = info["version"]
        if self._plan(f"gradle-{v}", info) or f"gradle-{v}" in self.items:
            if default and not self.dry:
                self.links["gradle/default"] = f"@dists/{v}"
            return v
        key = key_of(info["url"], info["sha256"])

        def fill(tmp: str) -> Dict[str, Any]:
            a = download(info["url"], self._tmpfile(f"gradle-{v}.zip"), sha256=info["sha256"])
            extract(a, tmp, strip=1)
            os.remove(a)
            return {"version": v}
        p = self._keep(f"gradle-{v}", *self.st.build(f"gradle-{v}", key, fill))
        self.links[f"gradle/dists/{v}"] = p
        if default:
            self.links["gradle/default"] = f"@dists/{v}"
        return v

    def android(self, packages: List[str], java_home: str) -> None:
        info = resolve_cmdline_tools()
        if self._plan("android-sdk", {**info, "version": f"cmdline-tools {info['version']}"}):
            return
        if not self.accept_licenses:
            raise FillError("the Android SDK needs --accept-android-licenses (the operator accepts "
                            "Google's SDK licenses for this host)")
        key = key_of(info["url"], info["sha1"], packages, "every-stable-build-tools")

        def fill(tmp: str) -> Dict[str, Any]:
            a = download(info["url"], self._tmpfile("cmdline-tools.zip"), sha1=info["sha1"])
            extract(a, os.path.join(tmp, "cmdline-tools", "latest"), strip=1)
            os.remove(a)
            sdkm = os.path.join(tmp, "cmdline-tools", "latest", "bin", "sdkmanager")
            env = {"JAVA_HOME": java_home, "ANDROID_USER_HOME": os.path.join(self.work, "android-user")}
            listing = run([sdkm, f"--sdk_root={tmp}", "--list"], env=env, timeout=600).stdout
            wanted = [x for p in packages for x in expand_android_package(p, listing)]
            subprocess.run([sdkm, f"--sdk_root={tmp}", "--licenses"], input="y\n" * 50, text=True,
                           env={**os.environ, **env}, capture_output=True, timeout=600)
            run([sdkm, f"--sdk_root={tmp}", "--install", *wanted], env=env, timeout=3600)
            return {"version": info["version"], "packages": wanted}
        p = self._keep("android-sdk", *self.st.build("android-sdk", key, fill))
        self.links["android-sdk"] = p

    def node(self, major: int, default: bool, globals_: List[str]) -> None:
        info = resolve_node(major)
        if self._plan(f"node-{major}", info):
            return
        key = key_of(info["url"], info["sha256"], globals_)

        def fill(tmp: str) -> Dict[str, Any]:
            a = download(info["url"], self._tmpfile(f"node-{major}.tar.gz"), sha256=info["sha256"])
            extract(a, tmp, strip=1)
            os.remove(a)
            if globals_:
                run([os.path.join(tmp, "bin", "npm"), "install", "-g", "--prefix", tmp, "--no-audit",
                     "--no-fund", *globals_],
                    env={"PATH": f"{tmp}/bin:{os.environ.get('PATH', '')}",
                         "npm_config_cache": os.path.join(self.work, "npm-tmp-cache")}, timeout=1800)
            return {"version": info["version"]}
        p = self._keep(f"node-{major}", *self.st.build(f"node-{major}", key, fill))
        self.links[f"node/{major}"] = p
        if default:
            self.links["node/default"] = f"@{major}"

    def cli(self, name: str, spec: Dict[str, str]) -> None:
        url = spec["url"]
        sha = spec.get("sha256") or sha_from_text(http_get(spec["sha256_url"]).decode(), url.rsplit("/", 1)[-1])
        if self._plan(f"cli-{name}", {"url": url, "version": spec.get("version", "")}):
            return
        key = key_of(url, sha)

        def fill(tmp: str) -> Dict[str, Any]:
            os.makedirs(os.path.join(tmp, "bin"))
            dest = os.path.join(tmp, "bin", name)
            download(url, dest, sha256=sha)
            os.chmod(dest, 0o755)
            return {"version": url.rsplit("/", 2)[-2]}
        p = self._keep(f"cli-{name}", *self.st.build(f"cli-{name}", key, fill))
        self.bin[name] = os.path.join(p, "bin", name)

    def uv(self, version: str) -> Optional[str]:
        info = resolve_uv(version)
        if self._plan("uv", info):
            return None
        key = key_of(info["url"], info["sha256"])

        def fill(tmp: str) -> Dict[str, Any]:
            a = download(info["url"], self._tmpfile("uv.tar.gz"), sha256=info["sha256"])
            extract(a, os.path.join(tmp, "bin"), strip=1)
            os.remove(a)
            return {"version": info["version"]}
        p = self._keep("uv", *self.st.build("uv", key, fill))
        for b in ("uv", "uvx"):
            self.bin[b] = os.path.join(p, "bin", b)
        return os.path.join(p, "bin", "uv")

    def python(self, uv_bin: str, versions: List[str]) -> None:
        key = key_of(self.items["uv"]["version"], versions)

        def fill(tmp: str) -> Dict[str, Any]:
            run([uv_bin, "python", "install", "--no-bin", *versions],
                env={"UV_PYTHON_INSTALL_DIR": tmp, "UV_CACHE_DIR": os.path.join(self.work, "uv-cache")},
                timeout=3600)
            return {"version": ",".join(versions)}
        p = self._keep("python", *self.st.build("python", key, fill), version=",".join(versions))
        for v in versions:
            d = python_dir(p, v)
            self.links[f"python/{v}"] = d
            # through the view (not straight into store/): CPython finds its
            # exec_prefix only that way
            self.bin[f"python{v}"] = f"@../python/{v}/bin/python{v}"

    def go(self, version: str) -> Optional[str]:
        info = resolve_go(version)
        if self._plan("go", info):
            return None
        key = key_of(info["url"], info["sha256"])

        def fill(tmp: str) -> Dict[str, Any]:
            a = download(info["url"], self._tmpfile("go.tar.gz"), sha256=info["sha256"])
            extract(a, tmp, strip=1)
            os.remove(a)
            return {"version": info["version"]}
        p = self._keep("go", *self.st.build("go", key, fill))
        self.links["go/root"] = p
        return os.path.join(p, "bin", "go")

    def rust(self, channel: str, components: List[str], targets: List[str]) -> None:
        info = resolve_rust(channel)
        if self._plan("rust", info):
            return
        key = key_of(info["version"], components, targets)

        def fill(tmp: str) -> Dict[str, Any]:
            init = download(info["url"], self._tmpfile("rustup-init"), sha256=info["sha256"])
            os.chmod(init, 0o755)
            argv = [init, "-y", "--no-modify-path", "--profile", "minimal", "--default-toolchain", channel]
            for c in components:
                argv += ["-c", c]
            for t in targets:
                argv += ["-t", t]
            run(argv, env={"RUSTUP_HOME": os.path.join(tmp, "rustup"),
                           "CARGO_HOME": os.path.join(self.work, "cargo-home")}, timeout=3600)
            os.remove(init)
            return {"version": info["version"]}
        p = self._keep("rust", *self.st.build("rust", key, fill))
        tcs = [n for n in os.listdir(os.path.join(p, "rustup", "toolchains")) if n.startswith(channel)]
        if not tcs:
            raise FillError("rustup installed no toolchain")
        self.links["rust/rustup"] = os.path.join(p, "rustup")
        self.links["rust/toolchain"] = os.path.join(p, "rustup", "toolchains", tcs[0])

    def swift(self, version: str, platform: str, sha256: str) -> None:
        info = resolve_swift(version, platform, sha256)
        if self._plan("swift", info):
            return
        key = key_of(info["url"], info["sha256"])

        def fill(tmp: str) -> Dict[str, Any]:
            a = download(info["url"], self._tmpfile(info["file"]), sha256=info["sha256"])
            extract(a, tmp, strip=1)
            os.remove(a)
            return {"version": f"swift-{version}"}
        p = self._keep("swift", *self.st.build("swift", key, fill))
        self.links["swift/root"] = p

    def xtool(self, version: str) -> None:
        info = resolve_xtool(version)
        if self._plan("xtool", info):
            return
        key = key_of(info["url"], info["sha256"])

        def fill(tmp: str) -> Dict[str, Any]:
            img = download(info["url"], self._tmpfile("xtool.AppImage"), sha256=info["sha256"])
            os.chmod(img, 0o755)
            # AppImages need FUSE, which containers lack: unpack once, run the binary directly
            work = os.path.join(self.work, "xtool-extract")
            shutil.rmtree(work, ignore_errors=True)
            os.makedirs(work)
            run([img, "--appimage-extract"], cwd=work, timeout=600)
            os.remove(img)
            root = os.path.join(work, "squashfs-root")
            if not os.path.isfile(os.path.join(root, "usr", "bin", "xtool")):
                raise FillError("xtool AppImage: usr/bin/xtool not found after extraction")
            for n in os.listdir(root):
                shutil.move(os.path.join(root, n), os.path.join(tmp, n))
            shutil.rmtree(work, ignore_errors=True)
            return {"version": info["version"]}
        p = self._keep("xtool", *self.st.build("xtool", key, fill))
        self.links["xtool"] = p
        self.bin["xtool"] = "@../xtool/usr/bin/xtool"      # through the view, like python

    def adopt_ios_sdk(self, src: str, label: str) -> None:
        """Install an SDK directory built by `xtool sdk build` (Apple content: it
        lives only in the store, never in a repository) as the item `ios-sdk`."""
        if not os.path.isdir(src):
            raise FillError(f"--adopt-ios-sdk: {src} is not a directory")
        key = key_of("ios-sdk", label, du(src))

        def fill(tmp: str) -> Dict[str, Any]:
            for n in os.listdir(src):
                copy_tree(os.path.join(src, n), os.path.join(tmp, n))
            return {"version": label}
        p = self._keep("ios-sdk", *self.st.build("ios-sdk", key, fill))
        self.links["ios-sdk"] = p

    # ── warm caches: always a new item, seeded from the previous one ────────
    def _warm(self, name: str, fill: Callable[[str], Optional[Dict[str, Any]]], *inputs: Any) -> str:
        key = key_of(name, inputs, now_iso())
        seed = self.st.previous_item(name)
        return self._keep(name, *self.st.build(name, key, fill, seed=seed))

    def gradle_warm(self, gradle_bin: str, java_home: str, jvm: List[str], android: List[str],
                    projects: List[str], android_home: str = "") -> None:
        def fill(tmp: str) -> Dict[str, Any]:
            gh = os.path.join(self.work, "gradle-home")
            shutil.rmtree(gh, ignore_errors=True)
            os.makedirs(gh)
            os.makedirs(os.path.join(gh, "caches"))
            if os.path.isdir(os.path.join(tmp, "modules-2")):       # the previous cache: top it up
                os.rename(os.path.join(tmp, "modules-2"), os.path.join(gh, "caches", "modules-2"))
            env = {"JAVA_HOME": java_home, "GRADLE_USER_HOME": gh,
                   "PATH": f"{java_home}/bin:{os.environ.get('PATH', '')}"}
            if android_home:
                env["ANDROID_HOME"] = env["ANDROID_SDK_ROOT"] = android_home
            notes = []
            proj = os.path.join(self.work, "warm-synthetic")
            write_synthetic_project(proj, jvm, android)
            r = run([gradle_bin, "--no-daemon", "-q", "eriWarm"], env=env, cwd=proj, timeout=7200, check=False)
            notes.append(f"synthetic rc={r.returncode}")
            if r.returncode != 0:
                self.log("  ! gradle warm (synthetic): " + (r.stdout + r.stderr)[-1200:])
            for src in projects:
                rc = warm_gradle_project(src, os.path.join(self.work, "warm-project"), gradle_bin, env, self.log)
                notes.append(f"{os.path.basename(split_project(src)[0].rstrip('/'))} rc={rc}")
            m2 = os.path.join(gh, "caches", "modules-2")
            if not os.path.isdir(m2):
                raise FillError("gradle warm produced no modules-2 cache")
            os.rename(m2, os.path.join(tmp, "modules-2"))
            clean_ro_cache(tmp)
            shutil.rmtree(gh, ignore_errors=True)
            return {"version": "; ".join(notes)}
        p = self._warm("gradle-cache", fill, jvm, android, projects)
        self.links["gradle/ro-cache"] = p

    def npm_warm(self, node_dir: str, packages: List[str]) -> None:
        def fill(tmp: str) -> Dict[str, Any]:
            proj = os.path.join(self.work, "npm-warm")
            shutil.rmtree(proj, ignore_errors=True)
            os.makedirs(proj)
            with open(os.path.join(proj, "package.json"), "w") as f:
                json.dump({"name": "eri-warm", "private": True, "version": "0.0.0"}, f)
            env = {"PATH": f"{node_dir}/bin:{os.environ.get('PATH', '')}", "npm_config_cache": tmp}
            base = [os.path.join(node_dir, "bin", "npm"), "install", "--no-audit", "--no-fund",
                    "--ignore-scripts", "--legacy-peer-deps", "--no-save"]
            r = run(base + packages, env=env, cwd=proj, timeout=3600, check=False)
            failed = []
            if r.returncode != 0:      # one bad package must not lose the others
                for pkg in packages:
                    if run(base + [pkg], env=env, cwd=proj, timeout=1800, check=False).returncode != 0:
                        failed.append(pkg)
            shutil.rmtree(proj, ignore_errors=True)
            shutil.rmtree(os.path.join(tmp, "_logs"), ignore_errors=True)
            return {"version": f"{len(packages) - len(failed)}/{len(packages)} packages",
                    "failed": failed}
        p = self._warm("npm-cache", fill, packages)
        self.links["node/npm-cache"] = p

    def wheels(self, versions: List[str], packages: List[str]) -> None:
        def fill(tmp: str) -> Dict[str, Any]:
            failed = []
            for v in versions:
                for pkg in packages:
                    r = run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
                             "--only-binary=:all:", "--platform", "manylinux2014_x86_64",
                             "--platform", "manylinux_2_28_x86_64", "--platform", "linux_x86_64",
                             "--python-version", v, "--implementation", "cp", "-d", tmp, pkg],
                            env={"PIP_CACHE_DIR": os.path.join(self.work, "pip-cache")},
                            timeout=1800, check=False)
                    if r.returncode != 0:
                        failed.append(f"{pkg} (py{v})")
            return {"version": f"{len(os.listdir(tmp))} files", "failed": failed}
        p = self._warm("wheels", fill, versions, packages)
        self.links["python/wheels"] = p

    def go_warm(self, go_bin: str, modules: List[str]) -> None:
        def fill(tmp: str) -> Dict[str, Any]:
            gp = os.path.join(self.work, "gopath")
            shutil.rmtree(gp, ignore_errors=True)
            dl = os.path.join(gp, "pkg", "mod", "cache", "download")
            os.makedirs(os.path.dirname(dl), exist_ok=True)
            if os.listdir(tmp):
                os.rename(tmp, dl)
                os.makedirs(tmp)
            mod = os.path.join(self.work, "go-warm")
            shutil.rmtree(mod, ignore_errors=True)
            os.makedirs(mod)
            env = {"GOPATH": gp, "GOFLAGS": "-modcacherw", "GOCACHE": os.path.join(self.work, "gocache"),
                   "GOTOOLCHAIN": "local", "PATH": f"{os.path.dirname(go_bin)}:{os.environ.get('PATH', '')}"}
            run([go_bin, "mod", "init", "eri.local/warm"], env=env, cwd=mod)
            failed = []
            for m in modules:
                if run([go_bin, "get", m], env=env, cwd=mod, timeout=1800, check=False).returncode != 0:
                    failed.append(m)
            run([go_bin, "mod", "download", "all"], env=env, cwd=mod, timeout=3600, check=False)
            os.rmdir(tmp)
            os.rename(dl, tmp)
            # a file GOPROXY must say it proxies the checksum database, or go
            # asks the next proxy (the network) to verify cached modules
            os.makedirs(os.path.join(tmp, "sumdb", "sum.golang.org"), exist_ok=True)
            open(os.path.join(tmp, "sumdb", "sum.golang.org", "supported"), "w").close()
            shutil.rmtree(gp, ignore_errors=True)
            shutil.rmtree(mod, ignore_errors=True)
            return {"version": f"{len(modules) - len(failed)}/{len(modules)} modules", "failed": failed}
        p = self._warm("go-proxy", fill, modules)
        self.links["go/proxy"] = p


def expand_android_package(pkg: str, listing: str) -> List[str]:
    """A manifest package in the form the installed sdkmanager speaks: newer
    cmdline-tools list (and install) `build-tools/36.1.0`, older ones
    `build-tools;36.1.0`. `build-tools;36` = EVERY stable 36.x.y (AGP asks
    for its own default, e.g. 36.0.0, not necessarily the newest)."""
    sep = "/" if re.search(r"^\s+(?:build-tools|platforms)/", listing, re.M) else ";"
    pkg = pkg.replace(";", sep).replace("/", sep)
    m = re.fullmatch(rf"build-tools{re.escape(sep)}(\d+)", pkg)
    if not m:
        return [pkg]
    found = set(re.findall(rf"build-tools[;/]({m.group(1)}\.\d+\.\d+)\s", listing))
    if not found:
        raise FillError(f"no stable build-tools {m.group(1)}.x in the SDK repository")
    return [f"build-tools{sep}{v}" for v in sorted(found, key=lambda v: tuple(int(x) for x in v.split(".")))]


def python_dir(install_dir: str, version: str) -> str:
    """The uv install dir of `version` (a real dir, not uv's minor-version link)."""
    cands = [n for n in os.listdir(install_dir)
             if n.startswith(f"cpython-{version}.") and os.path.isdir(os.path.join(install_dir, n))
             and not os.path.islink(os.path.join(install_dir, n))]
    if not cands:
        raise FillError(f"uv installed no Python {version}")
    return os.path.join(install_dir, max(cands, key=lambda n: [int(x) for x in re.findall(r"\d+", n)[:3]]))


def clean_ro_cache(root: str) -> None:
    """Gradle: a read-only cache must not carry lock files nor gc.properties."""
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if f.endswith(".lock") or f == "gc.properties":
                os.remove(os.path.join(dirpath, f))


def _kts_list(xs: Iterable[str]) -> str:
    return ",\n".join(f'    "{x}"' for x in xs)


def write_synthetic_project(proj: str, jvm: List[str], android: List[str]) -> None:
    """A tiny Gradle build that resolves the warm lists (no AGP applied: plain
    attribute-matched configurations, so no Android SDK is needed). Plain
    `group:artifact` = latest stable (pre-releases demoted by a metadata rule)."""
    shutil.rmtree(proj, ignore_errors=True)
    os.makedirs(proj)
    with open(os.path.join(proj, "settings.gradle.kts"), "w") as f:
        f.write('rootProject.name = "eri-warm"\n'
                "dependencyResolutionManagement {\n"
                "    repositories { google(); mavenCentral(); gradlePluginPortal() }\n}\n")
    with open(os.path.join(proj, "build.gradle.kts"), "w") as f:
        f.write(f"""// generated by toolchains_fill.py
val pre = Regex("{PRERELEASE.pattern.replace(chr(92), chr(92) * 2)}")
dependencies.components.all {{
    if (pre.containsMatchIn(id.version)) status = "integration"
}}
val platformType = Attribute.of("org.jetbrains.kotlin.platform.type", String::class.java)
fun Configuration.runtime(platform: String) {{
    isCanBeConsumed = false
    attributes {{
        attribute(Usage.USAGE_ATTRIBUTE, objects.named(Usage.JAVA_RUNTIME))
        attribute(Category.CATEGORY_ATTRIBUTE, objects.named(Category.LIBRARY))
        attribute(platformType, platform)
    }}
}}
val warmJvm by configurations.creating {{ runtime("jvm") }}
val warmAndroid by configurations.creating {{ runtime("androidJvm") }}
val jvmDeps = listOf(
{_kts_list(jvm)}
)
val androidDeps = listOf(
{_kts_list(android)}
)
fun dep(c: String) = if (c.count {{ it == ':' }} == 1) "$c:latest.release" else c
dependencies {{
    jvmDeps.forEach {{ add("warmJvm", dep(it)) }}
    // AGP resolves aapt2 only at execution time: the newest stable one here
    if (jvmDeps.any {{ it.startsWith("com.android.tools.build:gradle") }})
        add("warmJvm", "com.android.tools.build:aapt2:latest.release:linux")
    androidDeps.forEach {{
        if (it.endsWith("-bom")) add("warmAndroid", platform(dep(it))) else add("warmAndroid", dep(it))
    }}
}}
val confs = listOf(warmJvm, warmAndroid)
tasks.register("eriWarm") {{
    doLast {{
        confs.forEach {{ c ->
            val n = c.incoming.artifactView {{ lenient(true) }}.files.files.size
            println("eri-warm: ${{c.name}}: $n files")
        }}
    }}
}}
""")


INIT_SCRIPT = """// generated by toolchains_fill.py: resolve every resolvable configuration,
// plus what AGP resolves only at execution time (aapt2, a detached configuration)
allprojects { p ->
    def confs = p.configurations
    def deps = p.dependencies
    def agp = null
    ["com.android.application", "com.android.library", "com.android.test", "com.android.dynamic-feature",
     "com.android.kotlin.multiplatform.library"].each { id ->
        p.plugins.withId(id) { plugin ->
            try {
                agp = plugin.class.classLoader.loadClass("com.android.Version")
                        .getField("ANDROID_GRADLE_PLUGIN_VERSION").get(null)
            } catch (Throwable ignored) {
                def m = (plugin.class.protectionDomain?.codeSource?.location?.path ?: "") =~
                        /com\.android\.tools\.build\/gradle\/([^\/]+)\//
                if (m.find()) agp = m.group(1)
            }
        }
    }
    tasks.register("eriWarm") {
        doLast {
            confs.findAll { it.canBeResolved }.each { c ->
                try {
                    c.incoming.artifactView { it.lenient(true) }.files.files
                } catch (Throwable t) {
                    logger.warn("eri-warm: ${c.name}: ${t.message}")
                }
            }
            if (agp != null) {
                try {
                    confs.detachedConfiguration(deps.create("com.android.tools.build:aapt2:${agp}-+:linux")).resolve()
                } catch (Throwable t) {
                    logger.warn("eri-warm: aapt2 for AGP ${agp}: ${t.message}")
                }
            }
        }
    }
}
"""


def wrapper_version(project: str) -> str:
    try:
        with open(os.path.join(project, "gradle", "wrapper", "gradle-wrapper.properties")) as f:
            m = re.search(r"gradle-([\w.\-]+?)-(?:bin|all)\.zip", f.read())
            return m.group(1) if m else ""
    except OSError:
        return ""


def split_project(spec: str) -> Tuple[str, List[str]]:
    """`path` or `path::task,task` (extra tasks run after the resolution, e.g.
    assembleDebug: whatever a real build fetches at execution time)."""
    path, _, tasks = spec.partition("::")
    return path, [t for t in tasks.split(",") if t.strip()]


def warm_gradle_project(spec: str, work: str, gradle_bin: str, env: Dict[str, str],
                        log: Callable[[str], None]) -> int:
    """Copy a project (sources untouched) and resolve all its configurations
    (+ the extra tasks of `path::task,…`)."""
    src, tasks = split_project(spec)
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(src, work, symlinks=True,
                    ignore=shutil.ignore_patterns("build", ".gradle", ".git", ".idea", "local.properties"))
    init = os.path.join(work, ".eri-warm.init.gradle")
    with open(init, "w") as f:
        f.write(INIT_SCRIPT)
    wrapper = os.path.join(work, "gradlew")
    exe = [wrapper] if os.path.isfile(wrapper) else [gradle_bin]
    if os.path.isfile(wrapper):
        os.chmod(wrapper, 0o755)
    r = run(exe + ["--no-daemon", "-q", "--init-script", init, "--continue",
                   "-Pandroid.builder.sdkDownload=false", "eriWarm", *tasks], env=env, cwd=work,
            timeout=7200, check=False)
    if r.returncode != 0:
        tail = (r.stdout + r.stderr)[-1500:]
        log(f"  ! gradle warm ({src}): rc={r.returncode}\n{tail}")
        for miss in re.findall(r"Failed to find (?:Build Tools? revision|Platform SDK with path:|target with hash string)"
                               r" '?([\w.;\-]+)", tail):
            log(f"    -> add the Android package for {miss} to android.packages")
    shutil.rmtree(work, ignore_errors=True)
    return r.returncode


# ── main ────────────────────────────────────────────────────────────────────

def fill(m: Manifest, f: Filler, only: Optional[List[str]] = None,
         warm_projects: Iterable[str] = ()) -> None:
    def want(section: str) -> bool:
        return not only or section in only

    java_home = ""
    if want("jdk") or want("android") or want("gradle"):
        for v in m.jdk_versions:
            f.log(f"JDK {v}")
            f.jdk(v, v == m.jdk_default)
        if m.jdk_default is not None and f"jdk-{m.jdk_default}" in f.paths:
            java_home = f.paths[f"jdk-{m.jdk_default}"]
    android_home = ""
    if want("android") and m.android_packages:
        f.log("Android SDK")
        if java_home or f.dry:
            f.android(m.android_packages, java_home)
            android_home = f.paths.get("android-sdk", "")
        else:
            f.log("  ! skipped: no JDK (sdkmanager needs one)")
    if not android_home and not f.dry:
        android_home = f.st.previous_item("android-sdk") or ""     # --only gradle: the current SDK
    if want("gradle") and m.gradle_versions:
        projects = list(m.gradle_warm_projects) + list(warm_projects)
        versions = list(dict.fromkeys(m.gradle_versions + [v for v in (wrapper_version(split_project(p)[0])
                                                                        for p in projects) if v]))
        default_v = ""
        for v in versions:
            f.log(f"Gradle {v}")
            got = f.gradle(v, v == m.gradle_default)
            if v == m.gradle_default:
                default_v = got
        if f.warm and not f.dry and (m.gradle_warm_jvm or m.gradle_warm_android or projects):
            f.log("Gradle dependency cache (warm)")
            if not java_home:
                f.log("  ! skipped: no JDK")
            else:
                gbin = os.path.join(f.paths[f"gradle-{default_v}"], "bin", "gradle")
                f.gradle_warm(gbin, java_home, m.gradle_warm_jvm, m.gradle_warm_android, projects, android_home)
    if want("node") and m.node_versions:
        for v in m.node_versions:
            f.log(f"Node {v}")
            f.node(v, v == m.node_default, m.node_globals)
        if f.warm and not f.dry and m.node_warm and m.node_default is not None:
            f.log("npm cache (warm)")
            f.npm_warm(f.paths[f"node-{m.node_default}"], m.node_warm)
    if want("python") and m.uv:
        f.log("uv")
        uv_bin = f.uv(m.uv)
        if m.python_versions and uv_bin:
            f.log(f"Python {', '.join(m.python_versions)}")
            f.python(uv_bin, m.python_versions)
        if f.warm and not f.dry and m.python_wheels and m.python_versions:
            f.log("wheels (warm)")
            f.wheels(m.python_versions, m.python_wheels)
    if want("go") and m.go_version:
        f.log("Go")
        go_bin = f.go(m.go_version)
        if f.warm and go_bin and m.go_modules:
            f.log("Go modules (warm)")
            f.go_warm(go_bin, m.go_modules)
    if want("rust") and m.rust_channel:
        f.log("Rust")
        f.rust(m.rust_channel, m.rust_components, m.rust_targets)
    if want("swift") and m.swift_version:
        f.log(f"Swift {m.swift_version}")
        f.swift(m.swift_version, m.swift_platform, m.swift_sha256)
    if want("xtool") and m.xtool_version:
        f.log("xtool")
        f.xtool(m.xtool_version)
    if want("cli"):
        for name, spec in m.cli.items():
            f.log(f"CLI {name}")
            f.cli(name, spec)


WARM_LINKS = ("gradle/ro-cache", "node/npm-cache", "python/wheels", "go/proxy")
SECTIONS = (("jdk/", "jdk"), ("android-sdk", "android"), ("gradle/", "gradle"), ("node/", "node"),
            ("python/", "python"), ("bin/uv", "python"), ("bin/python", "python"), ("go/", "go"),
            ("rust/", "rust"), ("swift/", "swift"), ("bin/xtool", "xtool"), ("xtool", "xtool"),
            ("ios-sdk", "ios-sdk"), ("bin/", "cli"))


def section_of(rel: str) -> str:
    return next((sec for prefix, sec in SECTIONS if rel.startswith(prefix)), "")


def carry_over(st: Store, f: Filler, only: List[str], warm: bool) -> None:
    """--only / --no-warm: keep from the current generation what this run did
    not rebuild (the other sections; the warm caches)."""
    lock = st.current_lock()
    prev_items = lock.get("items") or {}
    for rel, target in (lock.get("links") or {}).items():
        rebuilt = (not only or section_of(rel) in only) and (warm or rel not in WARM_LINKS)
        if rebuilt or rel in f.links or rel[4:] in f.bin:
            continue
        absolute = target if target.startswith("@") else os.path.join(st.root, target)
        if not target.startswith("@") and not os.path.exists(absolute):
            continue
        if rel.startswith("bin/"):
            f.bin[rel[4:]] = absolute
        else:
            f.links[rel] = absolute
        if not target.startswith("@"):
            item_dir = target.split("/")[1]                      # store/<name>-<key>/...
            for name, it in prev_items.items():
                if f"{name}-{it.get('key')}" == item_dir and name not in f.items:
                    f.items[name] = it


def lock_links(st: Store, f: Filler) -> Dict[str, str]:
    """The view as root-relative targets (what carry_over reads back)."""
    out = {}
    for rel, target in list(f.links.items()) + [(f"bin/{k}", v) for k, v in f.bin.items()]:
        out[rel] = target if target.startswith("@") else os.path.relpath(target, st.root)
    return out


def carry_ios_sdk(st: Store, f: Filler) -> None:
    """The iOS SDK is installed by a separate script (Apple's content, from a Mac)
    and is not part of any manifest: every fill carries the current one forward,
    or prune() would delete it with the next generation."""
    if "ios-sdk" in f.items:
        return
    lock = st.current_lock()
    it = (lock.get("items") or {}).get("ios-sdk")
    target = (lock.get("links") or {}).get("ios-sdk")
    if not it or not target or target.startswith("@"):
        return
    absolute = os.path.join(st.root, target)
    if os.path.isdir(absolute):
        f.links["ios-sdk"] = absolute
        f.items["ios-sdk"] = it


def _load_catalog():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import toolchains_catalog      # noqa: E402  (next to this file)
    return toolchains_catalog


def smoke_test(gen: str, work: str, log: Callable[[str], None] = print) -> None:
    """Run every tool of the new generation from its generation path (what a
    sandbox will run). A broken JDK/Node/Python/Rust/Gradle/Go fails the fill
    (current stays); Swift and xtool are reported only: their libraries come
    from the sandbox image."""
    def p(*a: str) -> str:
        return os.path.join(gen, *a)

    jdk = p("jdk", "default")
    gh = os.path.join(work, "smoke-gradle-home")
    os.makedirs(gh, exist_ok=True)
    env = {"JAVA_HOME": jdk, "GRADLE_USER_HOME": gh, "RUSTUP_HOME": p("rust", "rustup"),
           "GOTOOLCHAIN": "local", "HOME": work}
    hard: List[Tuple[str, List[str]]] = []
    if os.path.exists(p("jdk", "default", "bin", "java")):
        hard.append(("java", [p("jdk", "default", "bin", "java"), "-version"]))
    if os.path.exists(p("node", "default", "bin", "node")):
        hard.append(("node", [p("node", "default", "bin", "node"), "-v"]))
    if os.path.isdir(p("bin")):
        for n in sorted(os.listdir(p("bin"))):
            if re.fullmatch(r"python3\.\d+", n):
                hard.append((n, [p("bin", n), "-V"]))
    if os.path.exists(p("rust", "toolchain", "bin", "rustc")):
        hard.append(("rustc", [p("rust", "toolchain", "bin", "rustc"), "-V"]))
    if os.path.exists(p("gradle", "default", "bin", "gradle")):
        hard.append(("gradle", [p("gradle", "default", "bin", "gradle"), "-v", "--offline"]))
    if os.path.exists(p("go", "root", "bin", "go")):
        hard.append(("go", [p("go", "root", "bin", "go"), "version"]))
    soft: List[Tuple[str, List[str]]] = []
    if os.path.exists(p("swift", "root", "usr", "bin", "swift")):
        soft.append(("swift", [p("swift", "root", "usr", "bin", "swift"), "--version"]))
    if os.path.exists(p("xtool", "usr", "bin", "xtool")):
        soft.append(("xtool", [p("xtool", "usr", "bin", "xtool"), "--version"]))
    failed = []
    for name, argv in hard:
        r = run(argv, env=env, timeout=300, check=False)
        out = (r.stdout + r.stderr).strip().splitlines()
        if r.returncode != 0:
            failed.append(f"{name}: rc={r.returncode} {out[-1] if out else ''}")
        else:
            log(f"  smoke ok  {name}: {next((x for x in out if x.strip()), '')[:80]}")
    for name, argv in soft:
        r = run(argv, env=env, timeout=300, check=False)
        out = (r.stdout + r.stderr).strip().splitlines()
        if r.returncode != 0:
            log(f"  smoke WARN {name}: rc={r.returncode} {out[-1] if out else ''} (not blocking)")
        else:
            log(f"  smoke ok  {name}: {next((x for x in out if x.strip()), '')[:80]}")
    shutil.rmtree(gh, ignore_errors=True)
    if failed:
        raise FillError("smoke test failed, `current` NOT switched: " + "; ".join(failed))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", required=True, help="the toolchains directory (CODE_TOOLCHAINS_DIR on the host)")
    ap.add_argument("--manifest", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                                       "toolchains", "toolchains.yaml"))
    ap.add_argument("--work", default="", help="scratch dir (default <root>/.work, removed at the end)")
    ap.add_argument("--only", default="", help="comma list: jdk,android,gradle,node,python,go,rust,cli")
    ap.add_argument("--no-warm", action="store_true", help="skip the warm caches (keep the current ones)")
    ap.add_argument("--warm-project", action="append", default=[],
                    help="a Gradle project dir to resolve into the dependency cache (repeatable); "
                         "`dir::assembleDebug` also runs that task (what a real build fetches)")
    ap.add_argument("--accept-android-licenses", action="store_true",
                    help="accept Google's Android SDK licenses (required for the Android SDK)")
    ap.add_argument("--keep", type=int, default=3, help="generations to keep (default 3)")
    ap.add_argument("--dry-run", action="store_true", help="resolve versions and checksums, download nothing")
    ap.add_argument("--adopt-ios-sdk", default="", metavar="DIR",
                    help="install DIR (the output of `xtool sdk build`) as the item ios-sdk and publish a "
                         "generation that keeps everything else (see scripts/toolchains_ios_sdk_from_mac.sh)")
    ap.add_argument("--ios-sdk-label", default="", help="label of the SDK (e.g. the Xcode version)")
    ap.add_argument("--no-smoke", action="store_true", help="skip the smoke test before switching `current`")
    a = ap.parse_args(argv)
    os.umask(0o022)
    m = load_manifest(a.manifest)
    st = Store(a.root)
    work = a.work or os.path.join(st.root, ".work")
    with open(os.path.join(st.root, ".fill.lock"), "w") as lockf:
        try:
            fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("another toolchains_fill.py is running on this root", file=sys.stderr)
            return 2
        f = Filler(st, work, accept_licenses=a.accept_android_licenses, dry_run=a.dry_run,
                   warm=not a.no_warm)
        only = [x.strip() for x in a.only.split(",") if x.strip()]
        t0 = time.monotonic()
        if a.adopt_ios_sdk:
            only = ["ios-sdk"]          # everything else is carried over from `current`
        try:
            if a.adopt_ios_sdk:
                f.adopt_ios_sdk(a.adopt_ios_sdk, a.ios_sdk_label or "ios-sdk")
            else:
                fill(m, f, only=only, warm_projects=a.warm_project)
            if a.dry_run:
                print("dry run: nothing written")
                return 0
            if only or a.no_warm:
                carry_over(st, f, only, warm=not a.no_warm)
            carry_ios_sdk(st, f)
            lock = {"items": f.items, "links": lock_links(st, f)}
            cat = _load_catalog()

            def extras(gid: str) -> Dict[str, str]:
                return cat.render({**lock, "generation": gid, "created": now_iso()}, f.links, f.bin, st.root)
            smoke = None if a.no_smoke else (lambda g: smoke_test(g, work, f.log))
            gen = st.publish(f.links, f.bin, lock, extras=extras, smoke=smoke)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        removed = st.prune(a.keep)
        total = sum(int(it.get("size_bytes", 0)) for it in f.items.values())
        print(f"\ngeneration {gen} published ({len(f.items)} items, {human(total)}, "
              f"{time.monotonic() - t0:.0f}s); pruned {len(removed)}")
        for name, it in sorted(f.items.items()):
            print(f"  {name:<16} {it.get('version', '')[:40]:<40} {human(int(it.get('size_bytes', 0))):>9}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FillError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
