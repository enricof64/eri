## 781. Offline docs search for the local coding model (2026-11-30, branch `docs/docs-search-offline`)

Design and plan only, no code. Goal: raise the quality of the LOCAL model (Qwen 3.8, later 4) in ERI Code and QuERI
coding sessions by giving it a technical knowledge base that is purely local, always available and never goes to
the internet: how an API is used, how to debug an error, how a tool works. Disk is not the constraint (a 264 GB set of
Kiwix archives is already on the server); the multiplier is SEARCH: finding the one good answer among 30 M pages and
handing the model a few short excerpts it can use inside a small context.

Non-goals, on purpose: no web crawling at runtime (the tool never opens a socket to the internet); no fine-tuning of
the model on this corpus; no download of anything large in this section (it lists URLs, sizes, licences and commands);
no LLM is started to write it (index build and the evaluation are later phases, §781.9); no change to ERI Chat's
personal-data rules (`cerca_wiki` stays as it is for encyclopedic questions, §781.5).

### 781.1 What exists today (verified in the repo and on the server, 2026-11-30)

Kiwix: container `kiwix` (`ghcr.io/kiwix/kiwix-serve`, port 8180 on the host, `mem_limit: 2g`, ZIMs read from
the ZIM folder (on a data disk, not the FUSE share) read-only, project `offlineknowledge`). 33 ZIM files, 264 GB. Programming
related: `stackoverflow.com` 107 GB (30.6 M catalog entries, `_ftindex:yes`), `unix`, `serverfault`, `askubuntu`,
`superuser`, `security`, `android` Stack Exchange, `archlinux`, and 12 DevDocs books (bash, docker, git, javascript,
kotlin, kubernetes, nginx, postgresql, python, react, typescript; ZIM tag says `_ftindex:no` but a full-text query on
`devdocs_en_python` returned results, so the books ARE searchable, probably by title+body of small pages).

Two independent copies of the same client code talk to it (same catalog parser, family mapping, HTML to text):

| Caller | File | What it does |
|---|---|---|
| eri-coding MCP tools `search_offline_docs` / `read_offline_doc` | `eri-coding-mcp/server.py:798-820` (registered only if `KIWIX_URL`, `:26`), client `eri-coding-mcp/kiwix.py` | Used by ERI Code (full-access sessions, MCP over the egress proxy) and by any MCP client |
| ERI Code sandbox tools `docs_search` / `docs_read` | Pi tools `eri-pi/core/src/runner/gate.ts:271-278`, allowed in `eri-pi/core/src/policy.ts:160`, `code-runner/code_runner/engine.py:43`, `modes.py:243`; bridge ops `code-runner/code_runner/graph.py:45-46,129-145,255-264` | Read-only bridge to the same MCP tools; answers "offline docs are not enabled" if the MCP has no `KIWIX_URL` |
| ERI Chat tools `cerca_wiki` / `leggi_wiki` | `brain-assist/assist/tools/kiwix.py:273,382,436-481` (copy of the client), general tools in `agents/service.py:101-110`, space allowlist `spaces.py:68` | Encyclopedia + technical docs; names and params in Italian (`fonte`, `limite`, `percorso`) |
| QuERI (CLI) | none of its own | Reaches docs only through the eri-coding MCP when the server is reachable. No offline mode, nothing on the laptop |

`KIWIX_URL: http://kiwix:8080` is set for `eri-coding-mcp` and `brain-assist` in the `second_brain` compose
(`docker-compose.yml:288` and `:867` of the server project).

How the local model sees it today: one search tool and one read tool. Description (gate.ts:272): "Search the local
OFFLINE programming docs (Stack Overflow, ... DevDocs for Python, JS/TS, React, Kotlin, ...). Use it BEFORE guessing
about API usage, error messages, Linux/server commands and config files". Parameters `query`, `source?`, `limit`.

Limits found by reading the code and by calling the live server:
1. **Ranking is Xapian keyword ranking only** (kiwix-serve `/search?pattern=...&format=xml`). No embeddings, no
   rerank, no "good answers only". `eri-coding-mcp/kiwix.py:273` sends `pattern`, `pageLength`, `books.name`.
   A live query "kotlin coroutine cancel" on Stack Overflow returns 3,000 hits ordered by Xapian, not by quality.
2. The snippet is Kiwix's 250-character highlighted description (`kiwix.py:323`, the same in brain-assist `:361`),
   which for Stack Overflow starts with "Asked Sep 08 '21 ... Viewed 4.8k times" boilerplate: a third of the
   snippet is noise and the answer text is not in it.
3. Result count 1-10 (`kiwix.py:243`), default 5; reading a page defaults to **8000 characters, up to 20000**
   (`kiwix.py:346`): 2-5 k tokens per read, a full question page with 7 answers and 17 comments is 71 KB of HTML.
   Too much for a local model that degrades at long context (generation speed collapsed at about 87 k tokens in a past measurement).
4. No per-turn budget; no notion of accepted answer, vote score, tags, date or version.
5. No licence or author in the result, so no way to attribute (§781.7).
6. `source` resolution is substring/prefix matching over book names (`kiwix.py:98-165`); devdocs books are searched
   as a family with no version information in the answer.
7. The catalog (`/catalog/v2/entries?count=-1`) is re-fetched every 10 minutes by each client copy (`kiwix.py:16,44`).
8. Two copies of the client (eri-coding-mcp and brain-assist) already drift (different parameter names, same logic).
9. Not available offline on the laptop: QuERI without the server has no docs at all.

What the live pages carry (checked on one real page, not on the whole corpus): per-post `data-score`, the class
`answered-accepted` on the accepted answer, tag links (`rel="tag"`), dates, and a per-post licence string
(`CC BY-SA 4.0`). That is enough to filter "good answers only" without any external data.

### 781.2 What to add, by value (catalog checked live on library.kiwix.org, 2026-11-30)

Order is by expected gain for a local model that writes Kotlin/Swift/TypeScript/Python/SQL/Docker/Git/Bash and
web/desktop glue. Sizes are the ZIM length from the OPDS catalog. Download via the existing
the existing `get-zim.sh <url>` next to the ZIM folder (resumable; it restarts kiwix after each file, so for a batch
download the files with the same `curl -fL -C - --retry 20 -o <file>.part` and restart kiwix once).

**A. DevDocs, the rest (tiny, highest value per byte, one command).** 83 more books wanted out of the ~220 in the
catalog; all together about **0.45 GB** (the whole DevDocs family is under 1 GB; the big ones are `qt` 50 MB,
`scikit-learn` 58, `matplotlib` 33, `man` 30, `terraform` 32, `ansible` 28, `openjdk` 15, `wordpress` 14). Priority books:
`html css http dom javascript node npm deno bun vite vitest jest playwright eslint tailwindcss nextjs vue svelte astro
react-native electron web-extensions sqlite redis duckdb mariadb fastapi django django-rest-framework flask pytest
pandas numpy requests pydantic-less python-adjacent c cpp gcc cmake gnu-make rust go zig dart openjdk scala lua ruby
php bash zsh fish jq powershell man markdown homebrew terraform opentofu ansible kubectl nix htmx socketio`.
Licence: each DevDocs book keeps the licence of its upstream docs (MDN CC BY-SA 2.5, Python PSF, Go BSD, Rust MIT/Apache,
Kotlin and Docker Apache 2.0, PostgreSQL licence...); DevDocs' own code is MPL-2.0. The ZIM carries a per-book
licence in its metadata; the index stores it per source (§781.4).
```
ZIM_DIR="<zim folder on a data disk>"
for n in html css http dom node npm vite vitest jest playwright eslint tailwindcss rust go c cpp sqlite redis fastapi \
         django flask pytest numpy pandas man openjdk cmake gnu-make terraform; do
  u=$(curl -sL "https://library.kiwix.org/catalog/v2/entries?name=devdocs_en_$n" \
      | grep -o 'href="[^"]*\.zim\.meta4"' | head -1 | sed 's/href="//; s/"$//; s/lb\.download/download/; s/\.meta4$//')
  [ -n "$u" ] && curl -fL -C - --retry 20 -o "$ZIM_DIR/$(basename $u).part" "$u" \
    && mv "$ZIM_DIR/$(basename $u).part" "$ZIM_DIR/$(basename $u)"
done; docker restart kiwix
```

**B. Reference sets with a ZIM (single files).** CC BY-SA unless noted.

| What | Size | Licence | URL |
|---|---|---|---|
| MDN Web Docs (HTML/CSS/JS/Web APIs) | 588 MB | CC BY-SA 2.5 (text), CC0 (code samples) | https://download.kiwix.org/zim/zimit/developer.mozilla.org_en_all_2026-11.zim |
| ManKier (Linux man pages) | 183 MB | per page (GPL/BSD docs, mixed); keep the page's own header | https://download.kiwix.org/zim/zimit/www.mankier.com_en_all_2026-10.zim |
| Python PEPs | 9 MB | public domain / CC0 | https://download.kiwix.org/zim/zimit/peps.python_en_all_2026-11.zim |
| DevHints cheatsheets | 4 MB | MIT | https://download.kiwix.org/zim/zimit/devhints.io_en_all_2026-11.zim |
| PHP manual | 33 MB (2024-08, old) | CC BY 3.0 | https://download.kiwix.org/zim/zimit/php.net_en_all_2024-08.zim — low priority |
| Python docs, full (all versions) | 3.8 GB | PSF | https://download.kiwix.org/zim/zimit/docs.python.org_en_all_2026-11.zim — skip: DevDocs `python` already covers the library reference; take only if the tutorial/howto/FAQ text is missed in §781.9 |

**C. More Stack Exchange for programming** (all CC BY-SA 4.0 for post 2018-05-02 onward, 3.0 before; stock Kiwix ZIMs,
all under `https://download.kiwix.org/zim/stack_exchange/<name>_en_all_2026-10.zim`):

| Site | Size | Why |
|---|---|---|
| `softwareengineering.stackexchange.com` | 480 MB | design, patterns, trade-offs |
| `codereview.stackexchange.com` | 554 MB | review idioms, "what is wrong with this" |
| `dba.stackexchange.com` | 702 MB | SQL, PostgreSQL, SQLite, indexing, migrations |
| `gamedev.stackexchange.com` | 533 MB | only if game/graphics work is real; optional |
| `networkengineering.stackexchange.com` | 130 MB | TLS, DNS, routing for the homelab |
| `reverseengineering.stackexchange.com` | 115 MB | optional |
| `webmasters.stackexchange.com` | 227 MB | HTTP/headers/SEO web glue; optional |
| `vi.stackexchange.com` | 91 MB | only if the owner uses vim |
| `ai.stackexchange.com`, `datascience`, `stats`, `cs` | 105, 273, 1640, 277 MB | optional, not coding-session first |
Total first wave (softwareengineering, codereview, dba, networkengineering) 1.9 GB; with all optionals about 3.9 GB.
Not in the Kiwix catalog (checked): Swift/Android/Kotlin-specific sites (they live inside Stack Overflow by tag),
tldr-pages, RFCs, Gradle/Tauri/Ktor docs: those need a download from the source (D, E).

**D. Small text corpora from the source (not in Kiwix).**

| What | Size | Licence | Download |
|---|---|---|---|
| tldr-pages (about 6 k commands, English) | 21.5 MB zip | CC BY 4.0 | `curl -fL -o tldr.zip https://github.com/tldr-pages/tldr/releases/latest/download/tldr.zip` |
| RFCs, text only (needed for HTTP/TLS/OAuth/DNS questions) | to measure with `--dry-run`, expected a few hundred MB | IETF Trust legal provisions: copy allowed with the notice, code components BSD-3 | `rsync -av --dry-run rsync.rfc-editor.org::rfcs-text-only ./rfc/` then without `--dry-run`. The tarball path `/rfc/tar/RFC-all.tar.gz` returned 404, use rsync |
| Python PEPs | in B | | |

**E. Documentation of "our" tools, from the official repositories** (the tools the model knows least: new APIs, KMP/Compose
specifics). Take `docs/` folders by sparse checkout, not full clones; size is the repo size on GitHub (an upper bound; the
docs folder is a fraction). Licences read from the GitHub API on 2026-11-30 (repo licence; the CONTENT licence of a docs
folder must be read from the repo's README/LICENSE at download time and written in the manifest):

| What | Repo | Repo licence | Repo size | Use |
|---|---|---|---|---|
| Kotlin language and stdlib docs | `JetBrains/kotlin-web-site` (`docs/topics`) | Apache-2.0 | 1.3 GB (docs about 40 MB) | high |
| Kotlin Multiplatform + Compose Multiplatform docs | `JetBrains/kotlin-multiplatform-dev-docs` | Apache-2.0 | 140 MB | **highest**: this is the stack of the Android/iOS/desktop apps |
| Compose Multiplatform changelog/samples | `JetBrains/compose-multiplatform` (`CHANGELOG.md`, `README`s) | Apache-2.0 | 290 MB | high for breaking changes |
| Ktor | `ktorio/ktor-documentation` | Apache-2.0 | 113 MB | high |
| kotlinx.coroutines guide | `Kotlin/kotlinx.coroutines` (`docs/`) | Apache-2.0 | small | high |
| Tauri v2 | `tauri-apps/tauri-docs` (`src/content/docs`) | MIT | 118 MB | high (desktop shell) |
| Gradle user guide | `gradle/gradle` (`platforms/documentation/docs/src/docs/userguide`) | repo Apache-2.0, **the manual is CC BY-NC-SA 4.0** (see 781.15) | 908 MB (sparse: 78 MB) | high, but **not indexed**: non-commercial and share-alike |
| llama.cpp docs + server README | `ggml-org/llama.cpp` (`docs/`, `tools/server/README.md`) | MIT | 523 MB (docs few MB) | medium: ERI runs it |
| The Swift Programming Language + evolution proposals | `swiftlang/swift-book`, `swiftlang/swift-evolution` | Apache-2.0 | 64 + 18 MB | medium (iOS/macOS code) |
| Android developer docs (CC BY 4.0 text, Apache-2.0 samples) | developer.android.com | no source repo; site crawl only | unknown | optional, see decision 3 |
| **SwiftUI / UIKit / AppKit reference** | Apple, inside Xcode | **proprietary, NOT redistributable** | | Index it only ON the Mac that has Xcode, from Xcode's own documentation cache, in a shard that is never synced to the server or to another machine (flag `local_only`) |
Command pattern (example for the highest one):
```
git clone --depth 1 --filter=blob:none --sparse https://github.com/JetBrains/kotlin-multiplatform-dev-docs \
  /mnt/cache/appdata/docs-index/sources/kmp-docs && git -C /mnt/cache/appdata/docs-index/sources/kmp-docs sparse-checkout set topics
```

**F. Code corpora (LAST phase, only if §781.9 shows a gap that docs cannot fill).** The Stack v2 (BigCode) is gated on
Hugging Face and each file keeps its own licence; the permissive-only subset (MIT/BSD/Apache/ISC/CC0, via the dataset's
`license_type`) for the languages we write (Kotlin, Swift, TypeScript, Python, SQL, Shell) is of the order of
hundreds of GB even deduplicated, far too much to index blind. Proposed: do NOT index code corpora in general. If needed, index
only (a) the repositories we already have in the code graph (`eri-coding-mcp` graphify), (b) docs-adjacent examples
(`examples/`, `samples/` of the §781.2.E repos, all Apache/MIT), (c) Rosetta Code (FreeCodeCamp ZIM, 11 MB, GFDL 1.2).
Licence work per file is not something an agent can do reliably: attribution is by file path and SPDX id kept in the
index, and the model may not paste more than a signature or a short idiom.

### 781.3 One tool for everything: `docs_search` and `docs_open`

Two tools, same names and params in ERI Code, QuERI and (optionally) ERI Chat, replacing the two copies of the Kiwix
client. English only (repo rule for tool text).

```
docs_search(query: string<=300, source?: string, lang?: string, kind?: "qa"|"ref"|"guide", limit?: 1-4 (default 3))
docs_open(id: string, part?: string, max_chars?: 500-4000 (default 2000))
```
- `source`: a family (`stackoverflow`, `stackexchange`, `devdocs`, `man`, `rfc`, `mdn`, `ours`) or a book id (`python`,
  `kmp`, `ktor`). `lang` (kotlin, swift, python, typescript, sql, docker, git, bash...) boosts matching tags/books; if absent,
  the harness passes the languages of the project (build files in the working directory) as a soft boost, never a filter.
- Result (text, wrapped in the existing `<external-content source="docs">` data-not-instructions marker):
```
docs_search "cancel a coroutine immediately" -> 3 results [budget: 2/4 searches, 2/3 opens, ~0.8k/4k tokens left this turn]
1. id=so:69097765#a2  Stack Overflow, answer, accepted, +87, 2021, CC BY-SA 4.0, by <author>
   "Use job.cancel() only cooperates if the loop calls ensureActive() or a suspending function. For blocking code ..."
   ```kotlin
   while (isActive) { ... }
   ```
2. id=kmp:coroutines-basics#cancellation  Kotlin docs (Apache-2.0) ...
```
- Per result at most **550 characters** of excerpt (about 150 tokens, a code block counts in full only up to 8 lines),
  at most 4 results, so a search answer is at most about **700 tokens**. The excerpt is the best sentence window or code
  block of the matched passage, chosen from the stored unit, never the page header boilerplate.
- `docs_open(id)`: one answer or one section, default 2000 chars, hard 4000 (about 1000 tokens). For a Q&A it returns
  the question summary plus the chosen answer, not the whole page; `part=a3` or `part=next` to continue. IDs are opaque
  and stable (`<source>:<doc>#<part>`), valid without Kiwix running (the unit text is in the index, §781.4).
- **Budget per turn** enforced by the harness wrapper, not by the model: 4 searches, 3 opens, 4000 tokens of docs output in
  one user turn (a "turn" = one user message and the tool loop it triggers). Past the budget the tool answers one line:
  "docs budget for this turn used; answer from what you have or say what is missing". Counters are shown in the header so the
  model can plan. Per session also 60 calls (loop guard, same family as `loopguard`).
- **No network**: the tool reads only the local index (and optionally Kiwix for the original page). It never calls the internet,
  `web_search` stays a separate tool with its own permission. If the index is absent: "no offline docs index on this machine".
- Where it lives per client:

| Client | Implementation |
|---|---|
| ERI Code (sandbox) | keeps the two Pi tool names `docs_search`/`docs_open` (rename of `docs_read`, old name kept as alias for one release) in `runner/gate.ts`, bridge ops in `graph.py` call the server service |
| QuERI online | MCP tool of eri-coding (same service) |
| QuERI offline / laptop | `eri-pi/core/src/docs.ts` (new) over the local pack (§781.6), same schema, same budget code |
| ERI Chat | `cerca_wiki`/`leggi_wiki` stay for encyclopedic questions (Wikipedia, medicine, travel); for programming topics they become thin wrappers over the same service so there is one ranking. No new Chat tool names, no extra tools in the always-on core pack (SPEC §180) |

### 781.4 The search layer (the real work)

**Service.** A new small container `docs-index` (Python, FastAPI, `python-libzim`, SQLite) in the `offlineknowledge`
compose project on `eri-bus`, read-only mount of the ZIM folder, index files in `/mnt/cache/appdata/docs-index/` (NVMe).
`eri-coding-mcp` calls it (replaces `kiwix.py`'s search path, keeps `KIWIX_URL` for `docs_open` of raw ZIM pages and as rollback);
brain-assist reaches it through the same MCP or `DOCS_INDEX_URL`. Owner gate and `external-content` wrapping as today.

**Index format: one SQLite file per source ("shard").** `shards/<source>.sqlite` with
- `unit(id, title, kind, text_zstd, tags, score, accepted, year, licence, author, url_path)`;
- `fts` FTS5 table over `title + text` with a tokenizer that keeps code tokens (`tokenchars='._-#+:'`, `porter`
  off for code, `unicode61`), `bm25()` with title weight 3;
- `vec` a separate memory-mapped file of int8 vectors (1024 dim, one scale per vector), brute-force dot product (numpy on
  the server, plain TypedArray on the laptop). Brute force on 1.5 M x 1024 int8 (1.5 GB) is on the order of 100-200 ms per query on this CPU
  (to measure), so no HNSW is needed up to about 2 M units; it keeps the format identical on server and Mac and portable by `rsync`.
- A `manifest.json` per shard: source id, upstream version/date, licence text and URL, build date, embedder name+revision, unit count, sha256.
Why not pgvector (as `eri-rag-api`): the pack must move to a laptop and work with zero services; the RAG database is for
the owner's private documents and must not mix with public corpora; a shard can be rebuilt or dropped alone.

**What is indexed (unit = the thing the model will read).**
- *Stack Overflow, good answers only.* Filter by tag (initial list, to be confirmed by the tag scan in phase 1: `kotlin`, `android` +
  `kotlin`, `kotlin-coroutines`, `jetpack-compose`, `swift`, `swiftui`, `ios`, `python`, `typescript`, `javascript` + `node.js`, `sql`,
  `postgresql`, `sqlite`, `mysql`, `docker`, `docker-compose`, `dockerfile`, `git`, `bash`, `shell`, `linux`, `gradle`, `ktor`) AND (the question
  has an accepted answer OR an answer with score >= 5) AND the question is not closed as duplicate. One unit per question: title +
  question text cut to 500 chars + the best answer (accepted, else highest score; a second answer only if score >= 20) cut to 1500 chars with code
  blocks kept whole where possible; comments dropped. Estimated size of the filtered set: roughly 1.5 M units (my estimate from public tag counts:
  about 4 M questions carry those tags, 35-45 % pass the quality filter; **the tag scan of phase 1 replaces this guess**).
  A hot tier (accepted AND score >= 10, estimated 0.4-0.6 M) is built first.
- *DevDocs and MDN / man / PEP / tldr / our repos:* split by heading into sections of about 800 characters with a 100-character overlap and the
  page title and breadcrumb as prefix; code blocks never split. Estimate 150-250 k units for all DevDocs + MDN + man + PEP + tldr + the section E repos.
- Other Stack Exchange sites: same rule as Stack Overflow, score >= 3 or accepted, estimated 0.3-0.5 M units in total for the first wave.

**Embedder.** `bge-m3` (already deployed, 1024-dim, multilingual so Italian questions about English docs work), same as `eri-rag-api`
(`EMBED_MODEL: eri-embed` through LiteLLM). Honest numbers, NOT measured here (nothing was run): body of the model is about 300 M
parameters of transformer, so about 0.2 TFLOP per 350-token unit; on this CPU that is 1-4 units/s with 8-16 threads, so 1.5 M units
would take **5-17 days of CPU**, i.e. 9-35 nightly 6-hour windows. Three ways, to be chosen by the phase-1 micro-benchmark (1000 real units, 3 embedders):

| Option | Build time for 2 M units | Index vectors | Notes |
|---|---|---|---|
| a. bge-m3 on CPU, nightly cap | 2-5 weeks | 2 GB int8 | respects "no GPU", too slow for a first build; fine for increments |
| b. bge-m3 on GPU in ONE maintenance night via the existing `eri-embed` alias (llama-swap loads/unloads it) | about 2-4 h at 150-300 units/s (to measure) | 2 GB int8 | needs the GPU free of the owner's session; the coding model is evicted for that window; run once, then increments on CPU |
| c. small English embedder (bge-small-en / e5-small class, 33 M params, 384-dim) on CPU | 15-40 units/s: **12-35 h in 2-4 nights** | 0.8 GB int8 | English-only, weaker on Italian queries, a second model to ship; query embedding on the laptop is trivial |
**Recommendation: b for the first build, a for increments**, with c as the fallback if the GPU window is refused. A different embedder for query and index is a
silent failure (`embedder` is in the manifest and checked at query time; a mismatch disables the dense leg and logs it).

**Query path (server).**
1. Normalise (keep error strings and identifiers verbatim; split `camelCase` for the keyword leg only).
2. Keyword leg: FTS5 bm25 top 40 per eligible shard. Dense leg: the query embedded once by bge-m3 (CPU copy, persistent, fallback path of `eri-embed`), top 40 over the same shards.
3. Merge with RRF as in `eri-rag-api/server.py:1067+` (same `RRF_K`), boost for accepted/high score and for a tag match with `lang`, small penalty
   for answers older than 8 years when the question mentions a recent version.
4. Rerank the best 20 with the existing `sb-reranker` (Infinity bge-reranker-v2-m3, CPU, `RERANK_URL` pattern, silent fallback to RRF order if it is down,
   `eri-rag-api/server.py:1144-1152`). Target latency: under 1.5 s end to end warm, under 4 s cold (to measure).
5. Pick the excerpt inside the winning unit (best window by overlap with the query terms), attach header fields, apply the 550-character cap.
Latency of the old path (`/search` on Xapian) is not a reference: it was never measured and has no quality rerank.

**Size, time, RAM, increments (estimates, none measured).**

| Part | Units | Text (zstd) | FTS5 | Vectors int8 | Total |
|---|---|---|---|---|---|
| Stack Overflow filtered | 1.5 M | 1.4 GB | 1.5 GB | 1.5 GB | about 4.5 GB |
| DevDocs + MDN + man + PEP + tldr + our repos | 0.2 M | 0.3 GB | 0.3 GB | 0.2 GB | about 0.8 GB |
| Other SE sites (first wave) | 0.4 M | 0.4 GB | 0.4 GB | 0.4 GB | about 1.2 GB |
| Total | 2.1 M | | | | **about 6.5 GB** (fp16 vectors would add 2 GB) |
- Build job: Python, one process, streams the ZIM through `python-libzim` (cluster order, so sequential reads on the array disk: the 107 GB SO ZIM is a
  one-pass scan of roughly an hour of I/O), extracts and filters, batches 64 units to the embedder, commits every 2000 units (resumable: the shard
  keeps the last ZIM entry index). Cron on the host as the other nightly jobs: `ionice -c3 nice -n19`, cgroup v2 `MemoryMax=6G` and `memory.high=5G`
  (same mechanism as `oom-hardening-2026-07-29`), `/usr/local/bin/python3` because of the minimal cron PATH, run 01:30-06:30, not 05:30 (graph refresh)
  and not while the mem0-ingest 6-hour pull runs. Expected resident memory: under 3 GB (batch buffers + one open ZIM; ZIM access is mmap, page cache is reclaimable).
  Never through the FUSE share (two freezes in September): ZIMs from the data disk path, index on the NVMe cache.
- Increments: a new ZIM release is a new shard version. The build compares per-unit hashes, re-embeds only changed/new units, writes
  `shard.sqlite.new` and swaps atomically; the old one is kept for one cycle. Kiwix releases are quarterly or yearly for most books, so a
  full-incremental run is rare; the DevDocs and our-repo shards re-run in minutes.
- Query RAM on the server: the service maps vectors (about 2 GB, shared page cache) plus Python, under 3 GB; `mem_limit: 4g` for the container.

### 781.5 Server, QuERI online, ERI Chat

ERI Code and QuERI online use the server service through eri-coding MCP: `search_offline_docs`/`read_offline_doc` stay registered as deprecated
aliases of `docs_search`/`docs_open` for one release so existing sessions and bridges keep working. ERI Chat: encyclopedic questions
unchanged; programming questions in Chat go through the same service only via the thin wrappers; no new always-on tools. The tool never
returns personal data (public corpora only), so it stays in the general tools of the agents and in the spaces' allowlist as `cerca_wiki` is today.

### 781.6 The laptop (24 GB), offline: a portable pack

Goal: QuERI on the owner's laptop with the local model and no server must have the same `docs_search`/`docs_open`.
- **Pack = a folder of shards + manifest, no ZIM, no kiwix-serve.** Because every unit stores its own text (§781.4), `docs_open` needs no ZIM.
  Profiles (selected at sync time by the owner, default `lite`):

| Profile | Contents | Size |
|---|---|---|
| `lite` | all DevDocs + MDN + man + PEP + tldr + our repos shards (full text) + SO hot tier for the languages in use (about 300 k units, accepted and score >= 20) | about 3 GB |
| `full` | `lite` + SO filtered full tier + first-wave SE sites | about 8-10 GB |
Both fit the "10-20 GB" budget with room for the local model (a hard-quantized dense 27B or a MoE needs 11-19 GB of the 24 GB, §772.1), because shards are
memory-mapped and only touched pages are resident (target: under 1 GB resident for `lite`).
- **Query side on the laptop:** keyword leg is SQLite FTS5 (Node 22+ `node:sqlite`; whether the official binary has FTS5 compiled in must be
  verified in phase 1, otherwise `better-sqlite3` or a Rust helper); dense leg needs a query embedding: a `bge-m3` Q8 GGUF (about 0.6 GB) served by
  a second `llama-server --embedding` instance next to the chat model, or the same server if the profile already runs one. If no embedder is available,
  the tool runs keyword-only and says so in the header (`mode: keyword`); no cross-encoder on the laptop (RRF order only).
- **Sync:** `eri docs sync [--profile lite|full]` (a subcommand of the QuERI CLI, done after the `/model` and remote-control PRs, §781.8) pulls the
  manifest from the server over the existing authenticated channel and rsyncs only the changed shards (`rsync --partial --inplace` or a chunked HTTP range
  fetch with sha256 per shard). Resumable, verifiable, and a no-op when the manifest hash is unchanged. Works over the LAN/Tailscale; after the sync the
  pack is self-contained.
- Local-only shard: `swiftui-xcode` built on the laptop from Xcode's own documentation (proprietary), flagged `local_only` in its manifest and excluded from
  every sync and export by code and by test.
- The pack is never part of a release or of the public repository (§781.7).

### 781.7 Licences, attribution and the MPL repo

- Stack Overflow / Stack Exchange content is CC BY-SA (4.0 for posts after 2018-05-02, 3.0 before, shown per post on the page). Attribution = author, link to the
  post, licence name, change notice if edited. CC BY-SA is share-alike: derivative TEXT must be offered under the same terms.
- ERI is MPL-2.0 (AGPL-3.0-only from 16/11 to 13/12). CC BY-SA 4.0 declares one-way compatibility with GPLv3 and AGPLv3, **not** with MPL-2.0; CC BY-SA 3.0 and 2.5 do
  not either. There is no lawyer on this project, so the rule below is conservative and mechanical instead of a legal opinion, and it is the same under MPL-2.0.
- **The rule the tool and the harness enforce, not the model's good will** (the local model forgets):
  1. Every result header carries `source, kind, score/accepted, year, licence, author, url` (author and link from the page markup; if absent, the post id).
  2. Each result also carries `copy: ok|ask|no`: `ok` for permissive/PD sources (Apache, MIT, CC0, PD), `ask` for CC BY-SA 4.0 and CC BY, `no` for CC BY-SA 3.0/2.5 and
     anything proprietary or unknown: for `no` the model may explain the idea but must not copy code verbatim.
  3. The harness appends a **deterministic "Sources" footer** to the final answer of any turn that called `docs_open` or showed a `docs_search` result the answer relies on:
     `Sources: Stack Overflow answer 69097765 by <author>, CC BY-SA 4.0 (link)`. It is generated from the tool log, not by the model.
  4. The system prompt gets one short, cache-stable sentence at the END of the stable block: "When you use a docs result, say so, keep the Sources footer, and
     never paste more than 6 lines of code from a `copy: ask` result without telling the user; write code from understanding, add a
     `// Adapted from <url> (<licence>)` comment if a snippet is adapted." No change to the prefix bytes (prompt-cache rule of the repo).
  5. Index and packs are for private use of the owner's machines: no export, not in releases, not in the public repo, and `THIRD_PARTY_NOTICES.md` lists the corpora by name,
     licence and URL when the feature ships.
- Permissive code corpora (§781.2.F) keep the SPDX id and path per unit; the model may not copy more than a signature or a short idiom from them.

### 781.8 Phases, PRs, estimates, risks, conflicts

Stated in days of agent work, not calibrated. Fewest PRs, big and coherent (the owner's rule): **3 PRs**, one measurement phase that is not a PR.

| Phase | Content | PR | Days |
|---|---|---|---|
| 0 Download and measure (no PR) | download A, B, C-first-wave, D, E (about 5 GB total, out of the 5.3 TB free) in the nightly window; tag scan of the SO ZIM (count by tag, how many pass the filter); micro-benchmark of the 3 embedders on 1000 units (CPU only: bge-m3 CPU copy, bge-small if available) and brute-force search latency | none | 1.5 |
| PR 1: index and service | `docs-index` container + compose block, shard builder with filter/chunker/resume/increments, FTS5 + vectors + RRF + sb-reranker, manifest, cron wrapper with cgroup cap, `docs_search`/`docs_open` in eri-coding MCP with aliases, bridge ops and `gate.ts` names, budget + attribution footer code and tests (golden for the budget, for `copy:` flags, for the footer), config docs (`configuration.md`), THIRD_PARTY_NOTICES, SPEC text | 1 | 7 |
| First build (no PR) | bge-m3 on GPU in one maintenance night (option b) or CPU nights; then verify `docs_search` returns on 10 hand questions | none | 0.5 + wall time |
| PR 2: laptop pack | `eri-pi/core/src/docs.ts` (SQLite + int8 brute force + optional embedder), `eri docs sync`, profiles, `local_only` shard for Xcode docs, offline test with the server unreachable | 1 | 5 |
| PR 3: Chat wrappers + prompt | thin `cerca_wiki` programming path, one-sentence prompt rule, deprecation of the old tool names, docs | 1 | 1.5 |
| Phase 9 Evaluation | §781.9, needs the GPU free | none | 2 |
| Optional later | code corpora (F), Android docs crawl, more SE sites | 1 | 3-5 |
Total core: about **17 days of agent work** plus wall-clock for the builds. 

Order relative to the in-flight QuERI/ERI Code phase plan (phases A-K): this is independent from fases B-K and may run in parallel as a third track. PR 1 can start now (new
files, only the eri-coding MCP and the compose project). PR 2 waits for the `/model` merge (it adds a local embedder next to the local chat model; do not touch `provider.ts`,
`roles.ts`, `local.ts`, `env.ts`, `store.ts`) and for the recovery-kit profile to be decided (§772: the kit has no MCP and no server, so it is the first customer of the
laptop pack; it needs `docs_search` registered through the kit profile, not through MCP). PR 3 touches `brain-assist` tool text only after the in-flight notifications work to avoid the
tool registry file.

Files in conflict: `eri-pi/core/src/runner/gate.ts` and `eri-pi/core/src/policy.ts:160` (tool names; one-line changes, plan fase F also edits this runner area: rebase right before merge),
`eri-pi/core/src/index.ts` (one `installDocs` line at the end, shared hot spot of the plan), `code-runner/code_runner/graph.py` and `engine.py` (op names `docs_search`/`docs_read`: keep old names working),
`eri-coding-mcp/server.py` (the tool block at `:798`), `docker-compose.yml` of `second_brain` on the server (only an environment line), `docs/operate/configuration.md`.
Not touched: remote control (§771), `/model` provider code, recovery kit core, Kanban, notifications.

Risks:
1. Estimates of the embedding time are the biggest unknown (a 10x error either way); phase 0 measures it before PR 1 commits to a build plan.
2. Index quality on code questions: the dense leg can bring semantically close but wrong-version answers; mitigated by the version-age penalty and the evaluation.
3. GPU window for the first build conflicts with the daily-driver model being resident (the known swap fragility of `qwen38-27b`); do it at night with the watchdog warm-up in mind.
4. SO ZIM scan is 107 GB of random-ish reads on the array disk: ionice and the direct disk path, never the FUSE share.
5. Licence misreading: mitigated by mechanical `copy:` flags and the "ask/no" default; real legal review is out of scope.
6. FTS5 availability in Node on the laptop is unverified.
7. A good tool does not make the local model use it: the evaluation (§781.9) also measures how often it is called when it should be, and the description wording is tuned there.

### 781.9 Evaluation: does it really help? (later phase, GPU free)

Method: 30 synthetic programming questions, each with a **mechanically verifiable expected result**, run against the same local model (Qwen 3.8, same
sampling, same system prompt) in two arms: A = no docs tool, B = `docs_search`/`docs_open` with the budget of §781.3. Same questions, 3 repetitions per arm (temperature as in production).
Questions are written fresh here as synthetic prompts, never copied from Stack Overflow, with the answer defined as a check, not a text:

| Type | Count | Verification |
|---|---|---|
| API usage with exact signature or flag (e.g. "which flag makes `git worktree remove` ignore a dirty tree", "Ktor client: how to set a request timeout per call") | 8 | expected string/flag present (regex) |
| Write a small function/snippet that must run | 8 | run it in the sandbox against a hidden unit test (Python, TypeScript, Kotlin script, SQL on SQLite, bash with `shellcheck`) |
| Debug an error message (given the error text and a 10-line snippet) | 6 | the patched snippet passes the hidden test |
| "How does X work" with a factual core (Docker layer caching, HTTP 304 handling, Postgres partial index, Compose `remember` semantics, Git rebase onto) | 4 | 3 rubric facts, each present or not |
| Recent/rare API where the model's memory is likely stale (Compose Multiplatform, Tauri v2, KMP, Gradle version catalog) | 4 | hidden test or exact identifier |
Metrics: pass rate per arm (primary), the delta with a paired comparison per question (McNemar-style: counts of fixed and broken), tool calls per question, tokens added per
question, whether the final answer carries the Sources footer when docs were used, latency per turn. **Criterion "it is worth it":** B beats A by at least 5 questions out of 30 on the
pass rate averaged over the 3 repetitions AND breaks at most 2 questions A got right AND adds under 4 k tokens per question on average AND at least 80 % of the calls the owner marks as
"clearly needed" were actually made. If the gain is under 3 questions the design falls back to option "docs without semantic leg" (keyword + rerank only) and the embedding cost is not paid for the SO tier.
A small ablation inside arm B: keyword only versus keyword + dense versus + rerank, to know which leg pays. Results go in a private note, not in the repo.

### 781.10 Decisions for the owner (max three, with the recommendation)

1. **Embedding build: bge-m3 on GPU in one maintenance night (b), increments on CPU.** Alternative: small English embedder on CPU only, no GPU window (c, 12-35 h in 2-4 nights, weaker on Italian queries).
   Recommendation: b, after phase 0 measures the CPU speed; if the measurement says CPU bge-m3 is 4+ units/s, a is acceptable and no GPU is needed.
2. **Scope of the first index:** Stack Overflow filtered by the eight languages + all DevDocs/MDN/man/PEP/tldr + the section E repos + the four first-wave SE sites (about 6.5 GB on the server, `lite` pack about 3 GB on the laptop).
   Recommendation: yes to exactly this; code corpora and the Android crawl stay out until the evaluation shows a gap.
3. **Attribution as a hard rule:** the deterministic "Sources" footer plus `copy: ask|no` flags, and a no-verbatim-copy default for CC BY-SA 3.0 posts, accepting that the model sometimes explains instead of pasting.
   Recommendation: yes; it is the cheapest way to stay inside CC BY-SA without a lawyer. Related open point: whether to crawl developer.android.com (CC BY 4.0 text, Apache-2.0 samples) for the Android apps: recommended later, only if the evaluation shows Android questions failing.

### 781.11 Tests and what is verified

Verified on 2026-11-30 (no model started): the code paths and line numbers of §781.1; the live kiwix catalog on the server (book names, `articleCount`, `_ftindex` tags); one live Kiwix search
on Stack Overflow and on two DevDocs books; one Stack Overflow page's structure (score, accepted class, tags, per-post licence string); the Kiwix OPDS catalog for sizes and URLs of §781.2.A-C; the GitHub
repository licences and sizes of §781.2.E; the tldr-pages zip size. NOT verified: embedding speed, index sizes and unit counts (all estimates, marked), latency, FTS5 in Node, content licences of the
docs folders in §781.2.E (repo licence only), RFC rsync size, whether the ZIM page markup exposes the author name on every post, the result quality of any of this. To write with the code, not now: golden tests for the
budget counters, the `copy:` flags, the footer generator, the filter on a 200-page sample ZIM fixture, shard atomic swap, `local_only` exclusion from sync, the old tool names still working.

### 781.12 Phase 0 measurements and phase 1 implementation (2026-11-30)

Measured on the server under heavy load (load average 40-77), so every rate is a floor. Measurements replace the estimates above.

| Item | Estimate in 781.4 | Measured |
|---|---|---|
| Stack Overflow filtered units (10 tag groups, accepted or score >= 5) | 1.5 M | **2.56 M** (sample of 4 000 of 24.1 M question pages; python 1.08 M, sql 0.88 M, swift 0.17 M, typescript 0.13 M, bash 0.10 M, git 0.08 M, docker/gradle 0.05 M each, kotlin 0.04 M, ktor 6 k) |
| Hot tier (accepted and score >= 10) | 0.4-0.6 M | **0.14 M** |
| Licence of the SO units | n/a | 51 % CC BY-SA 3.0 (`copy: no`), 49 % 4.0 (`copy: ask`) |
| DevDocs (all 242 books), man, MDN, PEP, tldr, our repos, 4 SE sites | 0.2 M + 0.4 M | **1.3 M + 0.43 M + 0.05 M + 0.03 M + 0.01 M + 0.05 M + 0.17 M** |
| Total units | 2.1 M | **about 4.6 M** |
| Index size | 6.5 GB | **about 13 GB** (3.3 KB per SO unit, 2.1 KB per documentation unit, of which 1.03 KB the int8 vector) |
| bge-m3 on GPU (resident, no model swap) | 150-300 units/s | **120-138 units/s** for 500-character units, **55-63 units/s** for 2 000-character units |
| First build | 2-4 h | **about 13 h of GPU time**, three nights of 5 hours at `--rate 90` |
| Dense brute force | 100-200 ms per query | 0.46 s per 2 M vectors with 4 threads (loaded host) |

Finding that changes the builder: reading the Stack Overflow ZIM entry by entry (path order) decompresses a different cluster for almost
every page (20 000 consecutive entries read 848 MB; a full pass would read terabytes). `docs_index/zimscan.py` reads the Stack Exchange ZIMs
cluster by cluster in file order instead (400 clusters in 23 s with two processes; about 6 hours for the full file, limited by parsing).

Implemented in phase 1: `docs-index/` (shard format with FTS5 and int8 vectors, checkpointed and incremental builder, hybrid search with
RRF and a silent reranker fallback, keyword-only mode, HTTP service, `deploy/` with a build wrapper, a compose overlay and an example Dockerfile,
all NOT activated), `docs_search` / `docs_open` / `docs_sources` in eri-coding-mcp with the per-turn budget (4 searches, 3 opens, 4 000 tokens,
60 calls per session; keyed by `X-Eri-Session` and `X-Eri-Turn`), the `copy:` flag and licence in every result, the Sources footer appended by the
ERI Code runner from the tool log, and rule 12 of the working principles. Not in phase 1: QuERI and direct MCP clients do not get the footer
(nothing calls `docs_sources` for them yet), the laptop pack (PR 2), the ERI Chat wrappers (PR 3).

### 781.13 Phase 2: the portable pack (2026-11-30)

Implemented: `eri docs sync|status` and the `docs_search` / `docs_open` tools over a local pack, `eri-pi/core/src/docs/`.
- Reader: `node:sqlite` (loaded on first use; FTS5 verified on Node 24.16, NOT on Node 22) for the keyword leg, a TypedArray loop over the int8 vectors
  (1024-row blocks) for the dense leg, RRF as on the server, no cross-encoder. `mode: keyword` or `hybrid` is in every result header. The query is embedded by
  an OpenAI-compatible endpoint (`ERI_DOCS_EMBED_URL`, a local `llama-server --embedding`); the shard's manifest names the embedder and a different one
  turns the dense leg off for that shard. A shard with no embedder is keyword-only.
- Same budget (4/3/4000, 60 per session), same result text, same `copy:` flags and licences as the server; the `Sources:` footer is appended to the final
  assistant message from the tool log (`message_end`), once.
- Server side: `/v1/pack?profile=` (lists what a client may download; `lite` = DevDocs, MDN, man, PEP, tldr, our docs, hot tier of Stack Overflow; `full` =
  the same with the full Stack Overflow shard plus the Stack Exchange sites) and `/v1/file/<name>` with HTTP Range. Every shard manifest now carries size and
  sha256 of its three files; finished shards are plain files (no WAL). The builder derives `so-hot` (accepted answer and score >= 10) after building `so`.
- `eri docs sync`: resumable, sha256-verified, free-space check, a no-op when current. A shard flagged `local_only` is never listed by the server, never
  replaced or removed by `sync` (also when a server lists it) and never part of a release.
- Not done: building the Xcode documentation shard (`swiftui-xcode`) on the Mac from Xcode's own cache (the format and the exclusion are in place, the extractor is not);
  the pack is not in any release or in the public repository; vector search on a laptop needs a second `llama-server --embedding` process (about 0.6 GB for the Q8 file).

### 781.14 Corpus builders: Stack Overflow from the dump, more shards, guards, evaluation (2026-12-01)

Built, not run (nothing here downloads or embeds):
- **Stack Overflow from the official dump** (`docs_index/so_dump.py`): streams `Posts.xml` and `Users.xml` (`.7z` through the 7-zip CLI to stdout,
  `.gz` or plain; nothing is extracted to disk). Three resumable passes into a local staging database (selection by tag perimeter and by accepted answer
  or score; HTML to text with code kept byte for byte; author names), then units in question-id order, deduplicated on the normalised title (the best
  answer wins). The perimeter is python, javascript, typescript, kotlin, swift, rust, go, bash, sql, docker, git, android, ios, linux, gradle, ktor. Closed
  questions are out. Each unit keeps author, link, date, tags, versions and the licence of the post by its date (4.0 from 2018-05-02, 3.0 before: so `copy: ask` or
  `copy: no`, and the `Sources:` footer prints author, link and licence). Tiers: `--so-tier hot` (accepted, score >= 10) or `full`.
- **Other shards**: RFC text, HTML documentation trees (Python docs), official-language docs (Rust book and reference, Go, TypeScript handbook) in the `official`
  shard; `docs-index/sources/catalog.json` records for each corpus the licence, the `copy` flag, how to fetch and how to update; `deploy/acquire.sh` prints the
  commands (dry run) and runs them only with `--run`. Android developer docs are deferred (a crawl, no source repository).
- **Guards**: the build stops cleanly (exit 75, resume later) when the 1-minute load is above 40, when GPU 0 has less than 2 GiB free or `nvidia-smi` does not answer, or after
  `--max-gpu-minutes` of embedding; one stream at a time (a lock); it refuses to write on a FUSE share.
- **Evaluation**: areas `docs` and `docs_base` of `scripts/eval` (docs/dev/eval-ab.md): the same questions with and without retrieval, mechanical checks.

Estimates for the Stack Overflow dump run (NOT measured: no dump here): raw 22 GB of `.7z` on a data disk (about 100 GB of XML are streamed twice); pass 1 and
pass 2 are limited by the 7-zip decompression and by the HTML parser, about 20-30 minutes and 1-1.5 hours; about 1-1.5 GB of RAM in pass 1; staging 4-8 GB on the local fast
disk, deleted when the build is done; then the embedding, at the rates measured in 781.12 (about 85 units/s for Stack Overflow-sized units), 2.6 M units are about 8-9 hours of
GPU 0, in nights of 4-5 hours. The index is about 8.4 GB for Stack Overflow, as in 781.12.

#### 781.14.1 The night run, and how to resume it

`docs-index/deploy/night-run.sh` is the one script of the first big build. It reads a settings file (`DOCS_NIGHT_ENV`, kept outside the repository because it holds
the machine's paths: python, the raw-dump disk, the fast disk for sources, shards and staging, the logs, the ZIM folders, the embedder URL, the folder of `7zz`) and runs three steps in
order, each one resumable:

1. **acquire**: `acquire.sh <id> --run` for the Stack Overflow dump, python-docs, rfc, rust-book and go-docs. `curl -C -` resumes a partial file; a finished id leaves a marker in the log folder.
2. **passes**: passes 1-3 of `so_dump.py` (CPU only, at most `PASS_MAX_HOURS` per run). Needs `7zz` (`deploy/install-7zip.sh`, which installs nothing until it is given the SHA-256
   of the official file). A finished phase is not redone; a phase cut in the middle starts again from its beginning (pass 1 is the longest: give it a full night).
3. **embed**: shards `official,rfc,so` through bge-m3 on llama-swap, at most `EMBED_RATE` units/s, `--window-end`, `--max-gpu-minutes`, stopping on host load, on less than 2 GiB free on GPU 0
   or when `nvidia-smi` hangs. Shards checkpoint every 2000 units.

Every night: run the same command again. It prints `ALL DONE` and exits 0 when the last marker is set; exit 75 means "not finished, run again"; 3 means a disk check refused
(raw dump disk below 150 GB, fast disk below 30 GB), 4 that another run holds the lock. `--dry-run` prints the plan, the disk estimates and the current free space and writes nothing.
Logs: `night-YYYYMMDD.log` in the log folder. After the first complete run the same script is the update job: new dump, same command, only changed units are embedded again.

### 781.15 Docs of our tools and Linux man pages: sources, licences, build (2026-12-02, keyword only)

Two shards built with the existing pipeline, **keyword-only** (`--no-embed`, `has_vec=0`, `embedder: null`, no GPU): search is FTS5 + the cross-encoder rerank
of 781.4, no dense leg. Same schema as `so`; every unit carries `source`, `book`, `licence`, `author`, `url_path` (printed in the `Sources:` footer). A later run with an
embedder only adds the vectors (unit hashes unchanged). Sources are fetched into one fresh folder per download (`<raw>/ours/<name>/`, depth 1, sparse), treated as untrusted:
the tree reader never follows symbolic links and never leaves its root.

**`ours`** (docs of the tools the apps are written with). The licence was read in the fetched copy: the LICENSE of the repository **and** a search of the docs folder itself
for any other licence statement (the repository licence is not the licence of the text).

| Book | Repo, folder | Licence of the text | Units |
|---|---|---|---|
| `kotlin-lang` | `JetBrains/kotlin-web-site`, `docs/topics` | Apache-2.0 (LICENSE; left out: `slack-code-of-conduct.md`, CC BY-SA 3.0) | 7768 |
| `kmp` (Kotlin Multiplatform and Compose Multiplatform) | `JetBrains/kotlin-multiplatform-dev-docs`, `topics` | Apache-2.0 | 2627 |
| `compose-mp` (changelog) | `JetBrains/compose-multiplatform`, `CHANGELOG.md` only | Apache-2.0 | 812 |
| `ktor` | `ktorio/ktor-documentation`, `topics` | Apache-2.0 | 1914 |
| `coroutines` | `Kotlin/kotlinx.coroutines`, `docs` | Apache-2.0 | 768 |
| `tauri` (v2, English) | `tauri-apps/tauri-docs`, `src/content/docs` | MIT (left out: translations, `about/trademark.md`, blog) | 1507 |

15,396 units, 39 MB. `copy: ok` for all. **Not in the shard, on purpose:**
- **Gradle user guide and DSL reference**: CC BY-NC-SA 4.0 (stated in `userguide/overview/licenses.adoc` and in the header of every `.adoc`); the Gradle source code is Apache-2.0, the manual is not.
  Non-commercial plus share-alike is not redistributable in a pack, so it is skipped (catalogue id `gradle-docs`, status `skipped-licence`).
- **Jetpack Compose** (developer.android.com): CC BY 4.0 text but no source repository, only a site crawl: still deferred (781.10). Compose **Multiplatform** is covered by `kmp` and `compose-mp`.
- llama.cpp, swift-book, swift-evolution are in the plan from earlier but their docs licence has not been read: not part of this build.

**`man`** (Linux man pages). Source: the Kiwix ZIM `www.mankier.com_en_all_2026-10.zim` (183 MB, crawl of 2026-10-24/27; the ZIM carries no licence metadata). It is
a crawl of the Fedora-packaged man pages: licences are therefore free-software licences but **different per page** (Linux man-pages project, GNU, Git, util-linux, libraries...).
Each unit records the upstream in `author` (from the page's own `Info` footer, e.g. `Linux man-pages 6.13`, `GNU coreutils 9.12`) and one of two licence strings:
`Linux man-pages project (GPL/BSD-compatible, per page)` or `per page (Fedora-packaged free software, see upstream)`; both are `copy: no` (never copy verbatim), the
`Sources:` footer links the page (`https://www.mankier.com/<section>/<name>`). Left out of the units: package index pages, the POSIX Programmer's Manual (sections `0p/1p/3p`, redistributable
only verbatim), autogenerated `*_selinux` pages, and the embedded tldr "Examples" block (CC BY 4.0, has its own shard). Title is `name(section)`, tags `name manN man`.

Built 2026-12-02 from the 2026-10 ZIM: **585,520 units from 63,262 pages**, 1.33 GB (sqlite 730 MB + the vector placeholder 600 MB), 5 min 40 s on one worker; 10,162 units are
Linux man-pages project pages, 89,935 name no upstream (a date-only footer).

Checked with 6 questions on `ours` and 6 on `man` (keyword, then keyword + rerank): the right page ranks in the first three for all 12 (coroutines cancellation, Ktor `HttpTimeout`, `expect/actual`,
Tauri `#[tauri::command]`, `chmod(1)`, `epoll_wait(2)`, `ssh-keygen(1)`, `tar`...). Latency, warm cache, idle host: keyword 8-14 ms on `ours`, 15-200 ms on `man`; the first query on `man` after a cold
start reads the 730 MB file (0.7-15 s depending on host load); the CPU reranker adds **4-9 s** for 20 candidates (a host under load times out at the 20 s limit and the result silently stays keyword-only).
The reranker cost is the thing to look at before the tool is exposed to the model.

To rebuild (the night script does the same through `default_plan`): `python -m docs_index.build --out <shards> --src-dir <raw>/ours --zim-dir <zim folder> --shards ours,man --no-embed --workers 1 --no-gpu-check`
at low priority (`nice -n 19 ionice -c3`), when the host load is below 20 and at least 12 GB are available. The `.vec` file of a keyword-only shard is a zero-filled placeholder of the same size as the
embedded one (about 1 KB per unit): it can be skipped when a pack is made.
