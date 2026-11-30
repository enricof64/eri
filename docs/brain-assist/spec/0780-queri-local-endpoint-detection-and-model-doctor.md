## 780. QuERI: local endpoint detection and `eri model doctor` (2026-11-30, branch `queri-model-doctor`)

Part (c) of QuERI without the ERI server (model sources: §776). A local model is only useful to an agent if it is reachable, has enough context and makes tool calls; the three commonest ways it silently is not are a small default context (the server truncates eri's ~14k-token prompt and tool schemas without an error), a server started without tool support, and a port nobody remembered. This section finds the server by itself and checks the three things.

### 780.1 Contract

- **Detection** (`eri login --local` with no `--base-url`, and `eri model doctor`): the endpoints answering OpenAI's `GET /v1/models` on `127.0.0.1` ports 8080 (llama-server, `mlx_lm.server`), 11434 (Ollama), 1234 (LM Studio), 8000 (vLLM), probed in parallel with a 500 ms timeout, each answer read strictly (a web server that is not a model server is not offered). The kind is read from the server, not from the port: llama.cpp `/props`, Ollama `/api/version`, LM Studio `/api/v0/models`, vLLM `/version`. `eri login --local` lists the models found and asks which on a terminal (Enter = the first; a script gets the first). An address given with `--base-url` or `ERI_LOCAL_URL` is used as before, with no scan. Another machine of the network is addressed explicitly (`--base-url`); eri does not scan the network.
- **Context, as the server runs the model**: llama.cpp `n_ctx` from `/props` (the `-c` it was started with), Ollama the Modelfile's `num_ctx` or else its default 4096 (flagged: the model's trained length is not what the server uses), LM Studio the loaded context, vLLM `max_model_len`; a server that does not say gives «unknown», never a guess. `eri login --local` saves the figure as the model's `contextWindow` in Pi's `models.json` (Pi sizes compaction on it) and says at once when it is under 16384.
- **`eri model doctor [--base-url URL] [--model ID] [--no-tools]`**: reachable and the models it lists; the model is one of them; context (at least 32768 comfortable, 16384-32767 a warning, under 16384 a problem); tool calling. Each problem prints the fix in that engine's words (llama-server `-c` and `--jinja`; Ollama `OLLAMA_CONTEXT_LENGTH` or `num_ctx`; LM Studio context length; vLLM `--max-model-len`, `--enable-auto-tool-choice`; an old `mlx_lm.server`). Exit 0 = fit, 1 = something to fix. Nothing running prints how to start each engine.
- **Tool-calling probe**: one non-streaming chat request with one `ping` tool, `temperature` 0, `max_tokens` 512; fit means a structured `tool_calls[0]` named `ping` with JSON arguments. Told apart: it answers in words, the call comes out as text (`<tool_call>…`: the server's template is not parsed), the server refuses (HTTP, with its message), bad arguments, unreachable. This is the only step that makes the model generate (a few tokens); `--no-tools` skips it. It sends no personal data: the prompt is fixed.
- No key and no ERI server are involved; the request carries the dummy bearer a local server ignores.

### 780.2 Not done on purpose

- No model is started or downloaded; no scan beyond localhost and no listening port is opened.
- No benchmark of speed (the probe's duration is printed, not judged).
- `eri model doctor` does not change any setting; fixing is a server-side action the person takes.

### 780.3 Tests and what is verified

Unit tests with a routing fake `fetch` (no network, no model; `cli/test/local-probe.test.ts`): detection of every kind and of look-alikes, strict model-list parsing, context per engine including Ollama's default, the probe's outcomes (ok, words, text, refusal, gone, bad arguments), the report text and the exit code, `--no-tools` makes no generation request, `eri login --local` detection, picker, saved `contextWindow`, small-context warning, and no scan when an address is given. Not verified: a real llama.cpp, MLX (`mlx_lm.server`), Ollama, LM Studio or vLLM; the exact `/props` and `/api/show` fields of every release (the code tolerates a missing field as «unknown»); Qwen 3.8 quantized on the 24 GB Mac.
