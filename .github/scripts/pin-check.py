#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Fail on versions that can float (docs/dev/pinning.md).

A Dockerfile that installs an unpinned npm package breaks production the day a
rebuild silently takes a new upstream release. This check keeps that
class of bug out of the repository. It fails on:

  Dockerfiles   FROM without an exact version tag AND an @sha256 digest;
                `pip install` of anything that is not `==` or a hashed
                `*.lock` file; `npm install` of a package without an exact
                version (or without a lockfile: use `npm ci`); `curl | sh`,
                `go install …@latest`, `releases/latest`, `git clone` of a
                branch.
  Workflows     `uses:` not pinned to a 40-character commit SHA (local `./`
                actions excepted); `runs-on: *-latest`; the same pip/npm rules
                in `run:` blocks.
  Compose/docs  `image:` with `:latest`, no tag, or a tag without a version
                (`pg16`, `8-alpine`, `main`…), also as a `${VAR:-default}`.
  Gradle        dynamic versions (`+`, `latest.release`) and a wrapper without
                `distributionSha256Sum`.
  Locks         a `requirements.lock` that no longer satisfies the
                requirements it was compiled from (scripts/lock-requirements.sh),
                or with a line without `--hash`; an npm lockfile that does not
                match its package.json.

Justified exceptions live in .github/pin-allowlist.txt, one per line, each with
its reason. Standard library only (uses `packaging` for specifier checks when
it is importable, pip's vendored copy otherwise).

    python3 .github/scripts/pin-check.py            # whole repository
    python3 .github/scripts/pin-check.py --list     # also print allow-listed hits
"""
from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = ROOT / ".github/pin-allowlist.txt"
LOCK_SCRIPT = ROOT / "scripts/lock-requirements.sh"

try:  # specifier checks of the locks
    from packaging.requirements import Requirement
except Exception:  # pragma: no cover - CI has pip
    try:
        from pip._vendor.packaging.requirements import Requirement  # type: ignore
    except Exception:
        Requirement = None  # type: ignore

DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
VERSIONED_TAG = re.compile(r"\d+\.\d+")
EXACT_VERSION = re.compile(r"^v?\d+(\.\d+)+([-.+][0-9A-Za-z.-]+)?$")
SHA40 = re.compile(r"^[0-9a-f]{40}$")


class Finding:
    def __init__(self, path: str, line: int, rule: str, text: str, msg: str):
        self.path, self.line, self.rule, self.text, self.msg = path, line, rule, text.strip(), msg


def tracked(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", *patterns], cwd=ROOT,
                         capture_output=True, text=True, check=True)
    return [p for p in out.stdout.split("\0") if p and (ROOT / p).is_file()]


def logical_lines(text: str):
    """Yield (first line number, joined line) with backslash continuations folded."""
    buf, start = "", 0
    for n, raw in enumerate(text.splitlines(), 1):
        if not buf:
            start = n
        if raw.rstrip().endswith("\\"):
            buf += raw.rstrip()[:-1] + " "
            continue
        yield start, buf + raw
        buf = ""
    if buf:
        yield start, buf


def expand(s: str, env: dict[str, str]) -> str:
    def rep(m):
        name, default = m.group(1) or m.group(3), m.group(2)
        if name in env:
            return env[name]
        return default if default is not None else m.group(0)
    return re.sub(r"\$\{(\w+)(?::?-([^}]*))?\}|\$(\w+)", rep, s)


# ── image references ─────────────────────────────────────────────────────────

def image_problem(ref: str, need_digest: bool) -> str | None:
    """None when `ref` is pinned enough, else the reason."""
    if "$" in ref:
        return f"image reference `{ref}` still has an unresolved variable"
    if ref == "scratch":
        return None
    if DIGEST.search(ref):
        name_tag = ref.split("@", 1)[0]
        tag = name_tag.rsplit(":", 1)[1] if ":" in name_tag.rsplit("/", 1)[-1] else ""
        if need_digest and not VERSIONED_TAG.search(tag):
            return f"`{ref}`: keep a readable version tag next to the digest (repo:1.2.3@sha256:…)"
        return None
    last = ref.rsplit("/", 1)[-1]
    tag = last.split(":", 1)[1] if ":" in last else ""
    if not tag:
        return f"`{ref}` has no tag (= latest)"
    if "latest" in tag:
        return f"`{ref}` uses a moving `latest` tag"
    if tag.startswith("sha-"):  # this project's immutable build tags
        return None if not need_digest else f"`{ref}`: add the @sha256 digest"
    if not VERSIONED_TAG.search(tag):
        return f"`{ref}`: tag `{tag}` is not a version (it moves)"
    if need_digest:
        return f"`{ref}`: add the @sha256 digest (docker buildx imagetools inspect {ref})"
    return None


# ── installs (Dockerfile RUN, workflow run:) ─────────────────────────────────

SEGMENT_END = re.compile(r"&&|\|\||;|\|")


def install_findings(path: str, line: int, cmd: str, env: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    text = cmd
    for m in re.finditer(r"\bpip3?\s+install\b(.*)", cmd):
        args = SEGMENT_END.split(m.group(1))[0].split()
        i = 0
        while i < len(args):
            a = args[i].strip("\"'")
            if a in ("-r", "--requirement", "-c", "--constraint"):
                f = expand(args[i + 1].strip("\"'"), env) if i + 1 < len(args) else ""
                if a in ("-r", "--requirement") and not f.endswith(".lock"):
                    out.append(Finding(path, line, "pip-requirements", text,
                                       f"`pip install -r {f}`: install a hashed lock (`*.lock`, scripts/lock-requirements.sh) instead"))
                i += 2
                continue
            if a.startswith("-"):
                i += 1
                continue
            v = expand(a, env)
            if "$" in a:
                out.append(Finding(path, line, "pip-variable", text, f"`pip install {a}`: package list from a variable, versions unknown"))
            elif not re.match(r"^[A-Za-z0-9._\[\],-]+==[0-9][0-9A-Za-z.+!-]*$", v):
                out.append(Finding(path, line, "pip-unpinned", text, f"`pip install {v}`: pin it with `==<version>`"))
            i += 1
    for m in re.finditer(r"\bnpm\s+(?:install|i|add)\b(.*)", cmd):
        args = [a.strip("\"'") for a in SEGMENT_END.split(m.group(1))[0].split()]
        pkgs = [a for a in args if not a.startswith("-")]
        if not pkgs:
            out.append(Finding(path, line, "npm-no-lock", text, "`npm install` without packages resolves ranges: use `npm ci` with a committed lockfile"))
        for p in pkgs:
            v = expand(p, env)
            at = v.rfind("@")
            ver = v[at + 1:] if at > 0 else ""
            if not EXACT_VERSION.match(ver):
                out.append(Finding(path, line, "npm-unpinned", text, f"`npm install {v}`: pin an exact version (`{v.split('@')[0] if at <= 0 else v[:at]}@1.2.3`)"))
    if re.search(r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z)?sh\b", cmd):
        out.append(Finding(path, line, "curl-pipe-sh", text, "`curl | sh` runs whatever the URL serves today: download a versioned file and verify its sha256"))
    if re.search(r"\bgo\s+install\s+\S+@latest\b", cmd):
        out.append(Finding(path, line, "go-install-latest", text, "`go install …@latest`: pin `@vX.Y.Z`"))
    if "releases/latest" in cmd:
        out.append(Finding(path, line, "release-latest", text, "a `releases/latest` download: pin the release tag and verify the sha256"))
    for m in re.finditer(r"\bgit\s+clone\b([^;&|]*)", cmd):
        b = re.search(r"(?:--branch|-b)\s+(\S+)", m.group(1))
        if not b or not VERSIONED_TAG.search(b.group(1)):
            out.append(Finding(path, line, "git-clone-branch", text, "`git clone` of a moving branch: clone a tag (`--branch vX.Y.Z`) or check out a commit SHA"))
    return out


# ── per file type ────────────────────────────────────────────────────────────

def check_dockerfile(path: str) -> list[Finding]:
    text = (ROOT / path).read_text()
    out, env, stages = [], {}, set()
    for n, line in logical_lines(text):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        word = s.split(None, 1)[0].upper()
        if word == "ARG":
            m = re.match(r"ARG\s+(\w+)=(\S+)", s, re.I)
            if m:
                env[m.group(1)] = m.group(2).strip("\"'")
        elif word == "FROM":
            toks = [t for t in s.split()[1:] if not t.startswith("--")]
            ref = expand(toks[0], env)
            if len(toks) >= 3 and toks[1].upper() == "AS":
                stages.add(toks[2].lower())
            if ref.lower() in stages:
                continue
            why = image_problem(ref, need_digest=True)
            if why:
                out.append(Finding(path, n, "from-unpinned", s, why))
        elif word == "RUN":
            out += install_findings(path, n, s, env)
        elif word == "ADD" and re.search(r"https?://\S*latest", s):
            out.append(Finding(path, n, "release-latest", s, "ADD of a `latest` URL: pin the version and verify the sha256"))
    return out


def check_workflow(path: str) -> list[Finding]:
    text = (ROOT / path).read_text()
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        s = line.split(" #", 1)[0].strip()
        if s.startswith("#"):
            continue
        m = re.match(r"-?\s*uses:\s*['\"]?([^'\"\s]+)", s)
        if m:
            ref = m.group(1)
            if ref.startswith("./"):
                continue
            if ref.startswith("docker://"):
                why = image_problem(ref[len("docker://"):], need_digest=True)
                if why:
                    out.append(Finding(path, n, "action-unpinned", line, why))
                continue
            sha = ref.rsplit("@", 1)[1] if "@" in ref else ""
            if not SHA40.match(sha):
                out.append(Finding(path, n, "action-unpinned", line,
                                   f"`{ref}`: pin the action to a commit SHA, keep the tag as a comment (`@<sha> # v1.2.3`)"))
        if re.match(r"runs-on:", s) and "-latest" in s:
            out.append(Finding(path, n, "runner-latest", line, "runner image alias `*-latest` moves: name the version (ubuntu-24.04)"))
        if re.search(r"\b(GITLEAKS_VERSION|version):\s*['\"]?latest\b", s):
            out.append(Finding(path, n, "tool-latest", line, "a tool version `latest`: pin it"))
    for n, line in logical_lines(text):
        if re.search(r"\b(pip3?|npm)\s+(install|i|add)\b|curl|wget|go\s+install|git\s+clone|releases/latest", line) \
                and not line.lstrip().startswith(("#", "echo")) and "echo " not in line.split("pip")[0][-10:]:
            out += install_findings(path, n, line, {})
    return out


def check_compose_or_doc(path: str) -> list[Finding]:
    out = []
    for n, line in enumerate((ROOT / path).read_text().splitlines(), 1):
        m = re.match(r"\s*-?\s*image:\s*['\"]?([^'\"\s#]+)", line)
        if not m:
            continue
        ref = m.group(1)
        if re.search(r"[<>…]|X\.Y|:local$|^\$\{?\w+\}?$", ref):  # placeholders, local builds
            continue
        why = image_problem(expand(ref, {}), need_digest=False)
        if why:
            out.append(Finding(path, n, "image-floating", line, why))
    return out


def check_gradle(path: str) -> list[Finding]:
    text = (ROOT / path).read_text()
    out = []
    if path.endswith("gradle-wrapper.properties") and "distributionSha256Sum=" not in text:
        out.append(Finding(path, 1, "gradle-wrapper-sha", "distributionUrl", "add `distributionSha256Sum` (from <distributionUrl>.sha256)"))
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith(("//", "#")):
            continue
        if re.search(r"""["'][^"'\s]*:[^"'\s]*\+["']|=\s*"[^"]*\+"|latest\.(release|integration)""", line):
            out.append(Finding(path, n, "gradle-dynamic", line, "dynamic dependency version: pin it in the version catalog"))
    return out


# ── locks ────────────────────────────────────────────────────────────────────

def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower())


def lock_pins(path: Path) -> tuple[dict[str, str], list[int]]:
    pins, unhashed = {}, []
    for n, line in logical_lines(path.read_text()):
        s = line.split("#", 1)[0].strip() if not line.lstrip().startswith("--hash") else line
        if not s or s.startswith("-"):
            continue
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([^\s;]+)", s)
        if not m:
            unhashed.append(n)
            continue
        pins[norm(m.group(1))] = m.group(3)
        if "--hash=sha256:" not in line:
            unhashed.append(n)
    return pins, unhashed


def requirement_lines(path: Path):
    for n, line in enumerate(path.read_text().splitlines(), 1):
        s = line.split(" #", 1)[0].split("\t#", 1)[0].strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith(("-r ", "--requirement ")):
            yield from requirement_lines(path.parent / s.split(None, 1)[1])
            continue
        if s.startswith("-"):
            continue
        yield path, n, s


def check_locks() -> list[Finding]:
    out = []
    if not LOCK_SCRIPT.exists():
        return out
    targets = re.findall(r'^\s*"(\S+\.lock)\s+\S+\s+\S+\s+([^"]+)"', LOCK_SCRIPT.read_text(), re.M)
    for lock, inputs in targets:
        lp = ROOT / lock
        rel = str(Path(lock))
        if not lp.exists():
            out.append(Finding(rel, 1, "lock-missing", lock, f"`{lock}` missing: run scripts/lock-requirements.sh"))
            continue
        pins, unhashed = lock_pins(lp)
        for n in unhashed:
            out.append(Finding(rel, n, "lock-unhashed", lock, "lock line without an exact version and `--hash`"))
        for inp in inputs.split():
            for src, n, req in requirement_lines(ROOT / inp):
                try:
                    r = Requirement(req) if Requirement else None
                except Exception:
                    r = None
                name = norm(r.name if r else re.match(r"[A-Za-z0-9._-]+", req).group())
                if r and r.marker and not r.marker.evaluate({"python_version": "3.14", "sys_platform": "linux"}):
                    continue
                got = pins.get(name)
                rp = str(src.relative_to(ROOT))
                if got is None:
                    out.append(Finding(rp, n, "lock-stale", req, f"`{req}` is not in {lock}: run scripts/lock-requirements.sh"))
                elif r and r.specifier and not r.specifier.contains(got, prereleases=True):
                    out.append(Finding(rp, n, "lock-stale", req, f"{lock} pins {name}=={got}, outside `{req}`: run scripts/lock-requirements.sh"))
    # every Dockerfile that installs a lock must install one the script generates
    known = {t[0] for t in targets}
    for df in tracked("*Dockerfile"):
        for n, line in logical_lines((ROOT / df).read_text()):
            m = re.match(r"\s*COPY\s+(\S+\.lock)\s", line)
            if m and m.group(1).endswith("requirements.lock") and m.group(1) not in known:
                out.append(Finding(df, n, "lock-orphan", line, f"`{m.group(1)}` is not generated by scripts/lock-requirements.sh (add it to TARGETS)"))
    # npm lockfiles next to a package.json. A member of an npm workspace
    # (apps/eri-cli/core, apps/eri-cli/cli) has no lock of its own: the workspace root's
    # lock records it under its relative path, and is checked against it.
    workspace_of: dict[str, tuple[Path, str]] = {}
    for pj in tracked("*package.json"):
        root_dir = (ROOT / pj).parent
        for member in json.loads((ROOT / pj).read_text()).get("workspaces", []):
            workspace_of[str((root_dir / member / "package.json").relative_to(ROOT))] = (root_dir / "package-lock.json", member)
    pi_pins: dict[str, set[str]] = {}
    for pj in tracked("*package.json"):
        manifest = json.loads((ROOT / pj).read_text())
        deps = manifest.get("dependencies", {})
        for name, ver in deps.items():
            if not EXACT_VERSION.match(ver):
                out.append(Finding(pj, 1, "npm-unpinned", f"{name}@{ver}", f"`{name}`: exact version in package.json, not `{ver}`"))
        lockp, key = workspace_of.get(pj, ((ROOT / pj).with_name("package-lock.json"), ""))
        if not lockp.exists():
            out.append(Finding(pj, 1, "npm-no-lock", pj, "package.json without package-lock.json"))
            continue
        pk = json.loads(lockp.read_text()).get("packages", {})
        locked = pk.get(key, {})
        if locked.get("dependencies", {}) != deps or (key and locked.get("devDependencies", {}) != manifest.get("devDependencies", {})):
            out.append(Finding(str(lockp.relative_to(ROOT)), 1, "npm-lock-stale", pj, "package-lock.json does not match package.json: npm install --package-lock-only"))
        if key:
            continue  # the workspace root's own entry walks the packages once
        for p, meta in pk.items():
            if p and not meta.get("link") and not meta.get("integrity") and p.startswith("node_modules/"):
                out.append(Finding(str(lockp.relative_to(ROOT)), 1, "npm-lock-unhashed", p, f"`{p}` has no integrity hash"))
            if p.startswith("node_modules/@earendil-works/") and "/node_modules/" not in p[len("node_modules/"):]:
                pi_pins.setdefault(str(lockp.relative_to(ROOT)), set()).add(meta.get("version", "?"))
    # One Pi in the whole repository (ADR 0006): the ERI Code sandbox image and
    # the eri CLI run the same engine, or the shared eri-pi layer would be
    # tested against one Pi and shipped with another.
    versions = {v for vs in pi_pins.values() for v in vs}
    if len(versions) > 1:
        detail = ", ".join(f"{lock}: {'/'.join(sorted(vs))}" for lock, vs in sorted(pi_pins.items()))
        for lock in sorted(pi_pins):
            out.append(Finding(lock, 1, "pi-pin-diverged", detail, f"Pi (@earendil-works/*) is pinned at different versions ({detail}): bump them together"))
    return out


# ── allow-list ───────────────────────────────────────────────────────────────

def load_allowlist():
    rules = []
    if not ALLOWLIST.exists():
        return rules
    for n, line in enumerate(ALLOWLIST.read_text().splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 4 or not parts[3]:
            raise SystemExit(f"{ALLOWLIST.name}:{n}: expected `path glob | rule | regex | reason`")
        rules.append({"glob": parts[0], "rule": parts[1], "re": re.compile(parts[2]), "reason": parts[3], "line": n, "used": 0})
    return rules


def allowed(f: Finding, rules) -> dict | None:
    for r in rules:
        if fnmatch.fnmatch(f.path, r["glob"]) and r["rule"] in ("*", f.rule) and r["re"].search(f.text):
            r["used"] += 1
            return r
    return None


def main() -> int:
    findings: list[Finding] = []
    for p in tracked("*Dockerfile", "*Dockerfile.*", "*.Dockerfile"):
        findings += check_dockerfile(p)
    for p in tracked(".github/workflows/*.yml", ".github/workflows/*.yaml", ".github/actions/*/action.yml"):
        findings += check_workflow(p)
    for p in tracked("*compose*.yml", "*compose*.yaml", "*.md"):
        findings += check_compose_or_doc(p)
    for p in tracked("*.gradle.kts", "*.gradle", "*libs.versions.toml", "*gradle-wrapper.properties"):
        findings += check_gradle(p)
    findings += check_locks()

    rules = load_allowlist()
    errors = 0
    for f in findings:
        r = allowed(f, rules)
        if r:
            if "--list" in sys.argv:
                print(f"allowed  {f.path}:{f.line} [{f.rule}] {f.msg}  ({ALLOWLIST.name}:{r['line']}: {r['reason']})")
            continue
        errors += 1
        print(f"::error file={f.path},line={f.line},title=pin-check {f.rule}::{f.msg}")
    for r in rules:
        if not r["used"]:
            print(f"::warning file=.github/pin-allowlist.txt,line={r['line']}::allow-list entry matches nothing any more: remove it")
    print(f"pin-check: {len(findings)} floating version(s) found, {len(findings) - errors} allow-listed, {errors} error(s)")
    if errors:
        print("How to pin each kind: docs/dev/pinning.md. A justified exception goes in .github/pin-allowlist.txt with its reason.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
