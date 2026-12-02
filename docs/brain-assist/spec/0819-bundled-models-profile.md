## 819. Bundled models: compose profile `models` (2026-12-02, branch `feat/models-profile`)

Today a new install needs an external OpenAI-compatible endpoint
(`LLM_BASE_URL`). To go public, a person with one machine and no API key must be
able to run `./install.sh --with-models` and get chat plus embeddings locally.
This section decides the design, ships a conservative prototype (compose profile
`models`, OFF by default) and plans "download a model from the UI".

Decided: only MIT/Apache-2.0 pieces are bundled; weights are NEVER baked into an
image, they are downloaded by the user's machine from the official repository at
first start, hash-checked, into a volume. NOT done, on purpose: a bundled TTS,
arbitrary download URLs, fine-tuning, and any change for people who already run
their own endpoint (the profile is off; their `.env` is never rewritten).

### 819.1 Contract

#### Bundled pieces and licences (verified from each repository on 2026-12-02)

| Piece | What it does | Licence | Where verified |
|---|---|---|---|
| llama.cpp `llama-server` | runs GGUF models, OpenAI API (`/v1/chat/completions`, `/v1/embeddings`) | MIT | `ggml-org/llama.cpp` |
| llama-swap | loads/unloads models on demand, groups, aliases, `/health` | MIT | `mostlygeek/llama-swap` |
| bge-m3 | embedding model, 1024 dimensions | MIT | `BAAI/bge-m3`; GGUF build `ggml-org/bge-m3-Q8_0-GGUF` (MIT) |
| Qwen3.5 4B / 9B, Qwen3.6 35B-A3B, Qwen3.8 27B (+ Qwen3.6 27B as an extra) | chat models of the tiers: the newest generation that exists at each size | Apache-2.0 | `Qwen/` model cards (all `apache-2.0`) and the GGUF repos `ggml-org/*`, `unsloth/*` (licence tag apache-2.0 with the official model as `base_model`) |
| speaches (profile `voice`) | OpenAI-compatible speech-to-text | MIT | `speaches-ai/speaches` |
| faster-whisper (+ `Systran/faster-whisper-*` weights) | the STT engine | MIT | `SYSTRAN/faster-whisper` |

All recorded in `THIRD_PARTY_NOTICES.md` (section 3). The images are pulled from
their publishers at `up` and not rebuilt or redistributed by ERI:
`ghcr.io/mostlygeek/llama-swap:v278-{cpu,cuda}-b12921` (llama-swap v278 on
llama.cpp b12921, `llama-server` and `llama-swap` in one image) and
`ghcr.io/speaches-ai/speaches:0.9.0-rc.3-cpu`. Pinned by version tag, the digest
of each is in a comment next to it; a bump is a reviewed change.

**TTS (voice out) is not bundled.** Clear to use: Kokoro-82M weights (Apache-2.0)
and the `kokoro`/`kokoro-onnx` code (Apache-2.0 / MIT) and Chatterbox (MIT code
and weights); both are future candidates, but Kokoro's phonemizer path pulls in
`espeak-ng` (GPL-3.0) and Chatterbox needs a GPU, so neither goes in v1.
Excluded: Piper as maintained today (`OHF-Voice/piper1-gpl`, GPL-3.0; the archived
`rhasspy/piper` is MIT but voices carry per-voice licences, some non-commercial),
Coqui XTTS (CPML, non-commercial), F5-TTS weights (CC-BY-NC). The reference
deployment's own TTS stays an external endpoint (`TTS_BASE`).

#### Embedding model: chosen at install, never changed

`bge-m3` (1024 dimensions) is the ONLY embedder of the profile, and the
README warning stands: switching the embedding model means re-embedding the whole
corpus. `install.sh --with-models` therefore refuses an `.env` whose `EMBED_MODEL`
is not `bge-m3`. The bundled build is the Q8_0 GGUF (0.63 GB), which is close to
but NOT bit-identical with an FP16 bge-m3 (cosine around 0.999, not 1.0): someone
moving an existing database from an FP16 endpoint gets a warning. The embedder
runs on the CPU in every tier (`-ngl 0`), so it never competes with the chat model
for VRAM.

#### Hardware matrix

| Machine | What runs | Notes |
|---|---|---|
| NVIDIA GPU, Linux, amd64 | `llama-swap:v278-cuda-b12921`, layers offloaded (`-ngl 99`) | needs the NVIDIA Container Toolkit (`docker info` lists an `nvidia` runtime): `docker-compose.models-gpu.yml` adds the device reservation. Without the runtime install.sh warns and uses the CPU |
| NVIDIA GPU on arm64 (Jetson, Grace) | CPU image | the CUDA tag is amd64 only here: not covered |
| CPU only, amd64 or arm64 | `llama-swap:v278-cpu-b12921` (both architectures) | tiers `tiny` and `cpu`; slow by nature |
| Apple Silicon Mac | not bundled | Docker has no Apple GPU access; the container would run on CPU. install.sh says so and recommends llama.cpp or Ollama running natively, with `LLM_BASE_URL` pointing at it (the existing path, docs/install/macos.md) |
| AMD / Intel GPU | CPU image | Vulkan/ROCm tags exist upstream, not wired: out of scope for v1 |

#### Tiers (hardware detection and the curated list)

Budget = VRAM of the largest NVIDIA GPU, or RAM when there is none. Detection:
`nvidia-smi`, the `nvidia` runtime in `docker info`, and Docker's `MemTotal`
(`install/models.sh`; tests override with `ERI_FAKE_*`). Rule: the NEWEST
generation that exists and is redistributable at that size; only Qwen3.5, 3.6 and
3.8 are in the catalog (the Qwen3 line was dropped). Checked on the Hub on
2026-12-02: Qwen3.8 exists only as 27B dense (plus Flash-Next, whose licence tag
is `other`, so excluded, and a 2.4T model), Qwen3.6 as 27B dense and 35B-A3B MoE,
Qwen3.5 from 0.8B to 397B. So the small tiers are Qwen3.5 (no newer small model
exists), the CPU MoE tier is Qwen3.6, the GPU tiers from 16 GB are Qwen3.8; no tier
had to fall back for lack of a redistributable GGUF.

| Tier | Picked when | Chat model (file, repo) | Download | Min memory at ctx 16-32k | Expectation |
|---|---|---|---|---|---|
| `tiny` | no GPU and under 12 GB RAM, or a GPU under 8 GB | Qwen3.5-4B Q4_K_M, `ggml-org` | 3.0 + 0.6 GB | 6 GB | answers; tool use is the weak point |
| `cpu` | no GPU, 12-27 GB RAM | Qwen3.5-9B Q4_K_M, `unsloth` | 5.7 + 0.6 GB | 12 GB RAM | works, a few tokens/s |
| `cpu-moe` | no GPU, 28 GB RAM or more | Qwen3.6-35B-A3B Q4_K_M (MoE, 3B active), `ggml-org` | 20.5 + 0.6 GB | 28 GB RAM | usable on CPU because only 3B parameters run per token |
| `8gb` | GPU 8-15 GB | Qwen3.5-9B Q4_K_M | 5.7 + 0.6 GB | 8 GB VRAM | usable assistant |
| `16gb` | GPU 16-21 GB | Qwen3.8-27B UD-IQ3_S, `unsloth` | 12.0 + 0.6 GB | 15 GB VRAM | IQ3 loses a little quality, a 27B still beats a 9B |
| `24gb` | GPU 22-29 GB | Qwen3.8-27B UD-Q4_K_XL | 17.7 + 0.6 GB | 21 GB VRAM, ctx 32768 | very good |
| `32gb` | GPU 30 GB or more | Qwen3.8-27B UD-Q6_K | 22.0 + 0.6 GB | 29 GB VRAM, ctx 65536 | best of the profile |

Extra in the catalog for `--models-add`: Qwen3.6-27B Q4_K_M (`ggml-org`, 19.4 GB).
KV cache is q8_0 with flash attention (the only V quantisation with a verified CUDA
kernel); `-np 1`. The assistant sends a large tool prompt (around 14k tokens), so
`tiny` degrades. `models/catalog.json` is the source: a test checks that the
thresholds in `install/models.sh` equal its `min_budget_gb` / `min_ram_gb`, and that
`models_need_gb` covers the real download size.

**Thinking mode.** These families think by default (model cards). Each chat model is
therefore served twice from the same file: `<id>` with `enable_thinking:false` behind
the alias `local-chat` (assistant, background jobs: `LLM_MODEL`, `LLM_MODEL_FAST`) and
`<id>-think` with `enable_thinking:true` behind `local-think` (`LLM_MODEL_DEEP`), both
through llama-server's `--chat-template-kwargs`, in one swap group, so only one is
resident; switching reloads the model. Qwen3.8's `reasoning_effort` levels are not used.
**MTP / nextn / dflash files** exist in these repos as separate files: not downloaded,
not relied on. Vision (`mmproj`) is likewise not wired in v1.

Every file's repository, name, size and sha256 (the LFS oid) were read from the Hub
metadata on 2026-12-02; weights are not downloaded by this PR. Fine-tunes and
merges (many exist for these families) are excluded: unclear licences.

#### Licence handling for models that are not plain permissive

Every catalog entry has `licence` and `licence_accept`. A model under a custom
licence (Gemma-style terms, Llama community licence, OpenRAIL...) is added with
`licence_accept: true`: `models-init` refuses it unless its id is listed in
`ERI_MODELS_ACCEPT` (`install.sh --accept-licence ID`), after the user read the
licence in the model repository. The v1 catalog contains none: all entries are
MIT/Apache-2.0. Weights are fetched by the user's machine from the official
repository (`huggingface.co/<repo>/resolve/main/<file>`), so ERI redistributes
nothing; the sha256 and size in the catalog come from the Hugging Face LFS
metadata of the exact file.

#### Services (all under profile `models` / `voice`, in an overlay)

`docker-compose.models.yml` (and `docker-compose.models-gpu.yml`) is an overlay,
NOT part of `docker-compose.yml`: only `install.sh --with-models` puts it in
`COMPOSE_FILE` (in `.env`). With the profile off, or the overlay absent, the main
file is byte-for-byte what it was.

- `models-init`: one-shot, reuses the `mem0-api` image (Python, stdlib only,
  entrypoint overridden), runs `models/eri_models.py init`: resolve the tier and
  extras from `catalog.json`, licence check, DISK GUARD (needed bytes minus what
  is already there, plus `ERI_MODELS_MIN_FREE_GB`, default 2; nothing is
  downloaded when it does not fit), download to `<file>.part` with HTTP Range
  resume, size check, sha256, atomic rename, then writes `/models/config.yaml`.
  A hash mismatch deletes the file. `cap_drop: ALL`, read-only root, no port.
- `models`: llama-swap with that config, `ttl: 0` (loaded on first use, kept),
  chat models in group `chat` (they swap among themselves), embedder in group
  `embed` (`persistent`, never evicted), `-np 1` (one slot: the context is not
  divided). Internal network only, NO published port (the endpoint has no auth;
  `docs/operate/hardening.md` applies). Weights volume mounted read-only.
  Healthcheck `curl /health` (llama-swap up; the model loads on the first call,
  so the first request after a cold start is slow).
- `speaches` (profile `voice`): faster-whisper STT, CPU image, no port; brain-assist
  is pointed at it by `STT_BASE=http://speaches:8000/v1` in `brain-assist.env`
  (the user's call, not written automatically in v1).
- `mem0-api`, `eri-rag-api`, `mem0-ingest`, `brain-assist` get an OPTIONAL
  `depends_on: models` (`required: false`), so they start after the endpoint is
  healthy and nothing breaks when the profile is off.

#### Env wiring (real variable names)

| Variable | Value with the profile | Read by |
|---|---|---|
| `LLM_BASE_URL` | `http://models:8080/v1` | mem0-api, mem0-ingest; `install.sh` copies it to brain-assist as `LITELLM_BASE` |
| `LLM_API_KEY` | empty (the compose default `dummy` applies) | same; brain-assist `LITELLM_KEY` |
| `LLM_MODEL`, `LLM_MODEL_FAST` / `LLM_MODEL_DEEP` | `local-chat` (thinking off) / `local-think` (thinking on), aliases of the tier's chat model | mem0-api, mem0-ingest; brain-assist `ASSIST_MODEL`, `ASSIST_MODEL_DEEP`, `CALLS_MODEL`, `MEMORY_END_SESSION_MODEL`, `CODE_MODEL`, `BG_MODEL` (existing install.sh mapping) |
| `EMBED_MODEL` | `bge-m3` (alias of the embedder) | mem0-api, eri-rag-api, mem0-ingest |
| `EMBED_BASE_URL`, `EMBED_API_KEY` | empty: they fall back to the LLM ones | mem0-api, eri-rag-api |
| `ERI_MODELS`, `ERI_MODELS_TIER`, `ERI_MODELS_GPU`, `ERI_MODELS_EXTRA`, `ERI_MODELS_ACCEPT`, `COMPOSE_FILE`, `COMPOSE_PROFILES` | written by install.sh | compose |

`local-chat` is a plain name on purpose (the `eri*` names are reserved for the ERI
Brain model). Users with their own endpoint are unaffected: the profile is off,
`--with-models` on an install whose `LLM_BASE_URL` or `EMBED_BASE_URL` already
points elsewhere STOPS with an explanation instead of overwriting it (also when
the value comes from the shell).

#### install.sh

`--with-models` (profile `full` is unchanged and does not include it),
`--models-tier T`, `--models-no-gpu`, `--models-add ID`, `--accept-licence ID`,
`--with-voice`. Order: detect hardware, pick a tier, check free disk where Docker
keeps its data (`DockerRootDir`; when unreadable, `models-init` checks again),
write `.env`, pull images, run `models-init` in the foreground with progress
(resumable: re-run the installer), then start the stack; the existing health wait
covers `models` (`models-init` is excluded: it exits 0). The model downloads are
the long part of the first install (minutes to an hour on a slow line).
`install/smoke.py` then exercises chat and embeddings through the bundled endpoint.

### 819.2 "Download a model from the UI": feasibility and staged plan

**Feasible, in two stages, with a hard limit: only the curated catalog.**

*v1 (this section, CLI).* `./install.sh --models-add <id>` against
`models/catalog.json` (fields: `id, role chat|embed|vision, repo, file, sha256,
size, licence, licence_accept, min_mem_gb, ctx`). It records the id in
`ERI_MODELS_EXTRA`, runs `models-init` (disk guard, resume, hash), regenerates
`config.yaml` and recreates `models`. The added model is served under its own id;
the `local-chat` alias stays on the tier's model until `ERI_MODELS_TIER` changes.
`vision` is in the schema but no entry ships (needs an `--mmproj` file per model:
a v2 task). `embed` additions are refused for any model that is not 1024-dim
bge-m3 (see the embedder rule).

*v2 (not built): `model-manager` + Settings > Models.* A small API service behind
admin auth (same gate as other admin settings; never reachable by a normal
user or an agent tool), plus an admin-only Settings > Models page in the
dashboard:

1. lists the catalog with the FIT for the detected hardware (VRAM/RAM are read by
   the manager from `nvidia-smi` / `/proc/meminfo` or from values install.sh
   wrote): "fits", "fits with CPU offload (slow)", "too big";
2. shows the licence and requires an explicit tick for `licence_accept` entries;
3. downloads server-side with progress (SSE), resume, sha256, into the models
   volume, and shows free disk before and after;
4. regenerates `config.yaml` and reloads llama-swap (it already supports
   `-watch-config`; otherwise a restart through a narrow, allow-listed call);
5. delete (refused for a model that is currently an alias target), set default
   chat alias.

The manager gets the models volume read-write and NO Docker socket: reload is by
config watch, not by controlling containers.

*Risks and the answer to each.*

| Risk | Answer |
|---|---|
| Disk fills (downloads, plus a big model next to old ones) | refuse before starting when `size + headroom` does not fit; headroom default 2 GB; one download at a time; delete is first-class |
| Partial or corrupt download | `.part` file, size check, sha256 against the catalog, atomic rename; a bad hash deletes the file |
| GPU/RAM out of memory when the model loads | catalog `min_mem_gb` and the fit badge; llama-swap keeps one chat model resident; a failed load is reported by `/health` and the UI, the previous alias target stays; never auto-load on download |
| Licence | `licence_accept` + explicit acceptance recorded (id, who, when); no model under a non-permissive licence in the default tiers |
| Untrusted GGUF (parser bugs in llama.cpp, poisoned weights) | NO arbitrary repo/URL; filenames are validated; files come only from catalog entries with a pinned sha256 reviewed in a PR; the model runs in a container with no capabilities, no published port, and a read-only weights volume |
| Endpoint without auth | internal network only; if ever published, an API key (llama-swap `apiKeys`) first |
| Embedder swapped by accident | `embed` role locked to the installed embedder; changing it is a documented migration, not a button |

*Explicitly out of scope:* arbitrary URLs or "any Hugging Face repo", user-uploaded
GGUF, fine-tuning/LoRA, quantising in the product, multi-node, automatic updates
of weights, and replacing the embedder.

### 819.3 Public-release readiness checklist

Already in the repository: `LICENSE` (AGPL-3.0-only, per-file SPDX headers,
pre-AGPL MIT text kept), `DCO` with `dco-check.py` in CI, `THIRD_PARTY_NOTICES.md`
with `licence-check.py`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `CONTRIBUTING.md`,
`CREDITS.md`, the privacy guard (`privacy.yml`), `pin-check.py` and `renovate.yml`,
`install-smoke.yml` (installer from scratch with a fake LLM, bash 3.2 check),
`migrations.yml`, multi-arch images (`images-arm64.yml`), release APKs, and the
install guides under `docs/install/` (quickstart, linux, macos, unraid), plus
`docs/deploy`, `docs/operate`, `docs/legal/PRIVACY.md`.

Missing or to decide (list only):

- the compose profile `models` is a prototype: needs a real install on each tier
  (CPU amd64, CPU arm64, NVIDIA) before it is advertised; a CI job can only test
  the profile OFF and `docker compose config`;
- `speaches` is wired as a service, not yet as automatic `STT_BASE`; no TTS bundled;
- public image registry visibility and an image signing/SBOM story (cosign,
  attestations); a release process page (versioning, changelog, who can tag);
- a public security-reporting path in practice (contact, response time, disclosure
  policy) beyond the file; a threat-model page for a LAN-published install;
- repository history scan for secrets and personal data before the switch
  (privacy guard covers new commits), and the `second-brain-host.env.example`/docs
  Italian-language leftovers (`docs-language-check` baseline);
- first-run experience for someone with no endpoint, no GPU and 8 GB RAM (the
  `tiny` tier is a floor, not a promise) and an honest "what works without a
  good model" page;
- hardware CI: no GPU runner, so CUDA paths are untested in CI;
- support policy: supported OS/Docker versions, upgrade path of `models-data`
  (catalog changes, removed models), telemetry statement (none), issue templates
  for install problems;
- legal: trademark/name use of "ERI", contributor licence wording after the AGPL
  change (decided 16/11: DCO + grant clause), export/AI-regulation notes for a
  public model-running product.

### 819.4 Tests and what is verified

`tests/test_models_profile.py` (no network, no daemon): catalog validity and
licences, config generation for CPU and GPU, disk guard refuses before any
download, resume with `Range`, sha256 mismatch removes the file, unsafe catalog
entries rejected, tier choice for thirteen hardware cases through `install/models.sh`,
bash thresholds equal the catalog (and each tier's download fits `models_need_gb`), every tier uses a Qwen3.5/3.6/3.8 model, install.sh flags and bad `--models-tier` exit
2, the overlay is profile-gated, has no published port, pins its images, and
THIRD_PARTY_NOTICES names every bundled piece.
Verified by hand: `docker compose config` with the profile off (service list
identical to main), with the overlay but no profile, with `models,voice`, and with
the GPU overlay. NOT verified here, on purpose: any image pull, any model
download, a model actually loading, `install.sh --with-models` end to end (needs
GBs and, for the GPU path, a GPU runner).
