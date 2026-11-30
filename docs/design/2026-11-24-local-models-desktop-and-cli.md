# Local models in the desktop app and the CLI: engine, catalogue, exposure, routes A/B

Status: **design proposal, 2026-11-24**. Document only: no code, no behaviour change.
Rooted in `main` at `06f57a06`. Every statement is marked: **[code]** read in this repository, **[web]** read online on 2026-11-24, **[hypothesis]** not verified (and to be tried in Phase 0).
Names are generic (the person, the owner); no host, address or personal data.

---

## 0. Summary (10 lines)

1. **Goal:** in the desktop app (ERI Chat / ERI Brain, Tauri) the person installs a local model chosen from a catalogue of ours; the app looks at the computer and **proposes** only those that fit; the same model is usable from the `eri` CLI as a "local" provider.
2. **Engine: `llama.cpp` (`llama-server`)**, downloaded on request and pinned to a build, as a child process. MIT licence [web], it is already ERI's production engine [code: CLAUDE.md], official binaries for macOS arm64 and Windows CPU/Vulkan/CUDA/ROCm [web]. Ollama, MLX, mistral.rs are discarded for v1 (§2).
3. **Hardware in Rust** (total and free RAM, chip/GPU, VRAM, disk, battery); the rule is a **memory budget** (Apple ≈ 2/3 of RAM, dedicated GPU ≈ VRAM − 1 GiB) against `weights + mmproj + KV(context) + margin`. With 24 GB: **Gemma 4 26B-A4B (IQ4_XS, 12.7 GiB)** as the ambitious choice, **Gemma 4 12B QAT (6.5 GiB)** as the comfortable one (§3).
4. **Signed JSON catalogue (Ed25519) served by the server**, with a pinned Hugging Face revision and sha256 per file; the app verifies signature and hash before using anything. First verified list: **7 models**, all Apache-2.0 (§4).
5. **Exposure:** a *gateway* on `127.0.0.1` with a random port and a local token in front of the engine; shared file `~/.eri/local/local-models.json`; the CLI reads it and registers the `eri-local` provider. From the WebView (an https page of the server) the gateway is spoken to with `fetch` + strict CORS, **not** with IPC: remote pages stay without capabilities (§6).
6. **Route B (local model with only the computer's tools, without Brain)** is phase 1: cheap, offline, opens nothing. In the CLI the agent loop of Pi already exists; in the desktop app phase 1 is chat/vision **without tools**.
7. **Route A (the server calls the model on the computer)** is feasible but expensive: I recommend variant **A2, an outgoing channel from the computer** (WebSocket to brain-assist, as already planned for `eri remote`), not direct Tailscale. Computer off → model "not available", never a silent fallback.
8. **A third way, which you had not asked for: C.** The agent loop runs on the client and **calls the Brain's read-only tools on the server as MCP** (client → server, outgoing). No tunnel, no open port, the model stays local. I recommend **B → C → A**, A only if really needed (§7).
9. **UI:** the "Local models" panel is a window **of the desktop** (a device-bound setting, SPEC §182.1: those stay on the device); the website shows them read-only; the chat selector is already ready (`ModelLocation.LOCAL`, SPEC §115).
10. **Estimate:** Phase 0 (trials) 3 days, Phase 1 (core + CLI) ~8 days, Phase 1b (desktop UI) ~6 days, Phase 2 (C) ~5 days, Phase 3 (A2) ~11 days. Needed: an evening of trials on the M3 Mac 24 GB, a Windows PC, the catalogue signing key and 6 decisions (§11).

---

## 1. Goals, non-goals, privacy

### Goals

- Install and use a local model **without a terminal**: choose, download, chat. Offline included.
- **Automatic and honest** proposal: the app does not offer what does not fit, and says why.
- **One model downloaded, two uses**: desktop and CLI read the same files and the same gateway.
- No new network dependencies to use it: after the download it works without a server.
- No security regression of the app: the server's pages stay without IPC [code: `capabilities/setup.json`, README "Security model"].

### Non-goals (v1)

- Not replacing the server's model: the local model is **in addition**, with the "Local" badge [code: SPEC §115].
- No training, no fine-tuning, no serving the model to other people at home.
- No Linux desktop support (the desktop app exists only for macOS arm64 and Windows x64 [code: `desktop-release.yml`]).
- No Intel Mac (the desktop build is `aarch64` [code: README, installer names]).
- No paid/API model in this flow: those stay BYOK on the server (SPEC §73).

### Privacy

ERI's rule (declared by the owner) is that personal data does not go out to third-party models: the local model **is** the path that respects it best. Design consequences:

- A local turn does **not** go through the server and is **not** saved there by default (§8.4, question 3).
- The download talks only to the catalogue host (Hugging Face, non-"gated" files [web]) and to the ERI server; no telemetry. The server does not know which models the person has, unless the app tells it (optional, §8.3: per-device state, already foreseen by SPEC §182.2).
- The local gateway's token does not leave the computer (0600 file / user ACL) and never ends up in argv or in environment variables [code: same criterion as `eri-credentials.json`, SPEC §93.2].

---

## 2. Engine

### 2.1 What is already in the repository [code]

- The CLI is Pi (MIT, pinned) with `eri-pi/core` in-process; the `eri` provider is `openai-completions` and **`checkBaseUrl` already accepts `http` towards loopback** (`eri-pi/core/src/provider.ts`). A second local provider is therefore an addition, not a rewrite.
- The server already runs `llama-server` (mainline for Gemma, ik/beellama for Qwen) with `--jinja`, MTP, mmproj [code: CLAUDE.md]. We know the engine, its traps (KV V=q5_x that falls back to CPU, `--parallel` that divides the context, lazy buffers) and its format (GGUF).
- Android already has a local catalogue **with URLs pinned to a revision and sha256**, and a licence notice before download (`LocalModelCatalog.kt`, SPEC §4.C/§16.9). The desktop must do the same, not worse.

### 2.2 Comparison

| | **llama.cpp `llama-server`** | **Ollama** | **MLX (`mlx-lm`)** | **mistral.rs / candle** |
|---|---|---|---|---|
| Licence | **MIT** [web: master's LICENSE, "The ggml authors"] | MIT for the core [web, secondary sources] | MIT [hypothesis: not re-read today] | MIT / Apache-2.0 [hypothesis] |
| Compatible with the repo's AGPL-3.0 | Yes: separate process; MIT would be compatible even if linked. Goes in `THIRD_PARTY_NOTICES.md` (already cited) | Yes (separate process) | Yes | Yes (also linkable in-process) |
| Model format | **GGUF**, the same as the server's and not Android-LiteRT's (that is `.litertlm`) | GGUF but in its own blob store (`~/.ollama`): files not shareable in clear with the CLI | MLX safetensors: **a second catalogue**, no Windows | GGUF (mistral.rs) / safetensors; architecture coverage to be verified |
| Platforms | macOS arm64 (Metal), Windows CPU/Vulkan/CUDA/ROCm [web: assets of build b12676] | macOS, Windows | Apple Silicon only | all, but GPU builds more delicate |
| Models we need (Gemma 4, hybrid Qwen3.8) | Yes: already in production here | Yes but behind their integration | Coverage to be verified | **[hypothesis]** Qwen3.8 (architecture `qwen3_5`, hybrid) and Gemma 4 + MTP might be missing or behind |
| MTP (speculative) | `--spec-type draft-mtp` in mainline since 2026-05-16 [web: PR #22673, read only in search results] and used by us [code] | not exposed in a controllable way [hypothesis] | not applicable | [hypothesis] no |
| Weight | A few binaries + DLLs; **no system daemon**; backend chosen per platform | App + daemon with auto-start, fixed port 11434: **a second product installed by our app** | Python (or Swift) runtime | In-process: no sidecar |
| Updates | Numbered builds `b####`, very frequent (b12676 is from the same day, pre-release [web]) → **a build is pinned** and updated by hand | Done by the Ollama app itself (outside our control) | pip | cargo |
| Silent install | Download an archive and extract it into a user folder: **no installer, no admin** | Installer with privileges | pip + Python | Nothing (in-binary) |
| macOS signing/notarisation | A binary downloaded by us **without** `com.apple.quarantine` starts without Gatekeeper; on arm64 at least an ad-hoc signature is needed: we do it after the download (`codesign -s -`) [hypothesis, to be tried in Phase 0] | Signed by them | n/a | n/a |
| Windows / antivirus | Unsigned `.exe` in `%LOCALAPPDATA%`: risk of heuristic false positive (Defender) [hypothesis]; ERI's MSI is already unsigned [code: README] | Signed by them | n/a | A single unsigned `.exe` of ours |

### 2.3 Recommendation: ONE, `llama.cpp`

- **It is already our engine**: same flags, same format, same expertise, and bug fixes arrive from where they arrive for the servers.
- **One GGUF catalogue** for desktop, CLI and (in future) server.
- **As a downloaded sidecar**, not embedded in the installer: the MSI/DMG stay small (today no engine inside), and the engine build is updated without redoing the two desktop products. The build is in the catalogue (§4) with sha256 per platform, in the **same signed envelope**.
- **Ollama** stays useful in one way only: if the person already has it, the CLI can treat it as any OpenAI endpoint (`~/.eri` → provider with `baseUrl`, already possible today with `eri login --base-url`). We do not install it.
- **Re-evaluate** MLX (speed on Apple Silicon [hypothesis: not measured]) and mistral.rs (zero sidecars) once Phase 0 has numbers on llama.cpp and if performance or coverage is lacking.

### 2.4 Backend per platform

| Platform | Archive (name of build b12676 [web]) | Notes |
|---|---|---|
| macOS arm64 | `llama-<b>-bin-macos-arm64.tar.gz` | Metal included; no choice to make |
| Windows x64, any GPU | `llama-<b>-bin-win-vulkan-x64.zip` | **Default**: one archive for NVIDIA, AMD and Intel, no CUDA runtime to download |
| Windows x64, NVIDIA (option) | `llama-<b>-bin-win-cuda-12.4-x64.zip` or `…-13.5-…` + `cudart` archive | Faster [hypothesis: not measured] but heavy (the CUDA DLLs are hundreds of MB [hypothesis: not re-read]) and driver-dependent; only as "advanced" |
| Windows x64, CPU only | `llama-<b>-bin-win-cpu-x64.zip` | For PCs without a GPU or with a GPU under 4 GiB |
| Windows AMD (option) | `…-win-rocm-10.0-x64.zip` | Ignored in v1: Vulkan is enough [hypothesis] |

The archives' size does **not** appear in the page read (`[web]: "sizes not shown"`): to be measured in Phase 0.

---

## 3. Hardware detection and recommendation rules

### 3.1 What is needed and how it is read (Rust, in the `eri-local-core` crate)

| Datum | macOS | Windows | Crate/call |
|---|---|---|---|
| Total RAM | `hw.memsize` | `GlobalMemoryStatusEx` | `sysinfo` (MIT/Apache) |
| Free/available RAM | `host_statistics64` (free + inactive + purgeable) | `ullAvailPhys` | `sysinfo::available_memory()` |
| Chip / CPU | `machdep.cpu.brand_string` (e.g. "Apple M3"), `hw.perflevel*` for P/E cores | CPUID / `sysinfo` | `sysinfo` + `sysctl` |
| GPU and VRAM | Apple Silicon: **unified memory**, no separate VRAM; GPU cores from `system_profiler SPDisplaysDataType -json` (slow, ~1 s, once) | DXGI: `DedicatedVideoMemory` and `VendorId` (0x10DE NVIDIA, 0x1002 AMD, 0x8086 Intel) | `windows` (MIT) |
| Confirmation "from the engine" | `llama-server --list-devices` after the download: the number that **really counts** is the one the engine sees | same | child process |
| Disk space | the models folder's volume | same | `sysinfo::Disks` |
| Battery / mains | `pmset -g batt` or IOKit | `GetSystemPowerStatus` | `starship-battery` or a native call [hypothesis: choose in Phase 0] |

All in pure functions on a serialisable `Hardware` struct, with **JSON fixtures** for the tests (§9): the recommendation logic never touches the system.

### 3.2 The memory budget

```
budget_gpu_mib =
  Apple Silicon : total_ram * f        with f = 0.66 if total_ram <= 36 GiB, 0.75 above   [hypothesis]
  dedicated GPU : vram - 1024
  CPU only/iGPU : min(available_ram - 4096, total_ram * 0.5)
```

The Apple factor comes from the "wired" memory limit that macOS grants the GPU (`recommendedMaxWorkingSetSize`): it is in the order of two thirds of RAM on machines up to 36 GB, three quarters above **[hypothesis: to be read in Phase 0 with `llama-server --list-devices` on a real Mac; it can be raised with `sysctl iogpu.wired_limit_mb`, but we do not do it from an app]**.

```
required_mib = weights + mmproj_if_vision + kv_per_1k_tokens * (context/1000) + engine_margin
engine_margin = 768 MiB (compute buffers, lazy CUDA/Metal graphs [code: CLAUDE.md, "lazy buffers"])
```

Rules:

1. **Fits** if `required_mib <= budget_gpu_mib` at the model's default context; if it does not fit, the app tries to **reduce the context** down to the model's minimum (8k) before discarding it.
2. **Recommended** = the most capable among those that fit with **at least 20% margin** on the budget, and `free_ram` ≥ `required_mib` (otherwise: "close some apps" instead of hiding the model).
3. **MoE on insufficient GPU (Windows):** a MoE with few active parameters runs acceptably even with experts in system RAM (`--n-cpu-moe`) [hypothesis: flag to be verified in the pinned build]; the catalogue declares `moe: true` and the rule admits `vram >= active_weights_and_kv` + enough RAM for the rest, marking it "slower".
4. **Estimated speed** = `memory_bandwidth / active_bytes_per_token` (indicative; the bandwidth is in the app's chip table). Under 5 expected tok/s the model is "too slow to chat". The estimate is **replaced by a measurement** after the model's first trial (5 s benchmark, saved in `local-models.json`). E.g.: a base M3 has about 100 GB/s of bandwidth [hypothesis: general knowledge, not re-read today] → 26B-A4B (≈ 4 B active, ~2 GiB at 4 bit) on paper ~ tens of tok/s, 27B dense at 3 bit (~11 GiB) on paper ~ 8 tok/s: this is why with 24 GB the MoE is proposed.
5. **Battery:** on battery under 30% without a charger the app does not start a model over ~10 GiB without asking; warning, not prohibition.
6. **Disk:** required `size + 20%` free on the models folder's volume (the `.part` file and the final one do not coexist: it is renamed).
7. **Only one model loaded at a time** (§5), so the budget is per model, not for the sum.

### 3.3 Proposal by RAM band (**verified** files, §4.3)

Sizes in GiB = bytes / 2³⁰. "Budget" uses the 0.66 factor (macOS ≤ 36 GB) [hypothesis].

| RAM | Budget GPU ≈ | Comfortable (fits with ample margin) | Ambitious (fits tight or slower) | Does not propose |
|---|---|---|---|---|
| **8 GB** | 5.2 GiB | Gemma 4 **E2B** Q4_K_M (2.9 GiB), context 8k | E4B QAT q4_0 (4.8 GiB) only without vision and context 4k | everything else |
| **16 GB** | 10.5 GiB | Gemma 4 **E4B** QAT (4.8 GiB) or **12B** QAT q4_0 (6.5 GiB), ctx up to 32k | 12B Q8_0 (11.8 GiB) **no**: above the budget | 26B and beyond |
| **24 GB** | 15.8 GiB | **12B** QAT (6.5 GiB) | **Gemma 4 26B-A4B UD-IQ4_XS (12.7 GiB)**, ctx ~16k | 27B at ≥ Q4 (15.4 GiB + KV does not fit) |
| **32 GB** | 21 GiB | 26B-A4B IQ4_XS | **Qwen3.8 27B UD-Q4_K_M (15.4 GiB)**, Gemma 4 31B Q4_K_M (17.1 GiB) | Q8 |
| **64 GB** | 48 GiB | Qwen3.8 27B Q4_K_M | **Qwen3.8 27B Q8_0 (27.1 GiB)**, 31B Q8 | models > 100 GB (see note) |

Windows with **NVIDIA/AMD**: same sizes, with `budget = VRAM − 1 GiB`: 8 GiB of VRAM → 12B QAT (6.5 GiB) fits only with a low ctx; 12 GiB → comfortable 12B, 26B-A4B IQ4_XS with experts on CPU; 16 GiB → 26B-A4B IQ4_XS; 24 GiB → Qwen3.8 27B Q4_K_M. **CPU only:** E2B or E4B; the 12B only if ≥ 5 tok/s expected (usually not).

Note: Qwen3.8 "Flash-Next" has the `qwen-community-1.0` licence and the Q4 weighs 111 GB [web]: **excluded**.

---

## 4. Catalogue

### 4.1 Format (JSON, served by the server, signed)

New read-only endpoint: `GET /v1/local-models/catalog` → `{ "catalog": {...}, "signature": "<base64 Ed25519>", "key_id": "k1" }`; the source file lives in the repo (`brain-assist/data/local-models-catalog.json`) and is changed **with a PR**. The server serves it without interpreting it.

```jsonc
{
  "schema": 1,
  "version": "2026-11-24.1",            // monotonic: the app rejects a version older than the one already seen
  "valid_until": "2027-02-24",           // afterwards, the app uses the last copy and warns ("catalogue expired")
  "engines": [
    { "id": "llama.cpp", "build": "b<PINNED-IN-PHASE-0>", "license": "MIT",
      "assets": [
        { "platform": "macos-arm64",  "backend": "metal",  "url": "https://github.com/ggml-org/llama.cpp/releases/download/<b>/llama-<b>-bin-macos-arm64.tar.gz",    "sha256": "<to be measured>", "size": 0 },
        { "platform": "windows-x64",  "backend": "vulkan", "url": ".../llama-<b>-bin-win-vulkan-x64.zip", "sha256": "<to be measured>", "size": 0 },
        { "platform": "windows-x64",  "backend": "cpu",    "url": ".../llama-<b>-bin-win-cpu-x64.zip",    "sha256": "<to be measured>", "size": 0 }
      ] }
  ],
  "models": [
    {
      "id": "gemma-4-26b-a4b-iq4xs",
      "name": "Gemma 4 26B-A4B",
      "family": "gemma-4", "moe": true, "params_b": 26, "active_params_b": 4,
      "license": { "spdx": "Apache-2.0", "url": "https://ai.google.dev/gemma/docs/gemma_4_license", "checked": "2026-11-24" },
      "quant": "UD-IQ4_XS",
      "files": [
        { "role": "weights", "url": "https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF/resolve/c099eb48e663fd284577b04978a94ffccb261841/gemma-4-26B-A4B-it-UD-IQ4_XS.gguf", "size": 13597177568, "sha256": "babd1e389d386352f71600765d37390f7dc993fbfad6725caccf996ffe34aecf" },
        { "role": "mmproj",  "url": ".../mmproj-F16.gguf", "size": 1193058784, "sha256": "418a6d8723067cd712235facbbc5cba6c8fbbd413fc1292d2aace5a027d5a42f", "optional": true },
        { "role": "mtp",     "url": ".../mtp-gemma-4-26B-A4B-it.gguf", "size": 461766816, "sha256": "6326fb9f5e487aa8dcdd313a091e3c67724cb2a666ec3b7d2895b5b26d93ed1b", "optional": true }
      ],
      "context": { "default": 16384, "max": 131072, "min": 8192 },
      "kv_mib_per_1k_tokens": null,        // to be MEASURED in Phase 0 (at ctx 16k/32k, KV q8_0); until then the app uses a prudent estimate
      "min_memory_mib": 14500,             // weights + margin at the minimum ctx
      "vision": true, "tools": true, "reasoning": "optional",
      "languages": ["it", "en", "fr", "de", "es"],   // [hypothesis]: to be verified on the model, not from the card
      "requirements": { "macos": ">=13", "gpu_backends": ["metal", "vulkan", "cuda"], "min_ram_gib": 16 },
      "launch": { "ngl": 99, "flash_attn": true, "cache_type_k": "q8_0", "cache_type_v": "q8_0", "jinja": true, "extra": [] },
      "tier": "ambitious", "recommended_for_ram_gib": [24, 32]
    }
  ]
}
```

Rules of the format:

- **URLs pinned to a revision** (Hugging Face commit hash), never `main`: the sha256 holds for that revision. It is the same criterion as `LocalModelCatalog.kt` [code]. The `size` field is for disk space and resume.
- **`launch`** contains only flags from an **allow list** (`ngl`, `ctx`, `flash_attn`, `cache_type_k/v`, `jinja`, `spec_type`, `n_cpu_moe`…): the app does **not** run arbitrary strings from the catalogue. V for KV only `f16` or `q8_0` [code: CLAUDE.md, V q5_x falls back to CPU without warning].
- **`tools: true`** is a catalogue declaration, not a proof: every model enters only after a tool-calling test with the CLI (§9, entry card).
- Languages and quality in Italian: **not** from the model cards; from our entry test.

### 4.2 Signing and verification

- **Ed25519 signature** on the canonical JSON (sorted keys, no spaces). Public key **compiled into the app** (two accepted keys, `k1`/`k2`, for rotation). The server can be compromised; a single signature in the app cannot: **the catalogue also contains the engine, i.e. an executable**, and that is why the signature is not optional.
- Discarded alternative: only sha256 in the catalogue served by the server. It protects against corrupted downloads, not against a compromised server.
- Backup copy of the catalogue **embedded in the app**, for the first offline start; the app rejects versions older than the one already seen.
- Download: sha256 in streaming while writing; at the end of the file comparison with the catalogue; mismatch → the `.part` is deleted, clear error. A file already present is revalidated at start (stat + mtime; full sha256 only on request or after an engine error).

### 4.3 How the admin curates it

1. Script `scripts/local_catalog.py` (new): given `repo@revision` and file name, it queries the Hugging Face API (`/api/models/<repo>/tree/<rev>` gives size and `lfs.oid` = sha256 [web: used for this card]) and **rewrites** `size`/`sha256` in the JSON. No hash written by hand.
2. It checks the licence from the repo's tag (`license:apache-2.0`) and fails if it is not in an allow list (`Apache-2.0`, `MIT`).
3. The owner **tries** the model on their own Mac (entry card §9) and the PR includes it.
4. Signing is done **outside CI** (the owner's offline key, `eri-catalog sign`), because CI must not be able to publish a signed executable. The server serves the signed file.

### 4.4 First concrete list (verified on 2026-11-24 on Hugging Face)

Verified [web]: repo, **current revision** (the API's `sha` field), file name, bytes, sha256 (`lfs.oid`), Apache-2.0 licence from the tags, `gated: false`. **Not** verified: speed, quality in Italian, tool-calling at the indicated quantisation, KV per token, mmproj/MTP working on the build we will pin.

| # | id | Band | File (revision) | GiB | Vision | MTP in repo | Licence |
|---|---|---|---|---|---|---|---|
| 1 | `gemma-4-e2b-q4km` | 8 GB | `unsloth/gemma-4-E2B-it-GGUF@0314792d7f1f7e229411f620751375812bb9faf2` · `gemma-4-E2B-it-Q4_K_M.gguf` (3106738272, `740185b21d22…`) + `mmproj-F16.gguf` (985654080) | 2.9 + 0.9 | yes | no | Apache-2.0 |
| 2 | `gemma-4-e4b-qat` | 8-16 GB | `google/gemma-4-E4B-it-qat-q4_0-gguf@4b4a2c1d584be7264f87aac328a1bc739ce81b6c` · `gemma-4-E4B_q4_0-it.gguf` (5154941280, `676c35070db6…`) + `gemma-4-E4B-it-mmproj.gguf` (991552256) | 4.8 + 0.9 | yes | no | Apache-2.0 |
| 3 | `gemma-4-12b-qat` | 16 GB | `google/gemma-4-12B-it-qat-q4_0-gguf@29d097773436b69ff9feafd636ab4cf873786537` · `gemma-4-12b-it-qat-q4_0.gguf` (6975879296, `93567e57a8fe…`) + `mmproj-…gguf` (175115616) | 6.5 + 0.2 | yes | no | Apache-2.0 |
| 4 | `gemma-4-26b-a4b-iq4xs` | 24-32 GB | `unsloth/gemma-4-26B-A4B-it-GGUF@c099eb48e663fd284577b04978a94ffccb261841` · `…UD-IQ4_XS.gguf` (13597177568, `babd1e389d38…`) | 12.7 + 1.1 | yes | yes (462 MB) | Apache-2.0 |
| 5 | `qwen3.8-27b-q4km` | 32 GB | `unsloth/Qwen3.8-27B-GGUF@4af51b3542f775b0a8e4b310bfb3f17e01c306c9` · `Qwen3.8-27B-UD-Q4_K_M.gguf` (16564259744, `1bce504dfecd…`) + `mmproj-F16.gguf` (927607488) | 15.4 + 0.9 | yes | `MTP/` folder present, content not read | Apache-2.0 |
| 6 | `gemma-4-31b-q4km` | 32 GB | `unsloth/gemma-4-31B-it-GGUF@c1ac76e99d5513b141e8adde7288b85c3f9c32ec` · `gemma-4-31B-it-Q4_K_M.gguf` (18323733440, `38bd64c852c4…`) | 17.1 + 1.1 | yes | yes (515 MB) | Apache-2.0 |
| 7 | `qwen3.8-27b-q8` | 64 GB | `unsloth/Qwen3.8-27B-GGUF@4af51b35…` · `Qwen3.8-27B-Q8_0.gguf` (29047086048, `a680f44a0692…`) | 27.1 + 0.9 | yes | as #5 | Apache-2.0 |

Notes: (a) the revisions are those read today; the Qwen repo was modified on 12/11, which is why **the revision is pinned and not the name**. (b) The full hashes (64 characters) go in the JSON generated by the §4.3 script; here they are abbreviated, the bytes are exact. (c) Models 2 and 3 are the "QAT q4_0" published by Google (trained for 4-bit quantisation), i.e. the official source, not a third-party conversion. (d) Qwen3.8 27B is the same model the server uses every day (in a different quantisation [code: CLAUDE.md]): the behaviour is known.

**Considered and not included:** Mistral Small 4 (119B/6B active, Apache-2.0 [web]) is too large; Ministral 3 (Apache-2.0 [web]) without a verified official GGUF; **Llama and Phi: not verified** (today's Hub searches returned no verifiable current versions), and Llama's "community" licences have usage limits that we do not want to inherit [hypothesis: to be re-read at the time]. Qwen3.8 Flash-Next: `qwen-community-1.0` licence, 111 GB. **The cutoff matters:** the choice ages in a few months; that is why the catalogue is data, not code.

---

## 5. Download and management

- **Folder:** `~/.eri/local/` (macOS and Windows: `%USERPROFILE%\.eri\local`), the same as the CLI's. Below: `models/<id>/<file>`, `engine/<build>/`, `run/`, `local-models.json`. Movable via a setting (external disk): the path is in the manifest.
- **Download:** a single HTTP connection with `Range` and `If-Range`; `.part` + a `.part.json` file with offset, ETag and partial sha256; resume after closing the app or a network drop; **one download at a time** per model; optional bandwidth limit; "Wi-Fi only" as on Android (§4.C) when the network is metered [hypothesis: Windows exposes `NetworkCostType`; macOS does not].
- **Verification before use** (§4.2). A model is `installed` only with all the mandatory files verified.
- **Space:** check before starting (`size × 1.2`) and during (disk full = pause, not a fatal error).
- **Update:** a new catalogue version with a different `revision` for the same `id` shows "update available" with size and reason; it does not download by itself. The old model stays until the new one is verified (then it is deleted). **Engine** update: same logic, in a side-by-side `engine/<build>/` folder; the switch is atomic (symlink/pointer in the manifest) and the previous one stays as rollback until a successful restart.
- **Removal:** per model (deletes the files and the manifest entries) and "Free up space" (old engine, orphan `.part`). Never delete what is not in the manifest.
- **Only one model loaded at a time.** The gateway keeps a single `llama-server` process; choosing another model stops it and starts the new one ("Switching model…" message). Loading Gemma/Qwen from a warm disk takes seconds, from cold tens [code: CLAUDE.md, ~7 s with page cache against 60-90 s].
- **Unload after inactivity:** the gateway sees **all** requests (it is the only door, §6) and stops the engine after `idle_minutes` (default 10; 0 = never). The next start is transparent: the first request waits for the load ("Reopening the model…"). `llama-server` has its own sleep mode in recent builds [hypothesis: not verified], but it is not relied upon: the gateway decides.
- **Low memory:** if the system signals memory pressure (macOS `kern.memorystatus`, Windows `LowMemoryResourceNotification`), the gateway unloads before being killed [hypothesis, Phase 1].
- **Licence:** the install card shows the licence and link and asks for acceptance **once per model and device**, as on Android [code].

---

## 6. Exposure: gateway, manifest, WebView

### 6.1 A gateway in front of the engine

```
 WebView (https page of the server) ─fetch─┐
 CLI `eri` (Pi, provider eri-local) ───────┼─► gateway 127.0.0.1:<random port>  ──► llama-server 127.0.0.1:<other port>
 (other local apps: rejected without token)┘     Bearer token, Host/Origin, CORS,         (different --api-key, never
                                                timeout, idle, a single model             handed to others)
```

- The **gateway is a small Rust library** (`eri-local-core`, about 300-400 lines with `hyper`/`axum`), used by the Tauri app and by a thin `eri-local` binary (for the CLI, §6.3). It does: engine start/stop/idle, authentication, `Host`, `Origin`, CORS and PNA checks, a limit on concurrent requests, **streaming forwarding** (SSE) of `/v1/chat/completions`, `/v1/models`, `/health`.
- **Why not expose `llama-server` directly:** we do not know its CORS/PNA policy [hypothesis], it does not see "inactivity" reliably, and a single port with a single access control is easier to defend.
- It listens **only on `127.0.0.1`** (never `0.0.0.0`); random port at every start; `Host: 127.0.0.1:<port>` mandatory (defence against DNS rebinding); 256-bit token in the `run/token` file (0600; on Windows user-only ACL). Same scheme, and same care, as the login listener [code: `docs/deploy/desktop-login.md`, "Threat model", point 3].

### 6.2 Shared file `~/.eri/local/local-models.json`

```json
{
  "schema": 1,
  "engine": { "build": "b…", "path": "engine/b…/llama-server", "backend": "metal" },
  "installed": [
    { "id": "gemma-4-26b-a4b-iq4xs", "catalog_version": "2026-11-24.1", "revision": "c099eb48…",
      "files": { "weights": "models/gemma-4-26b-a4b-iq4xs/….gguf", "mmproj": null },
      "context": 16384, "vision": false, "tools": true,
      "measured": { "tok_s": null, "prefill_tok_s": null, "at": null },
      "license_accepted": "2026-11-24" }
  ],
  "active": "gemma-4-26b-a4b-iq4xs",
  "idle_minutes": 10
}
```

`run/server.json` (written by the gateway when it is up, deleted on exit) contains `{pid, port, started, model, owner: "chat"|"brain"|"cli"}`; the **token is not in the manifest**, it has its own file. Whoever starts it (app or CLI) takes a lock (`run/lock`); the others attach. The manifest is the **only** contract between app and CLI: schema version, fields only added.

### 6.3 The CLI

- At start `eri` reads `local-models.json`. If a model is installed it registers a second provider **`eri-local`** next to `eri` (`pi.registerProvider`, API `openai-completions`) with `baseUrl: http://127.0.0.1:<port>/v1` and the file's token. **`checkBaseUrl` already accepts it** (loopback), the token passes `isValidToken` (token68) [code]. Model `input: ["text","image"]` if `vision`, `contextWindow` = loaded context **minus the margin** (`effectiveWindow`) [code], `maxTokens` lower than the server's, `reasoning` from the catalogue, `cost: 0`.
- If the gateway is not up: `eri` starts it with `eri-local ensure-running --json` (detached process), then waits for `/health`. If `eri-local` is not there: clear message ("open ERI Chat once" or `eri local install`, Phase 1: downloads the binary from the `desktop-v*` releases).
- New commands (Phase 1): `eri local status|list|use <id>|stop`. In-session selection: Pi's `/model` shows "eri-local/<model>" with the badge.
- **The tools are Pi's** (file, shell, web) with **its approval gates** [code: SPEC §93, `eri-pi/core/policy`]: nothing new to design for route B in the CLI.
- The server is not involved: `eri` also works without login if there is a local model (today without login in non-interactive mode it exits with code 4 [code: `run.ts`]; with `eri-local` code 4 does not trigger).

### 6.4 The WebView that talks to `http://127.0.0.1`

The problem: the page is `https://<server>/chat.html`; the gateway is `http://127.0.0.1:<port>`. Three obstacles: **mixed content**, **CORS**, **Private Network Access** (requests from a public origin to a private/loopback network require a preflight and, from Chrome 142 on [hypothesis: to be re-verified], a user permission).

| Option | How | Pros | Cons |
|---|---|---|---|
| **1. `fetch` to the gateway** (+ strict CORS and injected token) | `initialization_script` (we already use it for `not_found_guard` [code: `lib.rs`]) sets `window.__ERI_LOCAL__ = {base, token}` **only** in the server's windows; the gateway answers the preflight with `Access-Control-Allow-Origin: <configured server's origin>` (never `*`), `Access-Control-Allow-Private-Network: true`, `Vary: Origin` | No capability, no IPC; native SSE streaming; same code as the web client for any OpenAI-compatible model | Mixed content/PNA **to be verified** on WKWebView and WebView2; the token is visible to the page's JS (it is the trust we have in the server's page) |
| 2. Tauri commands (IPC) | `invoke('local_chat_stream')` with `Channel` | The token does not leave Rust | **Requires a capability for remote pages**: the repo's explicit rule is the opposite ("never add `remote.urls`", an XSS on the server would get IPC) [code: `capabilities/setup.json`, README]. The runtime dynamic capability (`add_capability`) exists in Tauri 2 [hypothesis: not re-read]; anyway it reopens the door we closed |
| 3. Custom URI scheme (`eri-local://`) | `register_asynchronous_uri_scheme_protocol` | No TCP port | **Non-streaming** responses (whole body) [hypothesis: to be verified]: the chat would not scroll; on WebView2 it becomes `http://eri-local.localhost`, again mixed content/CORS |
| 4. The server acts as a bridge (the page calls the server, the server calls the computer) | = Route A | — | It is another architecture (§7), with all its costs |

**Recommendation: option 1**, with a **mandatory trial in Phase 0** on a real Mac and a real Windows PC (it cannot be tried in CI). What is known and what is not:

- **WebView2 (Chromium)**: `http://127.0.0.1` is "potentially trustworthy", so mixed content does not block it [hypothesis, known Chromium behaviour]; PNA: the preflight yes, the permission prompt is the variable [hypothesis].
- **WKWebView (WebKit)**: treatment of `127.0.0.1` from `https` **not verified**; WebKit has historically been stricter on mixed content. If it blocks, plan B is option 2 limited to **a single command** `local_fetch` with a capability **scoped to the server's origin** and **inference only**; it requires a decision of the owner because it changes the security model (question 5).
- In any case, the gateway **does nothing beyond inference**: no tools, no files. The residual risk of an XSS on the server that "uses the local model" is therefore CPU consumption and reading the prompts it itself sends; not the computer's data.

---

## 7. Route A, route B and route C

### 7.0 What exists today [code]

- ERI's agent loop (orchestrator) runs **on the server** (`brain-assist/assist/orchestrator.py`). The Brain's tools (memories, documents, journal, CRM, tasks, home) are there; the client sends the text and sees the stream.
- The "**device_action**" mechanism already exists: the server can ask the phone to run a tool *on the phone* (timer, location) and **suspend the turn until it answers** (`orchestrator.py`, SPEC §400). It is the precedent for the server → client direction, but for **tools**, not for the model.
- The model registry can serve only **LiteLLM** models (`WIRED = {"chat": ("litellm",), "code": ("litellm",)}` in `model_registry.py`): a model living on a computer is not representable today.
- The CLI **already** has a complete agent loop (Pi) with local tools and approvals, and talks to the server only for the model [code: SPEC §93].
- The remote CLI plan (`2026-11-16-eri-cli-sync-remote-and-integration.md`, §2) already foresees an **outgoing WebSocket** from the machine to brain-assist, token bound to the machine, revocable, opt-in. The same channel is reused.

### 7.1 Route B: local model, only the computer's tools

What the model sees: files, shell, web **of the computer**; **no Brain**.

- **CLI:** it is already done in the important sense: Pi with the `eri-local` provider has its tools and gates. Cost: the provider (§6.3). **That is why phase 1 starts from the CLI.**
- **Desktop app:** the chat page belongs to the server and has no IPC, so it **cannot** run tools on the computer. In phase 1 the local chat is **conversation and vision only** (text, pasted images, attachments read by the browser), without tools. Whoever wants files and shell with the local model uses the CLI. It is an honest limitation, not a detail: the complete "B" in the app would require an agent loop in the client with privileged tools, i.e. exactly the remote capability the repo forbids.
- **Privacy:** maximum. No request leaves the computer; no server token is needed.
- **Limits:** no personal memory, no documents, no tasks. Context 16-32k against the server's 122k.

### 7.2 Route A: the server calls the model on the computer

Goal: use the **complete** Brain (all tools, cron, WhatsApp, phone apps) with the model running on the Mac.

**A1: direct via Tailscale.** The server opens `https://<machine-name>.<tailnet>:<port>` towards the gateway.
- It requires the gateway to listen on a tailnet interface (not loopback): it **lowers** the security of §6.1 (port reachable from the whole private network), requires TLS (Tailscale certificate) and a second token per device.
- The server runs in a Docker container: the reachability of the tailnet IP from the container is **not verified** [hypothesis: traffic goes out via the host, but it must be tried].
- Discovery: every app tells the server name and port at registration; if the name changes, it breaks.
- It depends on *every* computer being in Tailscale (in our case the Macs of the second person and the owner are; **Windows not verified**).

**A2: outgoing channel from the computer (recommended for A).** The app (or `eri-local`) opens a **WebSocket to brain-assist**, authenticated with a **device token** (the same `app-<user>-eri-cli-<host>` scheme already in use [code: SPEC §93.2, §94]), and announces `{device_id, label, models:[{id, context, vision, tools}]}`; heartbeat every 20 s.
- The server **opens no connection towards the computer**: no ports, no Tailscale required, works behind any NAT, from the home network and outside. The only things on the network are those the app already does (outgoing HTTPS to the server).
- The server treats the computer as an **inference backend**: it sends `{type:"infer", id, request}` (a `chat/completions` request with messages, tool definitions and parameters), the computer answers with `delta` chunks and a `done`. The tool definitions are **data** passed to the model; if the model asks for a call, it goes back to the server as `tool_calls` and **the server executes it**. **The computer executes nothing that comes from the server**: the app accepts only the `infer` type, with a validated schema (no URL, no path, no string that becomes argv), size and duration limit. The server cannot make it run commands: it has a channel into which only tokens enter.
- **Integration:** brain-assist exposes an internal endpoint `/v1/internal/device-llm/<device_id>/v1/chat/completions` (which holds the WebSocket and translates), and **LiteLLM sees it as a normal `openai/…` with an internal `api_base`**. So budget, aliases, thinking presets and registry stay as they were; the registry gains a `device: <id>` field and an `available` computed from the heartbeat (today the `available` field already exists for unwired models [code: `model_registry.py`]).
- **Who can use it:** the model is visible **only to the device's owner** (same criterion as BYOK: "another scope → 404" [code: SPEC §73.2]). The second person does not see the owner's Mac and vice versa.

**Computer off, asleep, offline.**
- Heartbeat missing for > 45 s → the model goes to `available: false`, with reason "Computer not reachable" (in the selector: grey entry and "Local · off" badge, as today for unavailable models [code: SPEC §115.2]).
- A turn already started on that model that loses the channel: **clear error** ("The computer disconnected mid-answer"), with the partial text kept and a "Retry with the server's model" button. **No silent fallback:** a chat chosen as "local only" must not end up on the server's model in secret (it would violate the privacy promise); a fallback is a **per-model choice** (`fallback: "ask"|"server"|"none"`, default `ask`).
- Mac sleep: the WebSocket drops; on wake the app reconnects with backoff. The server's scheduled processes (reminders, briefings) **never** use a device model (they stay on server models): a cron cannot depend on a laptop.

**Tool-calling latency [hypothesis, to be measured].** The path is server ↔ computer for every step of the loop. The network is negligible; the real cost is the **prefill**: the server's tool schemas are large (on Hermes they were ~14k tokens [code: CLAUDE.md]; brain-assist's have not been measured here). A Mac with 12B-26B does prefill in the order of hundreds of tok/s [hypothesis] → **tens of seconds at the first message**, then `cache_prompt` makes the following steps cheap *if the prefix stays identical* (the same trap as `reasoning_effort` described for the server [code: CLAUDE.md]). Needed: a reduced tool set for local models, the device's maximum context declared in the registry (the `effectiveWindow` logic already exists for the CLI [code]), and the already existing automatic condensation [code: "condense"].

**Cost of A:** new provider type in the registry, relay endpoint, versioned WebSocket protocol, reconnection, cancellation flow, per-device quota, device management UI, integration tests that require two peers. Estimate 10-12 days, and *permanent maintenance*.

### 7.3 Route C (not requested, recommended): loop on the client, Brain tools remote

The agent loop runs **on the computer** (in the CLI it is Pi, already ready); the Brain's tools are called **as MCP on the server**, outgoing from the computer, with the device token: the server already exposes `mem0-mcp` (:8767) and `eri-coding-mcp` (:8768) with Bearer [code: CLAUDE.md], and the CLI already has login and device token [code: SPEC §94].

- The **model stays local**; the Brain data the model sees goes from the server to the computer (as any chat already does) and does **not** go to third parties.
- **No incoming channel on the computer, no tunnel, no sleep problem**: if the computer sleeps, nobody looks for it.
- The server **cannot** make the computer execute anything, because it never calls it.
- Choice of tools: **read-only** at first (`search_memories`, `search_documents`, `ask_brain`, `get_journal`, `list_tasks`…); writing with approval.
- Limit: it does not serve the desktop app in phase 1 (the web page has no client-side loop), nor WhatsApp/phone/cron. For those, A.

### 7.4 Comparison and phased recommendation

| | **B** | **C** | **A1** | **A2** |
|---|---|---|---|---|
| Complete Brain | no | read-only (then write) | yes | yes |
| Model privacy | local | local | local; server→computer traffic | local; outgoing channel |
| Open ports on the computer | none (loopback) | none | **yes, on the private network** | none |
| Works with the computer off | no (it is the computer) | no | no | no (unavailable, clear) |
| Works from phone/WhatsApp/cron | no | no | yes (if on) | yes (if on) |
| Security risk | minimal | low | medium | low |
| Estimate | in Phase 1 | ~5 days | ~8 days | ~11 days |
| New dependencies | none | CLI login | Tailscale on all | WS + device registry |

**Recommended path:**
1. **Phase 1: B.** CLI with `eri-local` provider + app with local chat without tools. Zero new risk, immediate value, offline.
2. **Phase 2: C** in the CLI (Brain read-only from a local loop). Low cost, great value for "local model with my memory".
3. **Phase 3: A2**, only if the need emerges to use the Mac's model from phone/WhatsApp/web or to make the server's agents work on it. Until then the maintenance cost is not justified. **A1 is not done** (open port, Tailscale dependency everywhere).

---

## 8. UI integration

### 8.1 Where the settings live (ERI's rule)

The owner's rule of 27/10 (SPEC §182.1) is: *settings that are a person's choice live on the server and are edited on the web; **but those bound to the device stay on the device** and the web can list them read-only per device*. Local models are by definition **bound to the computer** (files, RAM, disk, engine): that is why the panel is **not** a page of the site. But "only in the app" is not written silently:

- **"Local models" panel** = a window of the **desktop**, an HTML page included in the app (`ui/`, next to `setup`), with its **own strict capability** (`models`: `local_hardware`, `local_catalog`, `local_install`, `local_remove`, `local_use`, `local_status`), like `setup.json` [code]. Opened from: the app menu ("Local models…", ⌘⇧M), the tray icon, and the chat selector ("Manage local models").
- **Website, Settings → Chat and models** (6-page IA [code: `2026-11-18-settings-information-architecture.md`]): a **read-only** "On your computers" row, reusing `PUT /v1/app/settings/devices/{device_id}` (scalar `local` fields, already foreseen for every app [code: SPEC §182.2]): `local_models_installed: 2`, `local_model_active: …`, `local_model_ready: true`. With "Forget" as for phones. So the owner sees where a "Local" badge comes from without the server knowing anything else.
- The system text or prompts are **not** changed: they stay in English [code: SPEC §182.1].

### 8.2 Content of the panel

1. **Your computer**: "Mac with Apple M3 chip, 24 GB, 41 GB free, on mains power". If the detection is uncertain (§3.2) it says so and shows the value used.
2. **Recommended for you** (max 3, with a single "recommended choice"): name, size, "about N tokens/s" (declared as an estimate until the first measurement), capabilities (vision, tools, languages), licence. A model that does not fit appears in "Others" **with the reason** ("17 GB needed, you have 15.8 available for the GPU").
3. **Installed**: state, "Use", "Remove", "Try" (one question with a speed measurement).
4. **Advanced**: folder, idle minutes, context, "Vulkan/CUDA" (Windows), "Export log".
5. **Licence notice** before every first download; **summary of what is downloaded** (size, host).

### 8.3 Model selector in chat

`ModelLocation.LOCAL` already exists as a value ("`local` (on-device) is not derived from a registry row … a future desktop app has its own on-device models") [code: SPEC §115.1, `mem0-dashboard/js/chat/models.js`]. The page, if it finds `window.__ERI_LOCAL__`, **adds** a "Gemma 4 26B-A4B · Local" row built from the gateway (`/v1/models`), with the already foreseen colour badge, and a "loading" indicator when the engine is off. No descriptive text, in line with the rule "one row, one label" (§115). The Android structures (`CodeModelInfo.location()`) and web (`modelLocation()`) do not change.

### 8.4 Where local conversations end up

A chat with the local model has a constraint: it must **not** touch the server unless the person asks. Two choices:
- (default) **on the device only**: in the WebView, the page's `IndexedDB` (the WebView's data store is already shared between the app's windows [code: README]); it does not appear in the history of the other apps.
- optional **"Sync with history"**: publishes the turns with the existing `offline-turns` endpoint (`POST /v1/history/conversations/{cid}/offline-turns`, "saved as they are, never re-run" [code: SPEC §16.9]) already made for the phone's offline chat.
It is a product decision (question 3).

---

## 9. Costs, risks, tests

### 9.1 What is tried in CI (Linux, `cargo test --locked`, `node --test`)

- Pure functions: `recommend(Hardware, Catalog)`, the budget formula, context reduction, catalogue version comparison, with **fixtures** (Mac 8/16/24/32/64 GB, PCs with 8/12/16/24 GiB of VRAM, CPU only, full disk, battery).
- Ed25519 signature verification and rejection of: wrong signature, expired catalogue, older version, URL outside the list, `launch` with disallowed flags, different sha256.
- Downloader against a fake local HTTP server: resume (`Range`), changed ETag, full disk, wrong hash, interruption midway.
- **Gateway** against a fake engine (a small server that answers in SSE): missing token, wrong `Host`, foreign `Origin`, CORS/PNA preflight, streaming, idle, single model, restart after a crash.
- CLI provider (`eri-pi/core`): registration of `eri-local`, effective context, absence of login, loopback URL.
- The manifest: reading by CLI and app, migration, atomic write, lock.
- The entry **tool-calling** test (§4.3) is a data suite (prompt → expected call) run on the owner's Mac, not in CI.

### 9.2 What needs a real machine (Mac/Windows only)

- Metal/Vulkan/CUDA: loading, speed, real memory, `--list-devices`.
- **WKWebView and WebView2**: mixed content, CORS/PNA, streaming (§6.4). It is **the** main risk of Phase 1b.
- Ad-hoc signing of the engine on macOS arm64, execution without quarantine; Defender/SmartScreen on Windows with a downloaded `llama-server.exe`.
- Sleep/wake, battery, almost full disk, metered network.
- The install flow with 8 GB of RAM (real machine or with a simulated limit).
- The desktops' release system exists only manual/tag [code: `desktop-release.yml`: "CI is for producing installers"]: the app's Rust tests are run locally (`cargo test --locked`, README). The new `eri-local-core` crate does **not** depend on Tauri, so its tests run in normal Linux CI.

### 9.3 Installer size and licences

- **Desktop installers:** unchanged (the engine and models are downloaded on request). The data folder grows by 3-30 GB per model.
- Additions to the binary: `hyper`/`axum`, `ed25519-dalek`, `sysinfo`, `windows`: a few MB more [hypothesis]; `ureq` is already there [code].
- **Licences:** the engine is MIT [web]; the seven models are Apache-2.0 [web] and are **not redistributed by us** (the person downloads them from Hugging Face), as for Gemma on Android [code: `docs/legal/licensing-notes.md`, row "Gemma 4 on-device"]. `THIRD_PARTY_NOTICES.md` must be updated (engine, and the model rows). The repo is AGPL-3.0-only [code]: no conflict, because the engine is a separate process and its licence is permissive. **Re-read each model's card before every release**, as is already done for Gemma [code: same note].

### 9.4 Main risks

| Risk | Impact | Mitigation |
|---|---|---|
| WKWebView blocks `fetch` to loopback | Local chat from the web page does not work on macOS | Trial in Phase 0; plan B: single scoped IPC command (question 5) |
| Unsigned binary blocked (Gatekeeper arm64 / Defender) | The engine does not start | Ad-hoc signing after download; no quarantine; documentation; possibly real signing = cost |
| Wrong speed/memory estimates | A model is proposed that does not hold up | Prudent budget, 20% margin, measurement at first trial, "Try" before "Use" |
| Server compromise → malicious executable | Code execution on the computer | **Catalogue signed with an offline key**, public key in the app, allow list of flags/hosts |
| A llama.cpp build regresses | Models that do not start | **Pinned** build in the catalogue, rollback to the previous |
| Other processes on the computer use the gateway | Resource consumption/reading prompts | 256-bit token, `Host`/`Origin`, 127.0.0.1, random port |
| Local context (16-32k) breaks the server's prompts (122k) | Truncated answers | Effective context in manifest/registry, automatic condensation |
| Model quality in Italian not adequate | Disappointment | Entry card with real questions; honest label "small, may make mistakes" on models 1-3 |
| Bandwidth/space costs | Downloads of 20+ GB | Notice beforehand, resume, "Wi-Fi only" |

---

## 10. Phased plan

Working days of one person (or an agent with review), **estimates**, without review waits and without time for releases.

| Phase | Content | Days |
|---|---|---|
| **0. Trials** | On an M3 Mac 24 GB: pinned `llama-server`, models 3-5 (tok/s, prefill, memory, `--list-devices`, KV per 1k tokens, tool-calling with `eri`); ad-hoc signing/quarantine; `fetch` from an https page to loopback in WKWebView; the same on a Windows PC (WebView2, Defender, Vulkan). Result: real numbers for the catalogue and the decision on §6.4. No product code | **3** |
| **1. Core + CLI (route B)** | `eri-local-core` crate (hardware, recommendation, catalogue+signature, downloader, supervisor, gateway), `eri-local` binary, shared manifest, `local_catalog.py` script, `eri-local` provider in the CLI + `eri local …`, CI tests. Docs and licence note | **8** |
| **1b. Desktop** | "Local models" window with strict capability, `__ERI_LOCAL__` injection, row in the selector (web), local chat without tools, local history/sync, state report to SPEC §182 (read-only on the site), it/en strings | **6** |
| **2. Route C** | In the CLI: Brain tools read-only via MCP to the server with a device token; approvals for writing; rules for the reduced tool set | **5** |
| **3. Route A2** | WebSocket channel, `/v1/internal/device-llm` relay, registry `device`, availability/heartbeat, errors, devices UI, integration tests, quotas | **11** |

Total up to 1b: **~17 days**; with C: ~22; with A2: ~33. **Needed from the owner:**

- an evening on the M3 Mac for Phase 0 and a Windows PC for the tests (and the second person, with their Mac, for a real trial);
- the **catalogue signing key** (generated on their computer, the public one goes in the app);
- the decisions of §11;
- no Hugging Face account nor API keys (the files are public [web]);
- the choice on a possible real macOS/Windows signing (costs, §11 question 4).

---

## 11. Open questions (6)

1. **Catalogue signing and key.** *I recommend:* Ed25519 signature with the owner's offline key, two accepted keys, engine **inside** the signed envelope; without this an executable is not downloaded. Alternative (only sha256 from the server) rejected.
2. **When to do A.** *I recommend:* B now, C right after, **A2 only on a concrete need** (using the Mac's model from phone/WhatsApp/cron). A1 never.
3. **Do local chats stay on the computer or sync?** *I recommend:* **only on the computer** by default (consistent with privacy), with a "sync with history" switch for those who want it, reusing `offline-turns`.
4. **Real binary signing (Apple Developer ID, Windows certificate)?** *I recommend:* not now. Ad-hoc signing and no quarantine on the engine; re-evaluate if Phase 0 shows Defender blocks or if the product leaves the home circle. It is a recurring cost and a legal identity, so the owner decides.
5. **If WKWebView blocks `fetch` to loopback, do we accept a single IPC command for the server's pages?** *I recommend:* yes, **only** if the trial makes it unavoidable, with a one-command capability (`local_fetch`), limited to the configured origin and **inference only**; otherwise local chat on macOS's WebView is given up and this is said clearly.
6. **Vulkan or CUDA as standard on Windows NVIDIA?** *I recommend:* **Vulkan** (one archive, no runtime, no driver dependency) and CUDA as an advanced option; final decision after the Phase 0 comparison (if CUDA were much faster, it is proposed in the panel, not imposed).

---

## Appendix. What was verified, and how

**In the code (reading of `main` at `06f57a06`):** `apps/eri-desktop` (`lib.rs`, `config.rs`, `README.md`, capability `setup.json`, `Cargo.toml`, `tauri.conf.json`, `entitlements.plist`, release workflow); `eri-pi/core/src/provider.ts` and `eri-pi/cli/src/{run,store}.ts`; `brain-assist/assist/model_registry.py`; SPEC §73, §93, §115, §182, §200 and §16.9; `docs/design/` (remote CLI, settings IA, iOS/Android parity); `docs/legal/licensing-notes.md`; the Android local catalogue (`LocalModelCatalog.kt`); the plan `_plans/ios-android-parity-20261124.md` (where the on-device model is "n/a on iOS").

**Online on 2026-11-24:** Hugging Face (file list with bytes and `lfs.oid`, revision `sha`, licence and `gated` of the repos listed in §4.4; list of Qwen3.8 and Gemma 4 models; licence and size of Flash-Next); `ggml-org/llama.cpp` (MIT licence of the `LICENSE` file; latest build `b12676`, pre-release of the day, and archive names for macOS/Windows); web searches for MTP in llama.cpp (PR #22673, from the results only), Ollama, Mistral.

**Not verified:** speed, quality in Italian, real memory, KV per token; size of the engine archives; execution of the unsigned binary on macOS/Windows; behaviour of WKWebView/WebView2 on loopback and PNA; macOS GPU memory limit for 24 GB; reachability of the tailnet IP from the server's container; current licences/GGUF of Llama, Phi, Ministral; choice of the crate for the battery; WebSocket schema (A2). All of this is written as **[hypothesis]** and Phase 0 exists to resolve it.
