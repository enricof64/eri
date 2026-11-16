## 135. Shared read-only toolchains for the sandboxes (2026-10-30, branch `feat/sandbox-toolchains`)

A session that builds an Android app used to spend ~15 minutes downloading JDK 21, the Android SDK and the Gradle
dependencies into `/work/.toolchain`, every session, and in the default regime (no internet in the sandbox) it could
not download them at all. Now the operator fills ONE host directory and every sandbox mounts it **read-only**.

**135.1 Layout** (`CODE_TOOLCHAINS_DIR`, a host path, e.g. `/srv/eri-toolchains/tc`; written only by the filler):
`store/<item>-<key>/` immutable items (one per tool and resolved version, built in `store/.tmp-*` and renamed when
complete, never modified afterwards); `gens/<id>/` a view of relative symlinks into `store/` + `bin/` +
`eri-toolchains.json` (items, versions, sizes, links); `current -> gens/<id>`, swapped atomically (symlink + rename).
A running sandbox never sees a half-written file; the previous generations and their items stay until `--keep`
(default 3) newer ones exist. The bind source must be strictly below a `DOCKER_PROXY_BIND_ROOTS` entry and canonical
(§25.1), hence the extra level (`…/eri-toolchains/tc` under the bind root `…/eri-toolchains`).

**135.2 Mount and environment** (`code_runner/toolchains.py`). When `<dir>/current` exists (the runner looks at
`CODE_TOOLCHAINS_RUNNER_DIR`, default the same path, mounted read-only into code-runner), `engine_argv` and the check
oracle (`check_argv`, so `./gradlew test` works without network) add `-v <dir>:/opt/eri-toolchains:ro`, a per-session
WRITABLE cache `<state>/sessions/<sid>/cache` at `~/.cache` (on disk, removed with the session; HOME stays the 512 MB
tmpfs), and only the variables whose target exists. The image's PATH stays first (Pi runs on the image's node; the
image's python3 stays the default); the toolchains are appended. Per tool:

| Tool | Read-only part | Writable part |
| --- | --- | --- |
| JDK (Temurin 17/21/25) | `JAVA_HOME=…/jdk/default` (manifest default), `ERI_JDK_<n>`, `JAVA_HOME_<n>_X64` | — |
| Gradle | distributions on PATH; the wrapper finds them through per-session links (`wrapper/dists/<name>/<hash>/` + `.ok` marker: the wrapper locks a file there first, so it cannot be read-only); `GRADLE_RO_DEP_CACHE=…/gradle/ro-cache` (Gradle's official read-only dependency cache, lock files removed); `org.gradle.java.installations.paths` lists every JDK | `GRADLE_USER_HOME=~/.cache/gradle` |
| Android SDK | `ANDROID_HOME=ANDROID_SDK_ROOT=…/android-sdk` (sdkmanager cannot add packages there) | `~/.android` |
| npm / pnpm / yarn | Node 20/22/24 under `…/node/<major>/bin` (pnpm, yarn installed with each npm; `node/default/bin` on PATH after the image's node) | `npm_config_cache=~/.cache/npm`, seeded ONCE per session with a copy of the warm cache (npm writes its index in place: a shared read-only cache is not safe), `npm_config_prefer_offline=true`, global prefix and pnpm store under `~/.cache` |
| Python / uv / pip | python-build-standalone 3.11–3.14 as `python3.X` on PATH (uv and pip find them: no interpreter download); `uv`; wheels via `UV_FIND_LINKS`/`PIP_FIND_LINKS` | `UV_CACHE_DIR`, `PIP_CACHE_DIR` |
| Go | `GOROOT` on PATH; `GOPROXY=file://…/go/proxy,https://proxy.golang.org,direct` (the module cache's `cache/download` layout, with `sumdb/sum.golang.org/supported` so cached modules verify offline) | `GOPATH`, `GOCACHE`, `GOTMPDIR` (/tmp is noexec) |
| Rust | the stable toolchain's `bin` on PATH (rustc, cargo, clippy, rustfmt, wasm32 target); linking uses the C toolchain already baked into `code-sandbox` below, since rustup's minimal profile ships no linker of its own | `CARGO_HOME=~/.cache/cargo` |
| CLIs | `bin/` (jq; the image has rg and fd) | — |

No credential is ever mounted: the directory holds only public artifacts. iOS is not possible on this Linux host
(Xcode and the Apple SDKs run only on macOS): a future macOS runner would carry its own cache.

**135.7 The C toolchain (2026-11-02).** `cargo check`/clippy don't need a linker, but `cargo build`/`cargo test`
do, and plenty of Python/Node packages compile a native extension on install — none of that worked before: the
image had no `cc`. `code-sandbox/Dockerfile` now installs `gcc g++ make libc6-dev pkg-config libssl-dev`
alongside the other apt packages (same `--no-install-recommends`, same "not pinned" rule as the rest of
`apt-get install`, [`docs/dev/pinning.md`](../../dev/pinning.md)). It is part of the image, not the §135 mount: a
session has it even with `CODE_TOOLCHAINS_DIR` unset. The image smoke test (`code-sandbox` case in
`.github/scripts/image-smoke.sh`) compiles and runs a one-line C program so a toolchain that installs but
cannot actually link does not go green.

**135.3 The filler** (`code-runner/scripts/toolchains_fill.py`, manifest `code-runner/toolchains/toolchains.yaml`)
is run by the operator on the host in a throwaway container with a normal network (the code-sandbox image has
Python, PyYAML, git and cp). `latest` versions are resolved online each run (Adoptium, services.gradle.org,
nodejs.org, go.dev, the Rust stable channel, GitHub releases, Google's SDK repository XML); every download is checked
against a published SHA-256 (SHA-1 from the repository XML for cmdline-tools; sdkmanager, uv and rustup verify their
own packages). An item whose key did not change is not downloaded again. Warm caches (Gradle dependencies through a
synthetic build with `latest.release` + pre-releases demoted, and through every resolvable configuration of the
`--warm-project` builds; npm; wheels; Go modules) are rebuilt incrementally from a copy of the previous item. The
Android SDK requires `--accept-android-licenses` (the operator's decision). `--only`, `--no-warm`, `--dry-run`,
`--keep`; a lock file prevents two fills on one root.

**135.4 Guidance.** The session prompt gets a note (only what exists): the cache path, JDK versions and how to pick one
for one command (`JAVA_HOME=$ERI_JDK_17 ./gradlew …`), "use these before downloading, never install toolchains into
/work, download what is missing into ~/.cache and say what was missing".

**135.5 Misses.** A missing tool is still downloaded by the session into its writable area, as before. The runner spots
it in the bash steps (Gradle distribution downloads, `Could not resolve g:a:v`, `go: downloading`, uv's
`Downloading cpython-…`, pip/uv "not found", npm registry failures, cargo `Downloaded`, sdkmanager/JDK/Node/Go/Rust
download URLs): one `toolchain_miss` event per item and session (at most 50), a `toolchain miss:` log line, and a JSON
line in `<state>/toolchain-misses.jsonl`, the operator's list for extending the manifest.

**135.6 Off by default.** `CODE_TOOLCHAINS_DIR` unset, missing or without `current` = the sandbox starts exactly as
before (a warning is logged once). Tests: `code-runner/tests/test_toolchains.py` (mount read-only, env, feature off,
cache seeding, wrapper hash, misses), `code-runner/tests/test_toolchains_fill.py` (manifest, immutable store, atomic
swap, prune, carry-over, archive safety).

