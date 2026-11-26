## 625. QuERI without an ERI server: a local model, and `-p` on an idle pipe (2026-11-26, branch `feat/queri-local-model`)

`eri` needed an ERI login for anything but `--provider/--model` per run. A person on a plane, or without the VPN, can now point it at a model of their own.

### 625.1 Contract

- `eri login --local [--base-url URL] [--model ID]` (plus the existing flag that skips verification): default URL `http://127.0.0.1:8080/v1` (llama.cpp; Ollama `:11434/v1`, LM Studio `:1234/v1`). Verifies with `GET {base}/models` (no token; a dummy bearer `local` is sent), picks the first model unless `--model`, writes provider `local` into the agent dir's `models.json` (api `openai-completions`, dummy key; the person's other entries kept, file 0600) and `local: {baseUrl, model}` into `eri.json` (per profile).
- A run with no ERI endpoint and a `local` entry starts with `--provider local --model <m>` (unless the person's Pi settings choose a default provider or they pass `--provider/--model/-c/-r`). With nothing configured the old behaviour is unchanged: `-p` exits 4 with «run `eri login`». An ERI login wins over `local`.
- No ERI server means: no Brain, advisor, spend line, mirror, remote control. The approval policy is unchanged. `eri doctor` shows `✓ local: <model> at <url>` and does not fail for the missing server.
- `eri -p "prompt"` (or `@file`) with a stdin that is a pipe: wait 3 s (`ERI_STDIN_WAIT_MS`) for the first byte or the end. Nothing: continue without stdin and say so (stderr). Data: Pi reads it all as before. Pipe already closed and empty: no wait.

### 625.2 Tests and what is verified

`cli/test/local.e2e.test.ts` (built CLI, fake OpenAI endpoint). Real check: llama-swap `qwen38-27b` through `eri login --local` then `eri -p` with an open silent pipe.
