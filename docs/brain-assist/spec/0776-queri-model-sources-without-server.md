## 776. QuERI model sources: local, own API key, server, and no server needed (2026-11-30, branch `queri-model-sources`)

QuERI (`eri`, `eri-pi/`) was built to talk to the ERI server. The terminal agent is useful on its own, so this section makes it start and work with the server off: the person picks where the model comes from, and the Brain stays what it already is, an optional extra when there is a network and a login. It does not change the ERI server, the ERI Code runner or the apps.

Delivered in four small PRs: (a) sources, selection and `/model` (this one), (b) keys in the system keychain, (c) local endpoint detection and `eri model doctor`, (d) offline mode. Each PR states what it adds; the contract below is the whole.

### 776.1 What Pi already does (verified in Pi 1.3.0's docs and code, not rebuilt)

- Providers `anthropic`, `openai`, `google` (Gemini), `mistral`, `openrouter` are built in, with model catalogs and prices; a provider with a credential (environment variable, `auth.json`, `models.json`) lists its models in `/model`. `--provider` and `--model provider/id[:thinking]` pick one at start.
- A custom OpenAI-compatible endpoint is a provider in `models.json` (`baseUrl`, `api: openai-completions`, `apiKey`, `models[]` with `contextWindow` and `cost`). `apiKey` may be a literal, `$NAME` or `!command`; so may `auth.json`'s `key`.
- `/model` saves `defaultProvider` / `defaultModel` to `settings.json`. Pi computes each answer's cost from the model's `cost` (`usage.cost.total`).
- `/model` is Pi's own command: eri does not shadow it. The three sources are made to appear in it.

### 776.2 What was missing, and what this adds

1. **Three sources, one choice.** `server` (provider `eri`), `local` (provider `local`, or an endpoint of the person's), `api` (the five providers above). The choice is Pi's saved default, so `/model` and `eri model use` are the same setting.
2. **The starting model never depends on the server being up.** The saved choice is used when it can work now (server answered, local configured, key present). Otherwise the first source that can start: server, local model, an endpoint, a provider with a key. A saved server model with the server off starts on the local model and says so in one line, instead of a session that answers «connection error». With no source at all, a headless run exits 4 with a message naming the three ways to add one; an interactive one gets Pi's own prompt.
3. **`eri model`**: `status` (every source, what it needs, never a key), `use server|local|PROVIDER[/MODEL]`, `add-endpoint NAME --base-url URL --model ID [--key-env VAR] [--context N] [--price-in X --price-out Y]`, `rm-endpoint NAME`. `--model local|server` at start name a source; any other `--model` is Pi's.
4. **Cost in the status line** (`eri-cost`): a model with a price shows «≈ $0.0421 this session» (the sum of Pi's per-answer cost); a local or private-network endpoint shows «local · no cost»; an endpoint with no price shows «price unknown», never «free». The ERI server's models show nothing here: its budget segment (SPEC §480) is the authority. No price table lives in eri.
5. **Advisor.** It stays OFF by default and is never called by itself: the consent rules of SPEC §480 are unchanged. Using a direct-API model as the advisor is left to (d) with the offline work, because `planAdvisor` today resets any `advisor.json` that is not on the server.

### 776.3 Rules that do not move

- A key is never written to `eri.json`, `models.json`, `settings.json`, argv, the environment of a child process or a transcript. `add-endpoint --key-env NAME` stores the NAME (`$NAME` in `models.json`), not the value; a value given there is refused. Storing keys in the system keychain is (b).
- An endpoint named like a built-in provider (`anthropic`, `eri`, `local`, …) is refused.
- Personal Brain data stays off by default and never reaches a headless run (SPEC §482); this section does not touch it.
- `eri.json`, `models.json` and `settings.json` writes are atomic (temporary file and rename); `models.json` is 0600.

### 776.4 Not done on purpose

- No model is started by eri and none is downloaded. Local models are the person's own server (llama.cpp, MLX, Ollama, LM Studio).
- No eri-side price table or token counter: prices are Pi's catalog or the person's `--price-in/--price-out`.
- No change to the server, the app or ERI Code.

### 776.5 Tests and what is verified

Unit tests without network (`cli/test/model-sources.test.ts`, `core/test/cost.test.ts`): choice of the starting model in every combination (saved ok, saved dead, nothing saved, nothing at all), `--model local|server`, key presence by variable / `auth.json` / resolver, the settings write, endpoint write and validation, the `eri model` commands and argument parsing, cost labels. Not verified: a real session on a Mac against a real llama.cpp / MLX / Ollama endpoint, and against the real Anthropic, Gemini, Mistral, OpenRouter or OpenAI APIs; the `eri-cost` status line in a live terminal.
