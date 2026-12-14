## 830. Adoption ease (2026-12-02, branch `adoption-ease`)

An outside review of the install guide named four frictions that stop a newcomer before the
first useful answer; the owner asked for more web-search providers. Each claim was checked
against the code first; this section records what was real and what was done. Not done, on
purpose: re-embedding any existing corpus, changing package visibility, changing the code
default of any `live`/`dry_run` switch, and the unattended (`-y`) default profile.

### 830.1 Embedding width

The columns are `vector(1024)` (migration 0001, `eri_rag`, `mem0_memories`) and the 1024 was also
hard-wired in `mem0api/store.py`. `EMBED_DIMS` of the Embeddings connector was read by nobody.

- `packages/brain_core/embed_dims.py`: `EMBED_DIMENSIONS_MODE` = `auto` (default: send
  `dimensions: 1024` only to `text-embedding-3-*`), `api`, `truncate` (cut + L2 normalise, for
  Matryoshka models only), `off`. `EMBED_DIMENSIONS` must be 1024 or unset.
- `eri-rag-api` and `mem0-api` use it: the request carries `dimensions` only when due (mem0 used
  to send it to every model), and a vector of another width raises `EmbedDimensionError` whose
  message is the fix. No sequential retry for a wrong model. bge-m3 requests are byte-identical to before.
- `install/smoke.py embed` applies the same rule and prints the same message.
- Installer: on a NEW database with a terminal, a question offers bge-m3 from the endpoint,
  OpenAI text-embedding-3-small, a bundled bge-m3, or another model; unattended installs get a
  warning when the endpoint is `api.openai.com` and the model is still `bge-m3`.
- `./install.sh --with-embeddings`: the `models` service with the embedder alone (tier `embed`,
  not a hardware tier), CPU, opt-in: it adds about 1.5 GB of RAM and a download, so it is not in
  `core`. The image is the pinned llama-swap of §819.

### 830.2 Memory at the end of a conversation

`MEMORY_END_SESSION_MODE` defaults to `dry_run` in code, and nothing in the install set it, so
normal chats left no memory. `install.sh` now writes `live` into `brain-assist.env` for a NEW
database only, and only while the line is absent: an existing install, and a value set by hand, are
never touched. The code default and every other mode (`MAIL_AUTOREPLY_MODE`, `CHECKINS_MODE`,
`MATRIX_MONICA_MODE`, `SELF_REVIEW_MODE`, mail triage) are unchanged. The installer prints what is
stored and how to switch it off; `docs/install/quickstart.md` documents the trade-off.

### 830.3 Profiles

The interactive question recommends `full` when at least 8 GB of RAM are free (Docker's limit,
capped by `MemAvailable` on Linux) and defaults to it; below that, `core`. `-y` and `--profile`
are unchanged (unattended = `core`) and the installer and quickstart say so. «ERI essential» in
the README is `core`.

### 830.4 Images

`images-arm64.yml` already built the `multiarch` index (QEMU) on tags, weekly and by hand, and
`install.sh` already used it; it was skipped on a repository without `ARM64_RUNNER`. It now runs
on the free native arm64 runner when the repository is public. The installer says «pulling
prebuilt images» and, on a failed pull, «building locally, 15-25 minutes» with the reasons.
`docs/install/images.md` lists the owner's steps to make each package public.

### 830.5 Web search providers

`WEB_SEARCH_PROVIDER` = `searxng` (default when `SEARXNG_URL` is set) | `brave` | `tavily` | `exa`,
in `brain-assist/assist/websearch.py`. Endpoints and parameters were read from each provider's
documentation on 2026-12-02. Keys: `BRAVE_API_KEY`, `TAVILY_API_KEY`, `EXA_API_KEY`, from the
environment only (no generic key slot exists in Settings yet). Only the query is sent; results are
fenced untrusted data; the caller lookup stays on SearXNG; Serper is left out (§ docs/install/web-search.md).
`web_search` is in `PUBLIC_TOOLS`, not `EGRESS_TOOLS` (it sends a query, not a model-chosen URL):
unchanged. A second provider as automatic fallback: SPEC §931.

### 830.6 Tests and what is verified

`brain-assist/tests/test_websearch_providers.py` (mapping, 401/403/402/429/432/5xx, timeout,
bad body, no key, key never in log/reply, fenced output), `packages/brain_core/test_embed_dims.py`,
`eri-rag-api/test_embed_dims.py`, `tests/test_install_smoke_embed.py`, `tests/test_models_profile.py`.
All providers were exercised with mocked HTTP only: no real provider was called, no real key
was used, `install.sh` was not run end to end here (Docker was not started).
