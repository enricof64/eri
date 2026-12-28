# Third-party components

The register of every third-party component that ERI **vendors, patches or pins on purpose**.
Licence texts and notices live in [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md); the
mechanisms that keep versions fixed live in [pinning.md](pinning.md). This page adds what neither
has: where each component comes from, which local patches it carries, how to update it, and the
version we last verified against ERI.

Ordinary dependencies resolved by a lock file (Python `requirements.lock`, Cargo, the Gradle
catalog, transitive npm packages) and ERI's own images are out of scope; see pinning.md.

## Policy

- **No automatic updates** for the components in the table. A person reviews new upstream versions
  periodically, checks that nothing ERI relies on broke, then bumps the pin and the
  `compatibility_tag` in one PR. A new version that nobody has reviewed is never merged by a bot.
- Pin means exact version (plus integrity hash, digest or commit), never a range or a floating tag.
- A local patch to a vendored copy is listed in the `patches` column and marked in the source.
  A missing hook in Pi is an upstream pull request first (ADR 0006), never a fork.
- Renovate: the rules for these rows (the `Pi` group, `openspec`, `codegraph`, the `wa-bridge (Go)`
  group and the `base images` group with digest pinning) carry `dependencyDashboardApproval`: an
  update only appears on the Dependency Dashboard and Renovate opens no PR until someone ticks it.
  Vulnerability alerts are not changed. Procedure:
  1. Tick the update on the Dependency Dashboard.
  2. Run the compat gate (for Pi the [Pi gate](#pi-compat-gate); for the others the checks in the
     `update` column).
  3. In the Renovate PR (or a manual bump) update the register row: `pinned`, `compatibility_tag`,
     `last_checked`.
- Side effect: `scripts/third-party-check.py --check` fails on such a PR until the same PR also updates
  the row (`pinned`, `compatibility_tag`, `last_checked`); the `--check` gate can therefore be red on a
  Renovate PR until the row is updated. That is intended: the register cannot
  silently fall behind the pins.

## Columns

| Column | Meaning |
|---|---|
| `id` | Stable key, used by `scripts/third-party-check.py` |
| `where` | Paths in this repository that hold the component or its pin (backticked, the check reads them) |
| `class` | `vendored-unmodified`, `vendored-patched`, `pinned-dependency` (npm, Go, build-time commit) or `upstream-image` (run as is) |
| `pinned` | The version in the repository today (the check compares it with the source where it can) |
| `patches` | What ERI changed, or `none` |
| `update` | The procedure |
| `last_checked` | When someone last looked at upstream for a newer version (ISO date); older than 60 days is reported as stale |
| `compatibility_tag` | The version verified against ERI. It equals `pinned` unless a bump is in review |

## The register

| id | where | class | upstream | pinned | patches | licence | update | last_checked | compatibility_tag |
|---|---|---|---|---|---|---|---|---|---|
| pi | `apps/eri-cli/cli/package.json`, `apps/eri-cli/core/package.json`, `code-sandbox/tools/package.json` (+ both locks) | pinned-dependency | https://github.com/earendil-works/pi (npm `@earendil-works/*`) | `1.12.0` | none (extension API only; ADR 0006) | MIT | Periodic review + [Pi gate](#pi-compat-gate) | 2026-12-27 | `1.12.0` |
| pi-advisor | `code-sandbox/pi-advisor` | vendored-patched | https://github.com/RimuruW/pi-advisor | `0.3.0` | crash detector and crash offer to the runner; `execute` refuses while off; `advisor:crash-offer` / `advisor:crash-accepted` events (SPEC 198, 203, 490). About 22% of the lines | MIT | Copy the release over the files, re-apply the marked ERI changes, run `code-runner/tests/test_advisor.py` and the Pi gate | 2026-12-27 | `0.3.0` |
| dav-server | `third-party/dav-server` | vendored-patched | https://github.com/messense/dav-server-rs | `0.12.1` | 3 patches in `PATCHES.md` (href encoding, drive-prefix check, empty collection element) | Apache-2.0 | Copy the release, re-apply `PATCHES.md`, run the rust workspace tests of the Files server | 2026-12-27 | `0.12.1` |
| whatsmeow | `wa-bridge/go.mod` | pinned-dependency | https://github.com/tulir/whatsmeow | `v0.0.0-20261222190848-64f7de68a738` | none | MPL-2.0 | Manual: review upstream, run `go test ./...` in `wa-bridge`, then bump the pseudo-version. No automatic updates | 2026-12-27 | `v0.0.0-20261222190848-64f7de68a738` |
| codegraph | `codegraph/Dockerfile` | pinned-dependency | https://github.com/colbymchenry/codegraph (npm `@colbymchenry/codegraph`) | `1.6.2` | none | MIT | Edit `ARG CODEGRAPH_VERSION`, rebuild, run `image-smoke.sh codegraph` | 2026-12-27 | `1.6.2` |
| openspec | `code-sandbox/tools/package.json` (+ lock) | pinned-dependency | https://github.com/Fission-AI/OpenSpec (npm `@fission-ai/openspec`) | `1.14.3` | none | MIT | Edit the pin, `npm install --package-lock-only`, run the sandbox smoke | 2026-12-27 | `1.14.3` |
| floorplan | `code-sandbox/Dockerfile` (`FLOORPLAN_COMMIT`) | pinned-dependency | https://github.com/haydenschmitty/floorplan | `70be3f40f9c2e061290b76027f180d9ff892edd6` | none | MIT | New commit + its `CHECKSUMS.txt` hash; keep `code_runner/maps.py` in step | 2026-12-27 | `70be3f40f9c2e061290b76027f180d9ff892edd6` |
| archify | `code-sandbox/Dockerfile` (`ARCHIFY_COMMIT`) | pinned-dependency | https://github.com/tt-a1i/archify | `208acba8d412335185b2056fedf54b3405df43fb` | none | MIT | New commit + the tree sha256; keep `code_runner/maps_archify.py` in step | 2026-12-27 | `208acba8d412335185b2056fedf54b3405df43fb` |
| leaflet | `eri-brain-dashboard/vendor/leaflet` | vendored-unmodified | https://leafletjs.com | `1.9.4` | none | BSD-2-Clause | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `1.9.4` |
| leaflet-heat | `eri-brain-dashboard/vendor/leaflet-heat` | vendored-unmodified | https://github.com/Leaflet/Leaflet.heat | `0.2.0` | none | BSD-2-Clause | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `0.2.0` |
| d3 | `eri-brain-dashboard/vendor/d3` | vendored-unmodified | https://d3js.org | `7.8.5` | none | ISC | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `7.8.5` |
| 3d-force-graph | `eri-brain-dashboard/vendor/3d-force-graph` | vendored-unmodified | https://github.com/vasturiano/3d-force-graph | `1.80.0` | none | MIT | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `1.80.0` |
| qrcode-generator | `eri-brain-dashboard/vendor/qrcode-generator` | vendored-unmodified | https://github.com/kazuhikoarase/qrcode-generator | `2.0.4` | none | MIT | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `2.0.4` |
| protomaps-leaflet | `eri-brain-dashboard/vendor/protomaps-leaflet` | vendored-unmodified | https://github.com/protomaps/protomaps-leaflet | `5.1.0` | none | BSD-3-Clause | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `5.1.0` |
| maplibre-gl | `eri-brain-dashboard/vendor/maplibre-gl` | vendored-unmodified | https://maplibre.org | `5.24.0` | none | BSD-3-Clause | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `5.24.0` |
| maplibre-gl-leaflet | `eri-brain-dashboard/vendor/maplibre-gl-leaflet` | vendored-unmodified | https://github.com/maplibre/maplibre-gl-leaflet | `0.1.4` | none | ISC | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `0.1.4` |
| pdfjs | `eri-brain-dashboard/vendor/pdfjs` | vendored-unmodified | https://mozilla.github.io/pdf.js/ (npm `pdfjs-dist`) | `6.5.438` | none | Apache-2.0 (+ BSD-3-Clause, BSD-2-Clause fallbacks) | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `6.5.438` |
| brand-icons | `eri-brain-dashboard/vendor/brand-icons` | vendored-unmodified | https://simpleicons.org | `16.41.0` | none | CC0-1.0 | Replace the file from the upstream release, update `eri-brain-dashboard/vendor/README.md` and `vendor/SHA256SUMS`, open the Map/Graph/Files preview by hand | 2026-12-27 | `16.41.0` |
| mermaid-tiny | `brain-assist/assist/artifacts/static/mermaid.tiny.js` | vendored-unmodified | https://github.com/mermaid-js/mermaid (npm `@mermaid-js/tiny`) | `12.1.0` | none | MIT | Replace the file, update `static/README.md`, run `tests/test_artifacts.py` | 2026-12-27 | `12.1.0` |
| marked | `brain-assist/assist/artifacts/static/marked.umd.js` | vendored-unmodified | https://github.com/markedjs/marked | `18.1.0` | source-map comment removed | MIT | Replace the file, update `static/README.md`, run `tests/test_artifacts.py` | 2026-12-27 | `18.1.0` |
| openui | `brain-assist/assist/artifacts/static/openui-bundle.min.js`, `brain-assist/assist/artifacts/static/openui-styles.css` | vendored-unmodified | https://github.com/thesysdev/openui (npm `@openuidev/browser-bundle`) | `0.2.1` | none | MIT | Replace both files, update `static/README.md`, run `tests/test_artifacts.py` | 2026-12-27 | `0.2.1` |
| maplibre-gl-artifacts | `brain-assist/assist/artifacts/static/maplibre-gl.js`, `brain-assist/assist/artifacts/static/maplibre-gl.css` | vendored-unmodified | https://maplibre.org | `5.24.0` | none | BSD-3-Clause | Replace both files, update `static/README.md`, run `tests/test_artifacts.py` | 2026-12-27 | `5.24.0` |
| img-llama-swap | `docker-compose.models.yml`, `docker-compose.models-gpu.yml` | upstream-image | https://github.com/mostlygeek/llama-swap | `ghcr.io/mostlygeek/llama-swap:v278-cpu-b12921@sha256:629f5cdbe73727f156836909b8f96f372dd92db6a288dab096ac42d9c4d38608` (cuda variant `v278-cuda-b12921`) | none | MIT | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `v278-cpu-b12921` |
| img-speaches | `docker-compose.models.yml` | upstream-image | https://github.com/speaches-ai/speaches | `ghcr.io/speaches-ai/speaches:0.9.0-rc.3-cpu@sha256:2163775b6df5e451a71200e8f675fed68dbd8ab184fc604453d549e486f22fd2` | none | MIT | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `0.9.0-rc.3-cpu` |
| img-infinity | `docker-compose.yml` | upstream-image | https://github.com/michaelfeil/infinity | `michaelf34/infinity:0.0.77@sha256:11e8b3921b9f1a58965afaad4a844c435c9807cbc82c51e47cb147b7d977fc88` | none | MIT | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `0.0.77` |
| img-caddy | `docker-compose.yml` | upstream-image | https://caddyserver.com | `caddy:2.11.8-alpine@sha256:f6228111e5fafa1a5238258d0858e103f10599b8d1659a146e7726681a002bb9` | none | Apache-2.0 | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `2.11.8-alpine` |
| img-clamav | `docker-compose.yml` | upstream-image | https://www.clamav.net | `clamav/clamav:1.5.5@sha256:cc5dfc094ba3afcec914ce00a860e9263d24ac6625131fc69c943cdd2bae5f56` | none | GPL-2.0-only | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `1.5.5` |
| img-gotenberg | `docker-compose.yml` | upstream-image | https://github.com/gotenberg/gotenberg | `gotenberg/gotenberg:8.38.1@sha256:aa552cc115db488e0f0bcb07446aac13071ad51505b642c84bb894500907b42b` | none | MIT | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `8.38.1` |
| img-radicale | `docker-compose.contacts.yml` | upstream-image | https://radicale.org | `kozea/radicale:3.9.1@sha256:e5e53d3f77566a8b4ca3e307d950e75c9b82b38d11e953c0394a342e3aa25c90` | none | GPL-3.0-or-later | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `3.9.1` |
| img-mariadb | `docker-compose.contacts.yml` | upstream-image | https://mariadb.org | `mariadb:11.8.8@sha256:efb4959ef2c835cd735dbc388eb9ad6aab0c78dd64febcd51bc17481111890c4` | none | GPL-2.0-only | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `11.8.8` |
| img-monica | `docker-compose.contacts.yml` | upstream-image | https://github.com/monicahq/monica | `monica:4.1.2@sha256:5f284189a14792883675e15f03c04446b6947209f8006417b9f935136e19b73a` | none | AGPL-3.0 | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `4.1.2` |
| img-office-editor | `docs/operate/office/compose.office-editor.yml` (documented example, not deployed) | upstream-image | https://github.com/ONLYOFFICE/DocumentServer | `onlyoffice/documentserver:10.0.0.1@sha256:ca17889f10b11141cc6441836aebdd2835cf3e1b49681b2fd6e155c94b7850b3` | none | AGPL-3.0 (separate service, reached over HTTP only; never linked or copied into ERI) | Review the upstream notes, bump tag and digest in the example, re-run the WOPI checks of `docs/operate/office-editor.md` against it, never automatic (no automatic update policy) | 2026-12-28 | `10.0.0.1` |
| img-pgvector | `docker-compose.core.yml` | upstream-image | https://github.com/pgvector/pgvector | `pgvector/pgvector:0.8.7-pg16-bookworm@sha256:7b822b0aac60967beb1ea5e576b8602c94c300a157d187f385ae3e0da199b90a` | none | PostgreSQL Licence | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `0.8.7-pg16-bookworm` |
| img-oauth2-proxy | `docker-compose.yml` | upstream-image | https://github.com/oauth2-proxy/oauth2-proxy | `quay.io/oauth2-proxy/oauth2-proxy:v7.15.5@sha256:8498b0d0ef0a7b29686414000a08aee467f02d0299c9ed1e006a8f33fc017916` | none | MIT | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `v7.15.5` |
| img-searxng | `docker-compose.yml` | upstream-image | https://github.com/searxng/searxng | `searxng/searxng:2026.11.13-219b63b20@sha256:048e613ce4a7ddc35dfb05a0b8ede795a054187b3c3b89518adc37d5e03a8297` | none | AGPL-3.0 | Review the upstream notes, bump tag and digest in the compose file, `image-smoke.sh`-style start and health check, never automatic | 2026-12-27 | `2026.11.13-219b63b20` |
| img-livekit | `docker-compose.video.yml` | upstream-image | https://github.com/livekit/livekit | `livekit/livekit-server:v1.14.1@sha256:d5156d09b1053fd51a11d4cb568031185813044ea6a93a19363705fa270b1b3c` | none | Apache-2.0 | Review the upstream notes, bump tag and digest in the compose file, start it with the video overlay and run the join smoke of `docs/operate/video-calls.md`, never automatic | 2026-12-28 | `v1.14.1` |
| livekit-client | `brain-assist/assist/video_calls/static/vendor` | vendored-unmodified | https://github.com/livekit/client-sdk-js (npm `livekit-client`) | `2.26.3` | none | Apache-2.0 | `npm pack livekit-client@<new>`, replace `livekit-client.umd.js` and `livekit-client.e2ee.worker.js`, update `static/vendor/README.md`, run `tests/test_video_calls.py` and a real call between two browsers; keep the server image (`img-livekit`) in the same minor series | 2026-12-28 | `2.26.3` |

`last_checked` was seeded on 2026-12-27 from the pins in the repository; the first periodic review
replaces it with the date of a real look at upstream.

## Periodic review

Every two months (the stale report starts nagging after 60 days), or when a security advisory
names a component:

1. See what is due and what is pinned today:
   ```
   python3 scripts/third-party-check.py --list
   python3 scripts/third-party-check.py --stale
   ```
2. For each row, look at upstream: the release page or `npm view <package> version`,
   `cargo search dav-server`, the tag list of the image. Read the release notes between `pinned` and
   the newest version for anything ERI touches (see the touch points below for Pi).
3. Nothing newer, or nothing worth taking: set `last_checked` to today. Done.
4. Something to take: change the pin at its source (the `where` column), run the checks named in the
   `update` column, and set `compatibility_tag` to the new version and `last_checked` to today in the
   same commit. For Pi use the gate below. For images also bump the digest; the PR's CI starts the image.
5. If a check fails, do not bump. Write the reason in the PR or issue, leave `compatibility_tag` at the
   old version, and set `last_checked` to today so the row stops being stale while the problem is open.
6. `python3 scripts/third-party-check.py --check` must pass: every vendored directory has a row and
   every pin in the table still matches its source.

The same script runs in CI. `--check` blocks; `--stale` only reports.

## Pi compat gate

Pi is consumed by an exact npm pin with lock integrity in `apps/eri-cli` (CLI and shared layer) and
`code-sandbox/tools` (sandbox image); the `pi-pin-diverged` rule of `pin-check.py` keeps both on one
version. Before a new Pi version is taken, run the manual workflow **Third-party compat gate**
(Actions, `workflow_dispatch`, input `pi_version`). It applies the candidate version to a throw-away
copy and runs:

| Job | What it proves |
|---|---|
| CLI and shared layer | `npm ci`, type check, build and `npm test` in `apps/eri-cli`: unit tests, TUI text snapshots, and the built CLI end to end against the fake model endpoint (`cli/test/fake-llm.ts`), including `eri acp` (`acp.e2e.test.ts`) |
| Sandbox image | `docker build` of `code-sandbox` with the candidate, `image-smoke.sh code-sandbox` (`pi --version`, OpenSpec, toolchain), then Pi loads the ERI runner entry and the advisor with `-e` and reports no `Failed to load extension` |

Run the same locally from `apps/eri-cli` with `npm ci && npm run lint && npm test`.

When the gate is green, bump in one PR: the three `package.json` files, both lock files
(`npm install --package-lock-only` in `apps/eri-cli` and in `code-sandbox/tools`), and this table.
Check `python3 .github/scripts/pin-check.py --list` afterwards.

### ERI's touch points into Pi

Read the Pi release notes for these before running the gate; the tests cover them but a rename may
only show as a type error or a changed output.

1. **Extension API**: `ExtensionAPI`, `ExtensionContext` and the event names used by
   `apps/eri-cli/core/src` (38 files import `@earendil-works/pi-coding-agent`; `pi-tui` and `pi-ai` are
   used by a few).
2. **Provider registration**: `ProviderConfig`, `convertToLlm` and the model list the CLI and the runner
   feed to Pi.
3. **Shell**: `getShellConfig` and how Pi runs the bash tool, which the command gate wraps.
4. **Process modes**: `-p --mode json` (sub-agents, `core/src/subagents.ts`), `--mode rpc` (the ACP
   bridge, `cli/src/acp.ts`), `-e <file>` extension loading, `--access`, `PI_OFFLINE`, `PI_SKIP_VERSION_CHECK`.
5. **Layout of the installed package**: the sandbox links `dist/bundle/cli.js` as `pi`
   (`code-sandbox/Dockerfile`), and `core/test/themes.test.ts` reads the theme files under `dist/`.
   A moved file is the most likely silent break.
6. **Branding and licence**: `eri about` and `third-party/pi-LICENSE` name the Pi version and holder;
   compare the upstream `LICENSE` when bumping.

## Checks in CI

- `python3 scripts/third-party-check.py --check` (blocking, in the gates job): rows exist for every
  vendored directory, pins match their sources, dates parse.
- `python3 scripts/third-party-check.py --stale` (non-blocking): rows not reviewed for 60 days.
- `sha256sum --check eri-brain-dashboard/vendor/SHA256SUMS` (blocking): the vendored dashboard files
  are byte-identical to what was reviewed. When you replace a vendored file, regenerate the list
  with the command in `eri-brain-dashboard/vendor/README.md`.
