## 590. Local model in the desktop app: research phase (2026-11-26, branch `docs/desktop-local-model`)

Research only, no product change. The desktop apps (`apps/eri-desktop`, §289) are Tauri shells around the pages the ERI server serves; this section records the decision on how a local language model could run inside them and what was measured. The full working note with every table is outside the repository (`_plans/modello-locale-desktop-20261126.md`).

### 590.1 Runtime decision
`llama.cpp` `llama-server` (MIT, Metal on macOS, Vulkan or CUDA on Windows and Linux) as a Tauri sidecar on a loopback port, OpenAI-compatible API with `--jinja` tool-calling, GGUF models (the same format and quants as llama-swap on the server). Ollama is only an optional "use the one you have" path, never a requirement. MLX is macOS-only, needs a Python or Swift runtime and was not measured; it stays a later candidate.

### 590.2 Measurements (MacBook M3 base, 24 GB, llama.cpp b12751, flash-attention on, quiet machine)

| Model | Quant | Download | Prefill pp512 | Generation |
|---|---|---|---|---|
| Qwen3.5-4B | Q4_K_M | 2.7 GB | 281 tok/s | 22.4 tok/s |
| Gemma 4 E4B | QAT q4_0 | 5.2 GB | 476 tok/s | 23.5 tok/s |
| Gemma 4 12B | QAT q4_0 | 7.0 GB | 106 tok/s | 9.8 tok/s |
| Gemma 4 26B-A4B | UD-IQ3_S | 11.3 GB | 295 tok/s | 23.2 tok/s |
| Qwen3.6-35B-A3B | UD-IQ3_S | 13.7 GB | 308 tok/s | 25.6 tok/s |

On a 100 GB/s chip memory bandwidth decides: mixture-of-experts models with 3 to 4 B active parameters generate as fast as a 4B model, the dense 12B does not pay off. Metal allows about 18.6 GB of working set on 24 GB, so models above roughly 14 GB do not fit. A 6k-token prompt costs about 15 s (E4B) to 25 s (35B-A3B) of prefill. With Xcode and simulators running, the same models were two to three times slower and the Mac was swapping: memory shared with the user's work is the real limit.

### 590.3 Tiers proposed
Light: Gemma 4 E4B (16 GB Mac, default). Balanced: Gemma 4 12B (16 GB, faster chips). Strong: Gemma 4 26B-A4B or Qwen3.6-35B-A3B IQ3_S (24 GB). Ultra-light: Qwen3.5-4B (8 GB). Licences are Apache-2.0 on the model cards and are re-checked before shipping; models under restrictive licences are not offered.

### 590.4 Integration design
- The sidecar and the model are downloaded at run time into the app data directory (resume, sha256, progress); the runtime download avoids Gatekeeper quarantine while the app is ad-hoc signed, and a future Developer ID signs the sidecar too.
- Random loopback port and per-session API key; the remote https page never calls the local server directly (mixed content, CORS, Private Network Access): a Rust bridge streams chat through Tauri channels.
- Lazy start, stop after an idle period, refuse or downgrade the tier under memory pressure, never two models at once.
- Server ERI stays the default; local is used offline, for chats marked private and for light actions, with an offer to retry on the server. No telemetry; the only outbound traffic is the model download.
- The model catalog (URLs, hashes, minimum RAM, context) is served by the ERI server, not built into the app.

### 590.5 Phases
F1 sidecar, download and streaming bridge on macOS (1.5 to 2 weeks); F2 client UI, private chats, offline fallback, catalog (1 week); F3 local tool-calling towards the Brain and document summaries (1 to 2 weeks); F4 Windows and Linux (1 to 1.5 weeks); F5 repeat the benchmarks on a free Mac and on Pro/Max chips, evaluate MLX (3 to 5 days).
