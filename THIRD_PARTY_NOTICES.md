# Third-party notices

ERI is released under the [Mozilla Public License 2.0](LICENSE) (releases before the change stay
MIT or AGPL-3.0-only, as published; MIT text: [`LICENSES/MIT-pre-agpl.txt`](LICENSES/MIT-pre-agpl.txt)). It contains, bundles
or depends on work by other people, released under their own licences. This
file lists all of it, with the notices those licences ask for.

It answers three questions, in this order:

1. [What is **inside this repository**](#1-inside-this-repository) and was not
   written here: adapted text and code, vendored libraries, fonts and images.
2. [What gets **built into the published artefacts**](#2-dependencies) (the
   container images on GHCR, the Android APKs) from declared dependencies.
3. [What **runs alongside** ERI](#3-runs-alongside-not-included) but is
   neither in the repository nor in its images: services you deploy yourself,
   models and data downloaded at runtime.

People, projects and articles whose *ideas* shaped the design are thanked in
[CREDITS.md](CREDITS.md). Ideas are not licensed; they are credited there.

`.github/scripts/licence-check.py` runs in CI: a dependency declared in a
`requirements*.txt`, `go.mod`, the Gradle version catalog or a Dockerfile
`npm install -g` must be listed here, and a new copyleft or non-commercial
Python licence fails the check until someone decides about it.

---

## 1. Inside this repository

### 1.1 Adapted text and code

| Where | Upstream | Licence | What was taken | Notice |
|---|---|---|---|---|
| `brain-assist/assist/skills/builtin/adhd-focus.md` | [i-have-adhd](https://github.com/ayghri/i-have-adhd) by Ayoub Ghriss | MIT | The behaviour rules of the skill, translated into Italian and adapted to ERI's tools (timers, tasks, agenda) | `brain-assist/assist/skills/builtin/NOTICE` (full MIT text) |
| `apps/eri-cli/core/prompts/*.md` (also copied into the `code-runner` image) | [OpenSpec](https://github.com/Fission-AI/OpenSpec) 1.14.1, OpenSpec Contributors | MIT | A compact translation of the `opsx-{propose,apply,verify,archive}` workflow prompts, rewritten for a runner-driven flow | `apps/eri-cli/core/prompts/NOTICE` (full MIT text) |
| `apps/eri-cli/core/src/checkpoints.ts` | [Pi](https://github.com/earendil-works/pi) example `git-checkpoint.ts` | MIT | The idea of a git snapshot per turn to restore code state; the implementation is rewritten on a temporary index and private refs | the Pi licence text already shipped (`apps/eri-cli/cli/third-party/pi-LICENSE`) |
| `apps/eri-cli/core/src/worktools.ts` | Pi (`@earendil-works/pi-coding-agent`) examples `todo.ts` and `question.ts`, earendil-works | MIT | The shape of a todo tool whose state lives in tool-result details (restored on resume) and of a question tool with options, rewritten for ERI (JSON-schema parameters, widget, no-terminal behaviour, ERI texts) | Pi's MIT text in `apps/eri-cli/cli/third-party/pi-LICENSE`, shown by `eri about --license` |
| `apps/eri-cli/core/src/subagents.ts`, `apps/eri-cli/core/agents/*.md` | [Pi](https://github.com/earendil-works/pi) (`examples/extensions/subagent`) by Mario Zechner, Earendil Works | MIT | The design of the `subagent` extension (child process in JSON mode, agents as markdown with frontmatter) and the role texts of scout/planner/reviewer, rewritten around ERI's permissions | `apps/eri-cli/cli/third-party/pi-LICENSE` (also `eri about --license`) |
| `apps/brain-android/core/scanengine/src/` (sheet detection, refinement, plausibility gate, deskew, white balance and shadow removal, sharpness, lens picker, quad IoU and score) | [OpenScan](https://github.com/alexeygrigorev/openscan) by Alexey Grigorev, through the fork `enricof64/Scan` | Apache-2.0 | The scanning engine code, repackaged: package and module layout changed, the fork's app, database, network and learned-detector code left out, deskew corners filled white | Per-file header (SPDX, copyright, "modified" note), `apps/brain-android/core/scanengine/NOTICE.md`, full text in `LICENSES/Apache-2.0.txt` |

Checked and **not** derived from upstream code (so no notice is required; the
projects are credited in [CREDITS.md](CREDITS.md)):

- `integrations/hermes/` implements the `MemoryProvider` interface of
  [Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT). Only the
  hook names and signatures come from Hermes; the bodies are this project's.
- `noop-bridge/` reads the SQLite store of
  [noop_sync](https://github.com/bhelm/noop_sync) and the
  [NOOP push protocol](https://github.com/ryanbr/noop/blob/main/docs/PUSH_PROTOCOL.md).
  No code was copied (a line-by-line comparison with `noop_sync.py` finds only
  two generic `with closing(...)` lines in common). Protocol and schema facts
  are not copyrightable, and NOOP's licence says so explicitly.
- (Retired 2026-12-01, SPEC §810: the `agentmemory/` and `agentmemory-gateway/`
  directories are no longer in the repository; this entry records the history.)
  They installed [agentmemory](https://github.com/rohitg00/agentmemory) from npm at build time
  and proxy its HTTP API; the image installs a pinned release and ships its own
  engine config (`agentmemory/iii-config.yaml`, derived from upstream's).
  No agentmemory source is in this repository.
- `brain-assist/assist/importers/owi.py` reads
  [Open WebUI](https://github.com/open-webui/open-webui)'s export format. The
  question cards of SPEC §22.1 are a reimplementation of an Open WebUI idea; no
  Open WebUI code was copied (its licence, BSD-3 plus branding clauses since
  v0.6.6, would otherwise apply).
- `apps/brain-android/.../calls/RecordingName.kt` parses the *file names*
  written by ShizuCallRecorder (GPL-3.0). It reads the naming format only; no
  code was taken.
- `.github/scripts/build-una-volta.sh` comes from another repository by the
  same author (acme-care); same copyright holder.
- `apps/brain-android/.../offline/ModelFiles.kt` contains the SHA-256 round
  constants, which are defined by FIPS 180-4 and are not anyone's work.

These were verified with a line-overlap comparison (lines of 45+ characters,
whitespace-normalised) of every source file against agentmemory, mem0,
Hermes Agent, CodeGraph, Graphify, Open WebUI and i-have-adhd on 2026-10-14.
Nothing beyond generic one-liners matched.

### 1.2 Vendored libraries

Served from this repository instead of a CDN. Each keeps its licence file next
to it.

| Path | Component | Version | Licence | Copyright |
|---|---|---|---|---|
| `code-sandbox/pi-advisor/` | [pi-advisor](https://github.com/RimuruW/pi-advisor), the advisor tool of Pi, **copied with ERI changes** (crash detector and crash offer, marked in the source; list in `VENDORED.md` and in `docs/dev/third-party.md`); also bundled, with its `LICENSE`, in the `eri` CLI package (`@enricof64/eri-pi/advisor/`, SPEC §480) | 0.3.0 | MIT | © 2026 RimuruW (`LICENSE`) |
| `eri-brain-dashboard/vendor/leaflet/` | [Leaflet](https://leafletjs.com/) (JS, CSS, marker images) | 1.9.4 | BSD-2-Clause | © 2010-2023 Volodymyr Agafonkin |
| `eri-brain-dashboard/vendor/pdfjs/` | [PDF.js](https://mozilla.github.io/pdf.js/) (legacy build, worker, JBIG2 and JPEG 2000 JS fallbacks), unmodified | 6.5.438 | Apache-2.0; `wasm/jbig2_nowasm_fallback.js` BSD-3-Clause (PDFium), `wasm/openjpeg_nowasm_fallback.js` BSD-2-Clause (OpenJPEG); texts in `vendor/pdfjs/LICENSE` and `vendor/pdfjs/wasm/LICENSE_*` | © Mozilla Foundation; PDFium Authors; OpenJPEG contributors |
| `brain-assist/assist/video_calls/static/vendor/` | [livekit-client](https://github.com/livekit/client-sdk-js) (UMD bundle and E2EE worker), unmodified (`LICENSE-livekit-client`) | 2.26.3 | Apache-2.0 | © LiveKit, Inc. |
| `eri-brain-dashboard/vendor/leaflet-heat/` | [Leaflet.heat](https://github.com/Leaflet/Leaflet.heat), includes [simpleheat](https://github.com/mourner/simpleheat) | 0.2.0 | BSD-2-Clause | © 2014 Vladimir Agafonkin |
| `eri-brain-dashboard/vendor/brand-icons/` | [Simple Icons](https://simpleicons.org/) (16 monochrome SVG marks, unmodified, also inlined as path data in `js/settings/conn-icon-paths.js`; the marks are trademarks of their owners, shown only to identify the service they stand for (nominative use), with no sponsorship or endorsement implied) | 16.41.0 | CC0-1.0 (`vendor/brand-icons/LICENSE.md`) | Simple Icons contributors |
| `eri-brain-dashboard/vendor/d3/` | [D3](https://d3js.org/) | 7.8.5 | ISC | © 2010-2023 Mike Bostock |
| `eri-brain-dashboard/vendor/3d-force-graph/` | [3d-force-graph](https://github.com/vasturiano/3d-force-graph) UMD build (`3d-force-graph.min.js`), unchanged; bundles [three.js](https://threejs.org/) 0.183 (MIT, `LICENSE.three`), three-forcegraph, three-render-objects, kapsule, accessor-fn, d3-force-3d (MIT/ISC) and ngraph (BSD-3-Clause), whose notices are kept inside the file | 1.80.0 | MIT | © 2017 Vasco Asturiano (`LICENSE`); © 2010-2026 three.js authors |
| `eri-brain-dashboard/vendor/protomaps-leaflet/` | [protomaps-leaflet](https://github.com/protomaps/protomaps-leaflet), unchanged (`LICENSE`) | 5.1.0 | BSD-3-Clause | © 2021-2024 Protomaps LLC |
| `eri-brain-dashboard/vendor/maplibre-gl/` | [MapLibre GL JS](https://maplibre.org/) CSP build (JS, worker, CSS), unchanged (`LICENSE`) | 5.24.0 | BSD-3-Clause | © 2023 MapLibre contributors (bundles code © 2014 Mapbox) |
| `eri-brain-dashboard/vendor/maplibre-gl-leaflet/` | [@maplibre/maplibre-gl-leaflet](https://github.com/maplibre/maplibre-gl-leaflet), unchanged (`LICENSE`) | 0.1.4 | ISC | © 2021 MapLibre contributors |
| `eri-brain-dashboard/vendor/qrcode-generator/` | [qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator) | 2.0.4 | MIT | © 2009 Kazuhiko Arase (header in the file) |
| `brain-assist/assist/artifacts/static/mermaid.tiny.js` | [Mermaid](https://mermaid.js.org/) tiny build; bundles DOMPurify (MPL-2.0 or Apache-2.0, used under Apache-2.0), lodash (MIT), d3 (ISC), dagre (MIT), khroma (MIT) and others, whose notices are kept inside the file | 12.1.0 | MIT | © 2014-2022 Knut Sveidqvist (`LICENSE.mermaid`) |
| `brain-assist/assist/artifacts/static/openui-bundle.min.js`, `openui-styles.css` | [OpenUI](https://github.com/thesysdev/openui) browser bundle (`@openuidev/react-lang` + `@openuidev/react-ui`); bundles React (MIT) and other dependencies whose notices are kept inside the file | 0.2.1 | MIT | © 2011-2024 Thesys Inc. (`LICENSE.openui`) |
| `brain-assist/assist/artifacts/static/maplibre-gl.js`, `maplibre-gl.css` | [MapLibre GL JS](https://maplibre.org/) | 5.24.0 | BSD-3-Clause | © 2023 MapLibre contributors (`LICENSE.maplibre`) |
| `brain-assist/assist/artifacts/static/marked.umd.js` | [marked](https://marked.js.org/) | 18.1.0 | MIT (with the BSD-3 notice of the original Markdown by John Gruber) | © 2018+ MarkedJS, © 2011-2018 Christopher Jeffrey (`LICENSE.marked`) |
| `apps/brain-android/gradle/wrapper/gradle-wrapper.jar`, `gradlew`, `gradlew.bat` | [Gradle](https://gradle.org/) wrapper | — | Apache-2.0 | © 2015-2021 the original authors |

`brain-assist/assist/artifacts/static/chart.js` is not Chart.js: it is a
minimal SVG renderer written here.

### 1.3 Fonts

| Path | Font | Licence | Notice |
|---|---|---|---|
| `apps/brain-android/core/designsystem/src/main/res/font/geist_*.ttf` | [Geist and Geist Mono](https://github.com/vercel/geist-font) | SIL Open Font License 1.1 | © 2024 The Geist Project Authors; licence shipped in the APK as `assets/licenses/Geist-OFL.txt` |
| `eri-brain-dashboard/fonts/geist-latin-var.woff2`, `geist-mono-latin-var.woff2` | [Geist and Geist Mono](https://github.com/vercel/geist-font), latin subset as served by Google Fonts | SIL Open Font License 1.1 | © 2024 The Geist Project Authors; `eri-brain-dashboard/fonts/OFL-Geist.txt` |
| `eri-brain-dashboard/fonts/material-symbols-rounded.woff2` | [Material Symbols Rounded](https://github.com/google/material-design-icons), subset to the icons in `fonts/material-symbols.txt` | Apache-2.0 | © Google; `eri-brain-dashboard/fonts/LICENSE-MaterialSymbols.txt` |

The OFL allows bundling the fonts with software under any licence; the fonts
themselves stay under the OFL and may not be sold on their own.

### 1.4 Icons, images, sounds, models

- **Icons in the apps**: Material Symbols via
  `androidx.compose.material:material-icons-extended`
  ([Google Material icons](https://github.com/google/material-design-icons),
  Apache-2.0). The dashboard uses the same set as a self-hosted subset of the
  Material Symbols Rounded font (§1.3).
- **App icons, the ERI orb, the dashboard favicons** (`design/icons/`,
  `docs/img/logo-orb-*.svg`, `docs/img/apps/`, `eri-brain-dashboard/icons/`): the
  owner's own artwork, MPL-2.0 like the rest of the repository. The *legacy* v1
  artwork in `design/icons/legacy-v1/source/*.jpg` carries C2PA metadata saying
  it was created with Google generative AI (with a SynthID watermark); it holds
  no personal data and is only used for the notification glyphs.
- **QuERI**, the ERI Code mascot (a 25×25 pixel duck): `apps/eri-cli/core/src/queri-pixels.ts`,
  `eri-brain-dashboard/js/chat/queri.js` and the Android `QueriPixels.kt` (in `:core:chatui`) hold the
  same pixel rows, approved by the owner. The owner's artwork, MPL-2.0 like the rest
  of the repository.
- **The orb element** of the dashboard (`eri-brain-dashboard/js/orb.js`) comes from
  the owner's own design handoff; same holder, same licence.
- **Diagrams** in `docs/img/` are generated here from the `.mmd` sources.
- **Sounds, voices and models: none are in the repository**, nor in its
  history. Earcons are an operator-provided directory (`EARCONS_DIR`), voices
  and models are downloaded at runtime (see §3).

---

## 2. Dependencies

Declared in the repository and installed when the images or APKs are built.
They are not copied into this repository, but they are inside the artefacts
built from it, so their licences apply to those artefacts.

### 2.1 Licences that need a decision before the images are published

These do **not** affect the licence of the source code in this repository
(MPL-2.0 is compatible with GPL-3.0 code: its section 3.3 lets MPL-covered files
be combined into a larger work under GPL-3.0, and no file carries the
"Incompatible With Secondary Licenses" notice). They do affect the **container images** that include
them, which as a whole must then be distributed under the copyleft terms
(source offer included; for AGPL also to users who reach the service over a
network). See
[`docs/legal/licensing-notes.md`](docs/legal/licensing-notes.md).

| Dependency | Licence | Image | Used for | Way out |
|---|---|---|---|---|
| `go.mau.fi/libsignal` (via whatsmeow) | **GPL-3.0** | `wa-bridge` | Signal protocol for WhatsApp | none practical: the `wa-bridge` binary and image are GPL-3.0 as a whole (the Go sources in `wa-bridge/` are the author's, MPL-2.0, and the combined binary is distributed under GPL-3.0). The image carries `org.opencontainers.image.licenses=GPL-3.0-only` (Dockerfile `LABEL`) |
| `iii` engine (formerly copied into the `agentmemory` image) | **Apache-2.0 AND Elastic-2.0** | none (retired 2026-12-01, SPEC §810) | runtime of the retired agentmemory | Decided: agentmemory was a *side dependency* and has been removed from the repository; nothing of it is built or published (history: [`docs/agentmemory.md`](docs/agentmemory.md)) |
| `aiostream` (dependency of `vdirsyncer`) | **GPL-3.0-or-later** | `vdirsyncer` | async streams inside vdirsyncer | like `wa-bridge`: the `vdirsyncer` image is GPL-3.0 as a whole (vdirsyncer itself is BSD-3-Clause, the files in `vdirsyncer/` are the author's, MPL-2.0). The image carries `org.opencontainers.image.licenses=GPL-3.0-only` (Dockerfile `LABEL`) |
| `radicale` | **GPL-3.0-or-later** | none (CI only, `.github/requirements-providers.txt`) | the CardDAV/CalDAV server that `providers.yml` runs ERI's code against (SPEC §784.3) | not distributed and not linked: ERI only talks to it over the network, in a CI job; the `calendar` profile's Radicale image is a separate, already documented service |
| `@anthropic-ai/claude-agent-sdk` (formerly via `@agentmemory/mcp` → `@agentmemory/agentmemory`) | **proprietary** («© Anthropic PBC. All rights reserved», use under Anthropic's legal terms) | none (formerly `code-sandbox`) | was pulled in by agentmemory, never used by ERI | **Decided: removed.** `@agentmemory/mcp` is no longer a dependency of `code-sandbox/tools` (`package.json` and `package-lock.json`), so `npm ci` no longer installs `claude-agent-sdk` 0.3.302 or its per-platform binaries, and the engine config no longer launches the agentmemory MCP. Images built before this change contained it; they must not be made public |

**Resolved (2026-10):** `pymupdf` (AGPL-3.0, PDF text in `eri-brain-ingest` and an
unused requirement of `eri-rag-api`), `ebooklib` (AGPL-3.0, EPUB) and
`extract-msg` (GPL-3.0, Outlook `.msg`) are no longer dependencies. They were
replaced by `eri-brain-ingest/extractors/` on PDFium/pdfminer.six, zipfile +
BeautifulSoup and olefile, measured equal or better on the author's documents:
[`docs/benchmarks/pdf-epub-msg.md`](docs/benchmarks/pdf-epub-msg.md).

**Optional copyleft extras, never in a published image.** `eri-brain-ingest` can be
built with `--build-arg INGEST_EXTRAS="pymupdf extract-msg"` and switched to
them with `PDF_TEXT_ENGINE=pymupdf` / `MSG_ENGINE=extract-msg`. An image built
that way includes **pymupdf (AGPL-3.0)** and/or **extract-msg (GPL-3.0)** and
must be distributed (or, for AGPL, served over a network) under those terms.
The default build and CI never install them.

Other licences of note, acceptable as they are (checked 2026-11-16, re-read for the
MPL-2.0 switch: aggregation or unmodified dynamic use, none is combined
with ERI code in a way that conflicts):

- Programs of base images that are GPL-2.0-only (busybox on Alpine, coreutils
  and bash on Debian) are separate programs in the same image: aggregation.
- `elkjs` (EPL-2.0) inside the Floorplan skill folder of `code-sandbox`: a
  separate tool run by the runner, never linked into ERI code.

- `caldav`, and its dependency `icalendar-searcher`: GPL-3.0-or-later **or**
  Apache-2.0; used under Apache-2.0.
- `recurring-ical-events` and `x-wr-timezone` (pulled in by `caldav`, in
  `eri-brain-api`): LGPL-3.0-or-later; unmodified Python libraries.
- `certifi` (pulled in by `httpx` and `requests` almost everywhere): MPL-2.0,
  unmodified; its source is on PyPI.
- `psycopg`, `psycopg2-binary`: LGPL-3.0 / LGPL with exceptions; used as
  unmodified, dynamically loaded libraries.
- `go.mau.fi/whatsmeow`, `go.mau.fi/util`: MPL-2.0 (file-level copyleft): their
  source files stay available upstream and are used unmodified.
- `av`, `imageio-ffmpeg`, and `ffmpeg`/`libreoffice` installed with `apt`/`apk`
  in some images: the wheels and distribution packages bundle FFmpeg
  (LGPL/GPL builds) and LibreOffice (MPL-2.0); their source is available from
  the distributions they come from.

**Transitive scan (2026-10-22).** Every requirements file was installed in a
clean container and read with `pip-licenses`; `code-sandbox/tools` and
`apps/eri-cli` were installed with `npm ci --omit=dev` and read with
`license-checker`; for `wa-bridge`, `go list -deps` gives the modules that are
actually linked (all in §2.3; the other `go.sum` entries are test and build
tools). 474 Python rows (180 distinct packages), 347 npm packages in
`code-sandbox/tools`, 120 in the `eri` CLI. Everything not named in this
section is permissive (MIT, BSD, ISC, Apache-2.0, PSF, Unlicense, CC0).
`.github/scripts/licence-check.py` checks the *declared* dependencies only;
this scan should be repeated before each release.

### 2.2 Python

| Package | Licence | Package | Licence |
|---|---|---|---|
| `apscheduler` | MIT | `pdfminer.six` (`pdfminer-six`) | MIT |
| `av` | BSD-3-Clause | `pgvector` | MIT |
| `beautifulsoup4` | MIT | `pillow` | MIT-CMU (HPND) |
| `caldav` | GPL-3.0-or-later OR Apache-2.0 | `psycopg` | LGPL-3.0 |
| `compressed-rtf` | MIT | `psycopg2-binary` | LGPL with exceptions |
| `cryptography` | Apache-2.0 OR BSD-3-Clause | `pydantic` | MIT |
| `curl-cffi` | MIT | `pypdf` | BSD-3-Clause |
| `fastapi` | MIT | `pypdfium2` | Apache-2.0 OR BSD-3-Clause (bundles PDFium, see below) |
| `fastmcp` | Apache-2.0 | `pytest` | MIT |
| `graphifyy` | Apache-2.0 | `python-docx` | MIT |
| `httpx` | BSD-3-Clause | `python-multipart` | Apache-2.0 |
| `icalendar` | BSD-2-Clause | `python-pptx` | MIT |
| `imageio-ffmpeg` | BSD-2-Clause (bundles an FFmpeg binary) | `requests` | Apache-2.0 |
| `kuzu` | MIT | `striprtf` | BSD-3-Clause |
| `mem0ai` | Apache-2.0 | `tzdata` | Apache-2.0 |
| `olefile` | BSD-2-Clause | `uvicorn` | BSD-3-Clause |
| `ollama` | MIT | `xlrd` | BSD-3-Clause |
| `openai` | Apache-2.0 | `yt-dlp` | Unlicense |
| `openpyxl` | MIT | `playwright` | Apache-2.0 |
| `pyyaml` | MIT | | |
| `pytest-xdist` | MIT | `execnet` (its dependency) | MIT |
| `pytest-timeout` | MIT | | |
| `pgserver` (CI only, `tests-realdb/`, never in an image) | Apache-2.0 (bundles PostgreSQL 16.2 and pgvector 0.6.2, both PostgreSQL Licence) | `fasteners`, `platformdirs`, `psutil` (its dependencies) | Apache-2.0, MIT, BSD-3-Clause |
| `numpy` | BSD-3-Clause | `zstandard` | BSD-3-Clause |
| `libzim` (python-libzim, docs-index build job only, not in an image) | GPL-3.0-or-later | `lxml` | BSD-3-Clause |

`httpx[http2]` (brain-assist, SPEC §460: APNs speaks HTTP/2 only) adds `h2`, `hpack` and
`hyperframe` (all MIT, python-hyper), as pure-Python dependencies.

`pgserver` (the `realdb.yml` job, `tests-realdb/requirements.txt`) is an Apache-2.0
wheel (`LICENSE` in its `dist-info`) that ships the PostgreSQL 16.2 server and the
pgvector 0.6.2 extension as prebuilt binaries (both under the PostgreSQL Licence,
permissive) to run the core SQL on a real database. It is a test-only dependency:
not installed in any image, nothing of it is distributed.

`pypdfium2` wheels contain a PDFium binary (BSD-3-Clause / Apache-2.0) built
with its third-party libraries: FreeType (used under the FTL of its FTL/GPL-2.0
dual licence), libjpeg-turbo, libpng, OpenJPEG, LittleCMS, zlib, ICU, abseil,
AGG 2.3 and others, all permissive. Their licence texts ship inside the wheel
(`pypdfium2-*.dist-info/licenses/`), so they are in the `eri-brain-ingest` and `brain-assist` images
as installed.

Also installed by Dockerfiles: `vdirsyncer` (BSD-3-Clause), `ruff` (MIT), and
[himalaya](https://github.com/pimalaya/himalaya) (Apache-2.0 / MIT) in
brain-assist.

`playwright` (browser-agent, SPEC §157) downloads, at image build time, the
Chromium headless shell build its version pins (`playwright install
--only-shell chromium`): Chromium is BSD-3-Clause with the notices of its
third-party components in the image (`/ms-playwright/chromium_headless_shell-*/`);
the Playwright driver bundles Node.js (MIT). The Debian libraries Chromium needs
come from the distribution, under their own licences.

### 2.3 Go (`wa-bridge`)

| Module | Licence |
|---|---|
| `go.mau.fi/whatsmeow` | MPL-2.0 |
| `go.mau.fi/libsignal` | **GPL-3.0** (§2.1) |
| `go.mau.fi/util` | MPL-2.0 |
| `github.com/mdp/qrterminal/v3` | MIT |
| `google.golang.org/protobuf` | BSD-3-Clause |
| `modernc.org/sqlite`, `modernc.org/libc`, `modernc.org/mathutil`, `modernc.org/memory` | BSD-3-Clause |
| `filippo.io/edwards25519` | BSD-3-Clause |
| `github.com/beeper/argo-go` | MIT |
| `github.com/coder/websocket` | ISC |
| `github.com/dustin/go-humanize` | MIT |
| `github.com/elliotchance/orderedmap/v3` | MIT |
| `github.com/google/uuid` | BSD-3-Clause |
| `github.com/mattn/go-colorable`, `github.com/mattn/go-isatty` | MIT |
| `github.com/ncruces/go-strftime` | MIT |
| `github.com/petermattis/goid` | Apache-2.0 |
| `github.com/remyoudompheng/bigfft` | BSD-3-Clause |
| `github.com/rs/zerolog` | MIT |
| `github.com/vektah/gqlparser/v2` | MIT |
| `golang.org/x/crypto`, `golang.org/x/exp`, `golang.org/x/net`, `golang.org/x/sync`, `golang.org/x/sys`, `golang.org/x/term`, `golang.org/x/text` | BSD-3-Clause |
| `rsc.io/qr` | BSD-3-Clause |

### 2.3b Rust (`apps/eri-desktop`, Tauri 2 desktop shell)

`cargo metadata --locked` on `Cargo.lock` (505 crates, all platforms), read on
2026-11-16: 0 GPL/AGPL/SSPL/proprietary. Licences found: MIT or Apache-2.0 (the
large majority, often dual), Unicode-3.0 (ICU crates), Zlib, ISC, BSD-3-Clause,
Unlicense, CDLA-Permissive-2.0 (`webpki-roots`), and MPL-2.0 (`cssparser`,
`selectors`, `option-ext`, `dtoa-short`: file-level copyleft, unmodified). One
crate (`r-efi`) lists `LGPL-2.1-or-later` as one option of a triple licence and
is used under MIT/Apache-2.0. Tauri itself is MIT OR Apache-2.0.

### 2.3c Rust (`rust/` workspace: services and shared crates)

Direct dependencies of the workspace (`rust/Cargo.toml`, versions pinned exactly,
`Cargo.lock` committed). Every crate in the lock, transitive ones included, is
checked on each pull request by `cargo deny check licenses bans sources`
(`rust/deny.toml`): only MIT, MIT-0, Apache-2.0 (also WITH LLVM-exception),
BSD-2/3-Clause, ISC, Zlib, Unicode-3.0, MPL-2.0 and CDLA-Permissive-2.0 pass;
GPL/AGPL and unknown licences fail. Crates come from crates.io only.

| Crate | Licence | Used by |
|---|---|---|
| `tracing` (with `tracing-core`, `pin-project-lite`) | MIT (`pin-project-lite`: Apache-2.0 OR MIT) | `eri-obs`: the log facade; the JSON subscriber is ours |
| `tokio` (with `mio`, `socket2`, `bytes`, `libc`, `errno`, `signal-hook-registry`; build time: `tokio-macros`, `syn`, `quote`, `proc-macro2`, `unicode-ident`) | MIT (`socket2`, `libc`, `errno`, `signal-hook-registry`, `syn`, `quote`, `proc-macro2`: MIT OR Apache-2.0; `unicode-ident`: (MIT OR Apache-2.0) AND Unicode-3.0) | `eri-docker-proxy`: the async runtime (one thread), unix and TCP sockets, timers, signals |
| `rusqlite` (with `libsqlite3-sys`, bundled SQLite; build time: `cc`, `pkg-config`, `vcpkg`) | MIT (SQLite itself: public domain) | `eri-files-core`: the index of ERI Files, a private SQLite file; `eri-sync-fs`: the sync client's own state database |
| `rustls` (with `rustls-webpki`, `rustls-pki-types`, `ring`, `untrusted`, `subtle`, `zeroize`; the `ring` provider) | Apache-2.0 OR ISC OR MIT (rustls); ISC (rustls-webpki, untrusted); Apache-2.0 AND ISC (ring) | `eri-sync-fs`: TLS of the sync client (`https://`), no system OpenSSL; `eri-files-sync` tests: the TLS front of the tests |
| `webpki-roots` | CDLA-Permissive-2.0 | `eri-sync-fs`: the Mozilla root certificates (data) the sync client trusts for `https://` |
| `jni` 0.21.1 (with `jni-sys`, `cesu8`, `combine`, `thiserror`) | MIT OR Apache-2.0 | `eri-sync-ffi` (feature `jni`): the JNI entry points of the sync library that ERI Archive loads on Android |
| `rcgen` (with `pem`, `yasna`, `x509-parser` and their dependencies; dev only) | MIT OR Apache-2.0 | `eri-files-sync` tests: a throwaway certificate for the TLS test front; never in a built binary |
| `blake3` (with `arrayref`, `arrayvec`, `cfg-if`, `constant_time_eq`, `cpufeatures`) | CC0-1.0 OR Apache-2.0 OR Apache-2.0 WITH LLVM-exception | `eri-files-core`: content hash of every file; `eri-sync-core`, `eri-sync-fs`: the same hash on the client |
| `chrono` (with `iana-time-zone`, `num-traits`) | MIT OR Apache-2.0 | `eri-mail-send`: time stamps and send-later arithmetic |
| `chrono-tz` (with `phf`, `phf_shared`, `siphasher`) | MIT OR Apache-2.0 | `eri-mail-send`: the IANA zone rules (DST-correct send later) |
| `rustls` (with `ring`, `rustls-webpki`, `rustls-pki-types`, `untrusted`) | Apache-2.0 OR ISC OR MIT (`ring`: Apache-2.0 AND ISC; `rustls-webpki`: ISC) | `eri-mail-send`: TLS for SMTP submission (STARTTLS and implicit TLS) |
| `tokio-rustls` | MIT OR Apache-2.0 | `eri-mail-send`: the async TLS stream around the SMTP connection |
| `webpki-roots` | CDLA-Permissive-2.0 | `eri-mail-send`: the web PKI trust anchors for SMTP over TLS |
| `rcgen` (with `x509-parser`, `yasna`, `pem`; TEST ONLY) | MIT OR Apache-2.0 | `eri-mail-send` tests: a private CA and a server certificate for the TLS cases |
| `hkdf` (with `hmac`) | MIT OR Apache-2.0 | `eri-mail-core`: the store key wrap; `eri-mail-send`: subkeys for sealing, opaque references and Message-IDs |
| `base64` | MIT OR Apache-2.0 | `eri-mail-core`: row and key encoding; `eri-mail-send`: message bodies, attachments, SMTP AUTH |
| `unicode-normalization` (with `tinyvec`) | (MIT OR Apache-2.0) AND Unicode-3.0 | `eri-files-core`: the NFC form of names for the folder uniqueness key; `eri-sync-core`: the same key on the client (a test keeps the two equal) |
| `percent-encoding` | MIT OR Apache-2.0 | `eri-files-core`: decoding of hrefs and the compat href encoding; `eri-sync-fs`: encoding of query values |
| `rustix` (with `linux-raw-sys`, `bitflags`) | Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT | `eri-files-core`: safe `FICLONE`, `renameat2(NOREPLACE)`, `statvfs` (the workspace forbids `unsafe`) |
| `uuid` (UUIDv7) | MIT OR Apache-2.0 | `eri-files-core`: the stable public id of every item; `eri-sync-fs`: operation ids (UUIDv7) |
| `serde_json` (with `serde`, `serde_core`, `itoa`, `memchr`, `zmij`) | MIT OR Apache-2.0 | `eri-files-core`, `eri-files-server`: JSON of the API and of the pipeline; `eri-sync-fs`: JSON of the API and of the client database |
| `serde` (with `derive`: `serde_derive`, `syn`, `quote`, `proc-macro2`, `unicode-ident`) | MIT OR Apache-2.0 | `eri-sync-core`, `eri-sync-fs`: the client state types (a build-time derive, nothing at run time beyond the traits) |
| `axum` (with `matchit`, `http`, `http-body`, `hyper`, `tower`, `serde_urlencoded`) | MIT (the others: MIT or Apache-2.0) | `eri-files-server`: HTTP server and router |
| `bytes`, `futures-util` | MIT; MIT OR Apache-2.0 | `eri-files-server`: bodies and streams |
| `hyper-util` (with `hyper`) | MIT | `eri-share`: the public gateway's own accept loop (header and write timeouts) |
| `sha2` (with `digest`, `crypto-common`, `block-buffer`) | MIT OR Apache-2.0 | `eri-files-server`: SHA-256 of a Second Brain token before it is sent for verification |
| `rayon` (with `rayon-core`, `crossbeam-deque`, `crossbeam-epoch`, `crossbeam-utils`, `either`) | MIT OR Apache-2.0 | `eri-finance-engine`: the Monte Carlo runs its paths on a thread pool (a default-on feature; without it there is no thread dependency); `eri-finance-engine-server`: sizes the pool |
| `proptest` (with `rand`, `bit-set`, `regex-syntax`, ...; dev only) | MIT OR Apache-2.0 | property tests of names, hrefs and rules (not in the binary) |
| `criterion` (with `criterion-plot`, `ciborium`, `clap`, `itertools`, `oorandom`, `walkdir`, `cast`, `anes`, `tinytemplate` and their trees; default features off) | Apache-2.0 OR MIT | benchmarks of `eri-finance-engine` (dev only: not in the library, not in the binary) |
| `dav-server` 0.12.1, **vendored with 3 patches** in `third-party/dav-server/` (`LICENSE`, `NOTICE`, `PATCHES.md`) | Apache-2.0 (compatible with MPL-2.0; the file headers and the notice stay as upstream) | `eri-files-server`: the WebDAV protocol engine of the bridge |
| `xmltree` 0.12.0 (with `xml-rs`) | MIT | `eri-files-server`: namespace-aware parsing of the WebDAV PROPFIND bodies (F1b; also a dependency of the vendored `dav-server`) |
| `zip` 9.10.0 (`deflate-flate2` only; with `typed-path`, `zeroize`, `crc32fast`, `flate2`) | MIT | `eri-files-server`: reads Office documents (docx, xlsx, pptx, odt, ods, odp) for the read-only viewer, behind our own zip-bomb limits (F2b); `eri-share`: writes the streamed, uncompressed ("stored") ZIP of a public link, never reads one |
| `quick-xml` 0.42.0 | MIT | `eri-files-server`: streaming XML reader of the Office viewer: no DTD, no custom entities, event and size budgets (F2b) |
| `image` features `gif`, `tiff`, `bmp` (with `gif`, `tiff`, `weezl`, `fax`, `half`, `color_quant`) | MIT OR Apache-2.0 (`weezl`, `half`: MIT OR Apache-2.0; `fax`: MIT) | `eri-files-server`: thumbnails of GIF (first frame), TIFF (first page) and BMP, pure Rust (F2b) |
| `argon2` 0.6.0 (`alloc`, `password-hash`; with `password-hash`, `phc`, `base64ct`, `blake2`) | MIT OR Apache-2.0 (`base64ct`: Apache-2.0 OR MIT) | `eri-share-core`: argon2id (19 MiB, 2 passes, 1 lane) hash and check of the password of every public link; pure Rust, salts come from the operating system |
| `chrono` 0.4.46 (`std` only: no `clock`, nothing reads the system clock or zone) | MIT OR Apache-2.0 | `eri-pim-core`: the instants behind the calendar indexes (start, end, last occurrence) |
| `chrono-tz` 0.10.4 (`std`; with `phf`, `phf_shared`, `siphasher`) | MIT OR Apache-2.0 | `eri-pim-core`: IANA zone rules to turn a `TZID` wall time into an instant (DST gaps and overlaps handled) |
| `rrule` 0.14.0 (default features off; with `log`, `thiserror`, `regex`) | MIT OR Apache-2.0 | `eri-pim-core`: expansion of `RRULE` / `RDATE` / `EXDATE` for the calendar (wall-time recurrence across DST, leap days, counts); see docs/dev/eri-pim.md, "Recurrence" for what was and was not compared |
| Unicode CLDR `windowsZones.xml` (data, territory 001 mapping; commit c4bb2c199c5385088f52011c4d4c813f2c36db1e) | Unicode-3.0 | `eri-pim-core` (`winzones.rs`): the Windows to IANA time-zone names that Outlook and Exchange write in `TZID` |
| `flate2` 1.1.11 (default pure-Rust backend) | MIT OR Apache-2.0 | `eri-pim-core`: the deflate backend of the plain-file export zip (`zip` does not choose one by itself) |
| `indexmap` 2.15.0 (`std`, `serde`; with `hashbrown`, `equivalent`) | MIT OR Apache-2.0 | `eri-authz`: scope tables that keep the order of declaration (D1) |
| `subtle` 2.6.1 (`std`) | BSD-3-Clause | `eri-authz`: constant-time comparison of tokens (D1) |
| `ed25519-compact` 2.1.1 (`std`; no dependencies) | MIT | `eri-files-server`: offline Ed25519 verification of the short-lived ERI Files session token (see docs/dev/eri-files-identity-and-invites.md) |
| `tokio-postgres` 0.7.19 (with `postgres-protocol`, `postgres-types`, `fallible-iterator`) | MIT OR Apache-2.0 | `eri-pg`: the Postgres client of the authz store (D1) |
| `deadpool-postgres` 0.15.0 (with `deadpool`, `deadpool-runtime`) | MIT OR Apache-2.0 | `eri-pg`: the connection pool of the authz store (D1) |
| `aes-gcm` 0.10.3 (`aes`, `alloc`; with `aes`, `aead`, `cipher`, `ctr`, `ghash`, `polyval`, `universal-hash`, `inout`, `opaque-debug`) | Apache-2.0 OR MIT | `eri-mail-core`: AES-256-GCM seal of the rows of the per-mailbox store |
| `hkdf` 0.12.4 | MIT OR Apache-2.0 | `eri-mail-core`: the wrap key and the per-purpose subkeys of the mail store |
| `hmac` 0.12.1 | MIT OR Apache-2.0 | `eri-mail-core`: keyed hashes of senders, subjects and directory names of the mail store |
| `toml` 1.2.3 (`std`, `serde`, `parse`; with `toml_parser`, `toml_datetime`, `serde_spanned`, `winnow`, `serde_core`) | MIT OR Apache-2.0 | `eri-search`: the configuration file |
| `http-body-util` 0.1.5 | MIT | `eri-search`: reads the answer body of a provider with a size cap (the outgoing client is hyper's connection API over tokio-rustls) |

### 2.4 Android (the four APKs)

All Apache-2.0 unless noted.

| Library | Licence |
|---|---|
| AndroidX: `androidx.core:core-ktx`, `androidx.activity:activity-compose`, `androidx.lifecycle:lifecycle-runtime-compose`, `androidx.lifecycle:lifecycle-viewmodel`, `androidx.lifecycle:lifecycle-viewmodel-compose`, `androidx.lifecycle:lifecycle-service`, `androidx.work:work-runtime-ktx`, `androidx.glance:glance-appwidget`, `androidx.glance:glance-material3`, `androidx.browser:browser`, `androidx.car.app:app`, `androidx.car.app:app-projected`, `androidx.camera:camera-camera2`, `androidx.camera:camera-lifecycle`, `androidx.camera:camera-view`, `androidx.biometric:biometric` (ERI Finance, Android: the app lock's BiometricPrompt, with the device credential as the fallback), `androidx.sqlite:sqlite-framework` (iOS only: the SQLite driver of `:core:store`, which uses the system SQLite; nothing is added to the Android apps) | Apache-2.0 |
| Jetpack Compose / Compose Multiplatform (JetBrains, Apache-2.0): `org.jetbrains.compose.material:material-icons-extended`, `org.jetbrains.compose.components:components-resources`, `androidx.compose:compose-bom`, `androidx.compose.ui:ui`, `androidx.compose.ui:ui-graphics`, `androidx.compose.ui:ui-tooling`, `androidx.compose.ui:ui-tooling-preview`, `androidx.compose.foundation:foundation`, `androidx.compose.material3:material3`, `androidx.compose.material:material-icons-extended` | Apache-2.0 |
| ERI Files for the Mac (`apps/eri-desktop-files`, a Mac-only Gradle build): Compose Multiplatform for Desktop (`org.jetbrains.compose.desktop:desktop-jvm-*`, Skiko `org.jetbrains.skiko:*`, `org.jetbrains.compose.ui:ui-test*`), `org.jetbrains.kotlinx:kotlinx-coroutines-swing`, `androidx.sqlite:sqlite-bundled` (the SQLite driver of the offline cache; SQLite itself is public domain) | Apache-2.0 |
| Kotlin: `org.jetbrains.kotlinx:kotlinx-coroutines-*`, `org.jetbrains.kotlinx:kotlinx-serialization-json`, Kotlin standard library | Apache-2.0 |
| Robolectric: `org.robolectric:robolectric` (JVM tests: `:core:store`, and the Android reference screenshots of the four apps; not in any APK) | MIT |
| Roborazzi: `io.github.takahirom.roborazzi:roborazzi`, `io.github.takahirom.roborazzi:roborazzi-compose` and `androidx.compose.ui:ui-test-junit4` (the Android reference screenshot tests only, not in any APK) | Apache-2.0 |
| Ktor: `io.ktor:ktor-client-core`, `io.ktor:ktor-client-okhttp`, `io.ktor:ktor-client-darwin` (iOS), `io.ktor:ktor-client-content-negotiation`, `io.ktor:ktor-client-websockets`, `io.ktor:ktor-serialization-kotlinx-json`, `io.ktor:ktor-client-mock` (tests) — with OkHttp/Okio | Apache-2.0 |
| `com.google.guava:guava` | Apache-2.0 |
| `org.apache.commons:commons-compress` | Apache-2.0 (has a NOTICE, see [NOTICE](NOTICE)) |
| `org.unifiedpush.android:connector` ([UnifiedPush](https://unifiedpush.org/)) | Apache-2.0 |
| `com.journeyapps:zxing-android-embedded` (with ZXing core) | Apache-2.0 |
| `org.osmdroid:osmdroid-android` | Apache-2.0 |
| `org.opencv:opencv` 5.0.0.1 (OpenCV for Android; the document scanner of ERI Files, `:core:scanengine`; only the `arm64-v8a` library reaches the ERI Files APK) | Apache-2.0 |
| `dev.rikka.shizuku:api`, `dev.rikka.shizuku:provider` ([Shizuku-API](https://github.com/RikkaApps/Shizuku-API), ERI Phone's experimental call recording) | Apache-2.0 |
| `com.google.ai.edge.litertlm:litertlm-android` ([LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM)) | Apache-2.0 |
| `com.github.gkonovalov.android-vad:silero` ([android-vad](https://github.com/gkonovalov/android-vad)), with ONNX Runtime | MIT |
| sherpa-onnx AAR, downloaded and checksum-verified at build time ([k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)), with ONNX Runtime statically linked | Apache-2.0 (sherpa-onnx), MIT (ONNX Runtime) |

The APKs exclude the `META-INF/AL2.0` and `META-INF/LGPL2.1` licence files of
kotlinx-coroutines from packaging, and have no "open-source licences" screen
yet: see *Follow-ups* in the PR that introduced this file.

### 2.5 npm packages installed in images and by the `eri` CLI

`apps/eri-cli/` also builds with `typescript` (Apache-2.0) and `@types/node` (MIT):
build tools only, not shipped.

| Package | Image | Licence |
|---|---|---|
| `@colbymchenry/codegraph` ([CodeGraph](https://github.com/colbymchenry/codegraph), Colby McHenry) | `codegraph` | MIT |
| `@earendil-works/pi-coding-agent` ([Pi](https://github.com/earendil-works/pi), © 2025 Mario Zechner; © 2026 Earendil Inc.) | `code-sandbox`; the `eri` CLI (`apps/eri-cli/cli`, npm `@enricof64/eri`), which runs Pi's `main()` with the ERI layer, unmodified, as a dependency (SPEC §481). The CLI credits it in `eri --version`, `eri about` and `eri about --license`, and ships its licence text in the package (`third-party/pi-LICENSE`: the upstream MIT text with both copyright lines, the earlier holder first) | MIT |
| `@earendil-works/pi-tui` ([Pi](https://github.com/earendil-works/pi)), Pi's terminal UI | the `eri` CLI and the shared `eri-pi` layer (header rendering) | MIT |
| `@fission-ai/openspec` ([OpenSpec](https://github.com/Fission-AI/OpenSpec)) | `code-sandbox` | MIT |
| `@upstash/context7-mcp` ([Context7](https://github.com/upstash/context7), Upstash) | `code-sandbox` (MCP server, pinned) | MIT |
| [Floorplan](https://github.com/haydenschmitty/floorplan) 0.6.3 (commit `70be3f4`, © 2026 Hayden Smith), the skill folder only, fetched at build and checked against its `CHECKSUMS.txt` (not vendored in this repository) | `code-sandbox` (`/opt/eri/maps/floorplan`, run by the runner's code maps jobs, SPEC §181) | MIT (its `LICENSE` is copied next to it). It bundles [elkjs](https://github.com/kieler/elkjs) (EPL-2.0, `assets/vendor/elkjs-LICENSE.md`) and the Inter and JetBrains Mono fonts (OFL-1.1, `assets/vendor/fonts/*-LICENSE.txt`), which it inlines into every map it builds; the maps stay on the server |
| [Archify](https://github.com/tt-a1i/archify) 3.2.0 (commit `208acba`, © 2026 tt-a1i, © 2025 Cocoon AI), the skill folder only, fetched at build and checked against a pinned SHA-256 of the folder (not vendored in this repository) | `code-sandbox` (`/opt/eri/maps/archify`, run by the runner's diagram jobs on demand, SPEC §181.17) | MIT at this commit (its `LICENSE` is inside the folder; later commits of the project are Apache-2.0, keeping the earlier MIT grants). It inlines the JetBrains Mono font (OFL-1.1, `assets/JetBrainsMono-OFL.txt`) into every diagram and carries brand-mark vector data from Simple Icons (CC0-1.0 collection, per-mark terms in its `THIRD_PARTY_NOTICES.md`); the diagrams stay on the server |

### 2.6 Base images

`python:3.14-slim`, `python:3.14-alpine`, `node:20/22`, `golang:1.27-alpine`
(build stage only), `rust:1.100.0-alpine` (build stage only; the Rust images are
`scratch` with one static binary), `nginx:alpine`, `alpine:3.24`, `docker:27-cli` (the `docker`
client binary), `iiidev/iii:0.22.1` (see §2.1). Each image carries the licences
of its distribution packages under `/usr/share/doc` or equivalent.

The `eri-core` image (`eri-core/Dockerfile`, SPEC §950.11) is a `python:3.14-slim` (Debian) image with `nginx` and `gettext-base`
(`envsubst`, used as a stand-alone program) installed from the distribution, plus the **unmodified `oauth2-proxy` v7.15.5 binary**
(Go, MIT, © the oauth2-proxy authors) copied from the pinned upstream image for the opt-in `auth` role; the licences of what is
installed are in `/usr/share/doc`, and the binary's own notices are in the upstream image it is copied from.

---

## 3. Runs alongside, not included

ERI talks to these, and `docker-compose.yml` or the docs may reference
them, but they are **not** in this repository and **not** in its images. Their
licences bind whoever deploys them; read them before you do.

> **Warning — non-commercial licences.** Two optional pieces are *not* open
> source: **noop_sync** and **NOOP** are under the PolyForm Noncommercial
> License 1.0.0, and **Coqui XTTS** models under the Coqui Public Model Licence
> (non-commercial). Use them only for personal, non-commercial purposes, or
> leave them out: ERI works without them.

| Component | How it is used | Licence |
|---|---|---|
| [noop_sync](https://github.com/bhelm/noop_sync) (NoopApp) | Built by `noop-bridge/compose.example.yml` from upstream at a pinned commit; never copied here | **PolyForm Noncommercial 1.0.0** |
| [NOOP](https://github.com/ryanbr/noop) (Android app) | Pushes WHOOP data to noop_sync | **PolyForm Noncommercial 1.0.0** |
| Coqui XTTS (if you point the voice at it) | Optional TTS backend | **CPML** (non-commercial) for the models; MPL-2.0 for the code |
| [Pocket TTS](https://github.com/kyutai-labs/pocket-tts) (Kyutai) | Optional TTS backend (a common default) | MIT (code); check the model card for the weights and voices you use |
| [llama-swap](https://github.com/mostlygeek/llama-swap) and [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`), in the pinned image `ghcr.io/mostlygeek/llama-swap` | The optional `models` compose profile (`docker-compose.models.yml`): serves chat and embeddings from your own machine. Pulled from upstream at `up`, never rebuilt or redistributed here; off by default | MIT / MIT |
| [speaches](https://github.com/speaches-ai/speaches) with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | The optional `voice` compose profile: speech-to-text only | MIT / MIT (the `Systran/faster-whisper-*` weights: MIT) |
| Kokoro-82M, Whisper, Parakeet | STT/TTS endpoints in the evaluation scripts | Apache-2.0 / MIT / CC-BY-4.0 |
| [agentmemory](https://github.com/rohitg00/agentmemory) with the [iii](https://github.com/iii-hq/iii) engine | **Retired 2026-12-01 (SPEC §810)**: it was the agent memory of coding agents, behind `agentmemory-gateway`; coding sessions are now captured natively and nothing of it is built or shipped. History: [`docs/agentmemory.md`](docs/agentmemory.md) | Apache-2.0 (agentmemory); iii is Apache-2.0 AND **Elastic-2.0** (no offering it as a managed service) |
| [Crawl4AI](https://github.com/unclecode/crawl4ai) (`crawl4ai_url`, SPEC §929) | Optional second page reader of brain-assist, a service **you** run yourself; ERI only calls its HTTP API (`/md`). Not in this repository, not in any image, not linked, no code or text copied | Apache-2.0 **with an attribution clause** (upstream asks that products built on it show a "Powered by Crawl4AI" badge or a text credit). That clause applies to whoever redistributes or builds on Crawl4AI; ERI only talks to it over the network and ships none of it. It is credited here for the same reason |
| [Firecrawl](https://github.com/mendableai/firecrawl) (`firecrawl_url`) | Optional page reader and search fallback of brain-assist for deliberate multi-source research, a service **you** run yourself; ERI only calls its HTTP API. Not in this repository, not in any image, not linked, no code copied | **AGPL-3.0**. Running it unmodified for yourself puts no obligation on ERI's code, which stays a separate program reached over the network. Anyone who modifies Firecrawl and offers it to others owes those users its source (AGPL section 13); that is the deployer's duty, not ERI's |
| [ClamAV](https://www.clamav.net) (`clamav/clamav`, pinned by digest) | The optional `attachments` compose profile: antivirus daemon (`clamd`) and signature updater (`freshclam`) for inbound e-mail attachments, run as separate containers talking over a socket; pulled from upstream at `up`, never modified, rebuilt or redistributed here. The signatures are downloaded at runtime from the ClamAV mirrors | GPL-2.0-only (separate process, no linking: no effect on ERI's licence) |
| [LiveKit server](https://github.com/livekit/livekit) (`livekit/livekit-server`, pinned by tag and digest) | The optional `video` compose profile (`docker-compose.video.yml`): the media server of the video-call links; run as is, none of its code is copied here | Apache-2.0 | © LiveKit, Inc. |
| [Alpha Vantage](https://www.alphavantage.co), [MarketData.app](https://www.marketdata.app), [Metal Price API](https://metalpriceapi.com), [US Treasury interest-rate data](https://home.treasury.gov), Boerse Frankfurt | Optional market-data providers of the Finance agent (`market/providers/`), called over HTTPS with the person's **own** key (host file), only when switched on; nothing is bundled or redistributed | Their own terms of service (free plans are often non-commercial or need attribution): check them before a public installation |
| `pgvector/pgvector:pg16` | Database | PostgreSQL Licence |
| `quay.io/oauth2-proxy/oauth2-proxy` | Authentication proxy: the `brain-auth` container (the same pinned binary is also copied, unmodified, into the `eri-core` image for its opt-in `auth` role, §2.6) | MIT |
| `michaelf34/infinity` | Reranker server | MIT; the model it serves has its own licence |
| Open Wearables, Mealie, Vikunja, Nextcloud, Paperless-ngx, Immich, Dawarich, Monica, SiYuan, AFFiNE, Linkding, Miniflux, Karakeep, Wealthfolio, Home Assistant, Jellyfin & the media stack, Pocket ID, Hermes Agent, Open WebUI, llama.cpp/LiteLLM | Services ERI connects to with your credentials | Their own licences (several are AGPL or carry branding clauses; running them unmodified is unaffected) |

### Models and data downloaded at runtime

- **On the phone**: Gemma 4 E2B/E4B in LiteRT-LM format from Hugging Face
  (Gemma 4 is published under Apache-2.0: the page the app links,
  ai.google.dev/gemma/docs/gemma_4_license, served the Apache-2.0 text on
  2026-11-16; the Gemma Terms of Use cover older Gemma models; re-check the
  model card of the exact file before each release; the
  app asks the user to accept them before downloading); voice packs from the
  sherpa-onnx releases, each with its licence recorded in
  `VoicePacks.kt` (Parakeet TDT 0.6B v3: CC-BY-4.0, NVIDIA; Piper voices: MIT
  code, voice data under the licence stated per voice).
- **Bundled-model weights** (`models/catalog.json`, `models-init`): downloaded on first
  start from the official Hugging Face repositories into a Docker volume, hash-checked,
  never part of an image or of this repository: `BAAI/bge-m3` as the GGUF build
  `ggml-org/bge-m3-Q8_0-GGUF` (MIT) and the Qwen3.5 / Qwen3.6 / Qwen3.8 GGUF quantisations from `ggml-org` and `unsloth` (Apache-2.0, each repository tags it and names the official `Qwen/` base model).
  A catalog entry under any other licence needs the user's explicit acceptance
  (`licence_accept`, `--accept-licence`).
- **Search models** (served by your own endpoint, never bundled): the
  suggested embedding model `bge-m3` (BAAI, MIT) and the reranker default
  `BAAI/bge-reranker-v2-m3` (Apache-2.0), downloaded by the `rerank` profile.
- **Voice activity**: the Silero VAD model inside the `android-vad` library
  (MIT).
- **Maps and places**: map tiles, Overpass, Nominatim, Photon and OSRM serve
  [OpenStreetMap](https://www.openstreetmap.org/copyright) data, © OpenStreetMap
  contributors, under the ODbL. The Android map shows the attribution; the
  dashboard takes it from `MAP_TILE_ATTRIBUTION`, which must be set when a tile
  server is configured. Public instances have usage policies (one request per
  second, a real User-Agent): `brain-assist/assist/osm.py` follows them.
- **Offline docs index** (`docs-index/`, SPEC 781; the corpora are downloaded by the owner, never bundled
  and never part of a release or of this repository): Stack Overflow and Stack Exchange posts (CC BY-SA 4.0
  from 2018-05-02, CC BY-SA 3.0 before; attribution and `copy: no` for 3.0 posts are enforced by the tools),
  DevDocs books (each keeps its upstream licence; unknown = `copy: no`), MDN Web Docs (text CC BY-SA 2.5,
  code samples CC0), mankier man pages (per page), Python PEPs (public domain / CC0), tldr-pages (CC BY 4.0),
  and the documentation of Kotlin, Kotlin Multiplatform, Compose Multiplatform, Ktor, kotlinx.coroutines,
  Gradle, llama.cpp (Apache-2.0 / MIT), Tauri (MIT) and Swift (Apache-2.0), read from the official repositories.
  The ZIM archives come from [Kiwix](https://www.kiwix.org/) (GPL-3.0 tools; content under the licences above).
- **Weather**: [Open-Meteo](https://open-meteo.com/) (CC-BY-4.0 data).
- **ERI Chef and ERI Health knowledge**: every source, its licence and how it
  is used are listed in [`integrations/mealie/server/docs/SOURCES.md`](integrations/mealie/server/docs/SOURCES.md)
  and [`integrations/open-wearables/server/docs/SOURCES.md`](integrations/open-wearables/server/docs/SOURCES.md) (USDA,
  MedlinePlus and openFDA public domain; Open Food Facts ODbL with
  attribution; Wikipedia/Wikibooks CC BY-SA 4.0 with per-page attribution;
  NHS OGL v3.0; FlavorGraph Apache-2.0). Non-reusable sources are linked,
  never copied.
