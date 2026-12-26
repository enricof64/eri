# Shared toolchains for the sandboxes

The ERI Code sandboxes mount one read-only cache of toolchains (SPEC §135, `docs/brain-assist/spec/0135-*`):
JDK 17/21/25, Gradle with a warm dependency cache, the Android SDK, Node 20/22/24 with an npm cache,
Python 3.11-3.14 with uv and wheels, Go with a module cache, Rust stable, Swift for Linux, xtool and a few
CLIs. The agents read **one generated page**, `TOOLCHAINS.md`, next to `env.sh` in `<toolchains>/current/`;
this file only says where the pieces live.

| Piece | Where |
|-------|-------|
| What is installed (versions, "latest" rules, pinned Swift) | `code-runner/toolchains/toolchains.yaml` |
| The filler (downloads, checksums, store, generations, smoke test) | `code-runner/scripts/toolchains_fill.py` |
| The catalog generator (`TOOLCHAINS.md`, `env.sh`), run by the filler on every fill | `code-runner/scripts/toolchains_catalog.py` |
| The weekly refresh the operator installs as `<toolchains>/update.sh` | `code-runner/scripts/toolchains_update.sh` |
| The iOS SDK step (Apple content, from a Mac you own) | `scripts/toolchains_ios_sdk_from_mac.sh` |
| What the sandbox sees (read-only mount, environment) | `code-runner/code_runner/toolchains.py` |

## The weekly update

`toolchains_update.sh` snapshots the filler from `origin/main` with `git archive` (no long-lived worktree),
reads the sandbox image from the `code-runner` container's configuration (`docker inspect`, never `exec`),
runs the filler in a throwaway container with `--mount` (a missing source is an error, not an empty directory),
and ends with a single `RESULT OK gen=...` or `RESULT FAIL rc=... step=...` line, also appended to
`update-history.log` (the cron redirect truncates `fill.log` on every run). Two locks: `.update.lock` for the
script, `tc/.fill.lock` for the filler. The filler runs a **smoke test of the new generation** (java, node,
python, rustc, gradle, go; Swift and xtool are reported only) before `current` moves; a failure leaves the
previous generation in place. Three generations are kept. By hand, heavy, so under the shared lock:

```sh
nice -n 10 flock -w 1800 /mnt/cache/projects/_locks/heavy.lock bash <toolchains>/update.sh # privacy-guard: allow
ERI_TC_REF=<branch> ...   # try a PR branch before it is merged
```

## Swift, xtool and the iOS SDK

Swift is pinned (it must match the Xcode of the Mac the SDK comes from; the map is
`swift.org/api/v1/install/releases.json`); swift.org gives a GPG signature, not a hash, so a bump means
verifying the `.sig` once and pinning the SHA-256 in the manifest. xtool comes from the GitHub release (its
asset digest is the checksum), unpacked because containers have no FUSE. The Swift toolchain needs system
libraries: on the code-sandbox image of 2026-12-22 `libncurses6`, `libxml2`, `libedit2` and `zlib1g-dev` are
missing, so `swift` does not start inside a sandbox until the image installs them (a Dockerfile change, its own
PR); the filler's smoke test reports it as a warning, not a failure.

The iOS SDK is Apple's: it is **never** in the manifest, the repository or a published artifact. The operator runs
`scripts/toolchains_ios_sdk_from_mac.sh` (host, key and Xcode path from environment variables, no defaults): it reads
the platform SDKs of an Xcode over SSH, builds `darwin.xtoolsdk` with `xtool sdk build` and registers it as the store
item `ios-sdk`; every later fill carries it forward (a test pins that).

## Agent brief (paste into agent prompts)

> Toolchains are cached offline at `/opt/eri-toolchains/current` (read-only; on the host, the `current` link of the
> toolchains directory). Read `TOOLCHAINS.md` there first and `. $ERI_TOOLCHAINS/env.sh` to activate JDK, Gradle,
> Android SDK, Node, Python, Go, Rust, Swift and the dependency caches. Do not download what is listed there; heavy
> host builds run under `nice -n 10 flock /mnt/cache/projects/_locks/heavy.lock`, only under `/mnt/cache`. If <!-- privacy-guard: allow -->
> something is missing, say so instead of installing it into the store.
