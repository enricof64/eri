# Run the models on your machine (`--with-models`)

*Optional and OFF by default. Design and limits: SPEC §819.*

By default ERI needs an OpenAI-compatible endpoint you provide. With
`--with-models` the installer also runs one on your machine, so you need no
account and no API key:

```
./install.sh --with-models            # detects the hardware, picks the models
./install.sh --with-models --with-voice   # + speech-to-text (faster-whisper, CPU)
```

What it does: detects an NVIDIA GPU (`nvidia-smi` plus the `nvidia` Docker
runtime) and the RAM, picks a tier, checks the free disk space, downloads the
weights from the official repositories into a Docker volume (first start only,
resumable, sha256-checked), and points ERI at the bundled endpoint
(`LLM_MODEL=local-chat`, embeddings `bge-m3`). Nothing is published on a port.

| Tier | Machine | Chat model | Download |
|---|---|---|---|
| `tiny` | no GPU and under 12 GB RAM, or a GPU under 8 GB | Qwen3.5-4B | ~3.7 GB |
| `cpu` | no GPU, 12-27 GB RAM | Qwen3.5-9B | ~6.3 GB |
| `cpu-moe` | no GPU, 28 GB RAM or more | Qwen3.6-35B-A3B (MoE, 3B active) | ~21 GB |
| `8gb` | GPU 8-15 GB | Qwen3.5-9B | ~6.3 GB |
| `16gb` | GPU 16-21 GB | Qwen3.8-27B (IQ3_S) | ~12.7 GB |
| `24gb` | GPU 22-29 GB | Qwen3.8-27B (Q4_K_XL) | ~18.3 GB |
| `32gb` | GPU 30 GB or more | Qwen3.8-27B (Q6_K) | ~22.6 GB |

The models are Apache-2.0 (newest families only: Qwen3.5, 3.6, 3.8); the tools are MIT (llama.cpp, llama-swap, bge-m3, faster-whisper).
Smaller tiers work but follow instructions and use tools less reliably.
The models think by default: ERI's chat uses `local-chat` (thinking off) and
the deep mode uses `local-think`, same weights; switching between them reloads
the model (seconds once the file is in the page cache).

- **NVIDIA GPU**: install the NVIDIA Container Toolkit first (amd64 only).
- **Mac with Apple Silicon**: Docker cannot use the Apple GPU. Run llama.cpp or
  Ollama natively and give its URL as `LLM_BASE_URL` instead (see
  [macOS](macos.md)); do not use `--with-models`.
- **Force a tier**: `--models-tier 16gb`; **CPU anyway**: `--models-no-gpu`.
- **Add a model of the curated list** (`models/catalog.json`): `./install.sh --models-add q36-27b-q4km`.
  A model under a non-permissive licence needs `--accept-licence <id>`.
- **Already have your own endpoint?** Nothing changes: without the flag the
  profile never runs, and the installer refuses `--with-models` rather than
  overwrite your `LLM_BASE_URL`.

**Only the embedder?** `./install.sh --with-embeddings` runs bge-m3 alone (about 1 GB, CPU)
and leaves the chat on your endpoint: [embeddings.md](embeddings.md).

**The embedding model is chosen once.** The bundled `bge-m3` is the model the
index is built with; changing it later means re-embedding every document
([Connectors and models](../guide/connectors-and-models.md)). The first request after a cold start is slow while the
model loads.
