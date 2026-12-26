# ERI CLI (`eri`)

`eri` brings ERI Code to your terminal. It is [Pi](https://github.com/earendil-works/pi) (MIT) with
the ERI layer on top: QuERI, ERI's models, the approval policy of ERI Code, and the activity line.
QuERI is the duck in its header. The same engine and rules as ERI Code in the app. Pi stays an unmodified dependency and
is credited by `eri about` (`eri --help` itself speaks only of `eri`, by design: SPEC §481). Full README: [`apps/eri-cli/cli/README.md`](../../../apps/eri-cli/cli/README.md).

## What you need

- Node.js 22.19 or newer (`engines` in `apps/eri-cli/cli/package.json`). It also runs on Termux.
- A model, from any of three sources (see «Where the model comes from»): an ERI server and a way to sign in (a
  provider button, see [OIDC](oidc.md), a pairing code, or a token from the dashboard "Link the app"), or a model
  on your own computer, or your own API key. The server is optional.

## Install

The package is `@enricof64/eri`, version 0.5.0 (`apps/eri-cli/cli/package.json`). The README installs it from a
tarball served by your ERI server, or from a file you have downloaded:

    npm install -g https://<your-server>/app/eri/enricof64-eri-0.5.0.tgz
    npm install -g ./enricof64-eri-0.5.0.tgz

The package is not published on the public npm registry yet: install the tarball.

## Setup and basic use

1. Sign in: `eri login https://<your-server>`. If the server has a provider, `eri` offers «Accedi con <provider>»
   first. `--provider <id>` picks one; `--no-provider` goes straight to pasting the "Link the app" QR text or code.
2. Start it: `eri` (interactive), or `eri -p "…"` to print one answer.
3. Keep it current: `eri update` installs the latest release of your ERI server.
4. Sign out: `eri logout` revokes the token on the server, then forgets it locally.

To get a pairing code, open the dashboard's "Link the app" page.

Signing in from inside a session with `/login` instead of `eri login` on the command line offers ERI's own
sign-in (Pocket ID or the server's provider, else pasting a token), not Pi's AI-model providers — and works
even before a first `eri login` (internal ticket #48).

## Where the model comes from (works without the ERI server)

`eri` starts and works with the ERI server off. There are three sources; `/model` in a session lists every one that is set up, and
`eri model` sets them from the shell (SPEC §776).

1. **A model on your computer** (llama.cpp, MLX, Ollama, LM Studio, vLLM: any OpenAI-compatible endpoint on localhost or your network):
   `eri login --local --base-url http://127.0.0.1:8080/v1 --model NAME`, or for several: `eri model add-endpoint mine --base-url URL --model ID [--context 32768]`.
2. **Your own API key** at OpenRouter, Anthropic (Claude), Google Gemini, Mistral or OpenAI: set the provider's variable
   (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `MISTRAL_API_KEY`, `OPENAI_API_KEY`) or `/login PROVIDER` in a session, then `/model`.
   The key never goes into `eri.json`, `models.json`, the command line or a transcript.
3. **The ERI server's models**, only when there is a network and you are signed in (`eri login SERVER`).

- `eri model` shows every source and what it still needs; `eri model use server|local|PROVIDER[/MODEL]` makes one the starting model; `/model` in a session does the same.
- `eri --model local` / `eri --model server` start on that source; `eri --model anthropic/MODEL` is the engine's own syntax.
- If the model you chose last cannot work now (server off, key gone), `eri` starts with the first source that can (server, local model, your endpoint, a key) and says so in one line. With none, `eri -p` stops with exit 4 and names the three ways to add one.
- Cost: with a priced API model the status line shows «≈ $0.0421 this session»; a local model shows «local · no cost»; an endpoint with no price shows «price unknown» (give it one with `--price-in` and `--price-out`, USD per million tokens). The ERI server's models keep their budget segment.
- The advisor stays off until you turn it on and is never consulted on its own.
- The Brain stays optional: it needs the network and a login, and the model source does not matter for it.

## How to test

Run `eri --help` for the options. Then run `eri -p "ciao"`: you should get one answer from your server.

## Terminal sessions in ERI Chat/Code (read-only)

Off until you run `eri sync enable` on that machine, and only when the server sets `CODE_CLI_SYNC=1`: then `eri` copies its sessions to your server after each turn, so you see them in the dashboard's
ERI Code list (a «Terminal» card, read-only). Known secrets are masked on your machine before sending (environment variables, `.env`
files, tokens, keys, git-ignored files): a heuristic, not a guarantee. Only sessions on ERI's models are copied, and not sessions that
existed before it was turned on.

- `eri sync status` · `eri sync pause|resume` · `eri sync disable|enable` (add `--here` for this folder only: it creates `.eri/no-sync`).
- `eri sync purge` deletes every session uploaded with this login from the server (after a re-login under another name the old ones stay: delete them from the dashboard).
- `eri doctor` checks versions, server, token and the mirror (exit 1 on a problem).

## Writing to a terminal session from the web (read-only, off by default)

When the server also sets `CODE_CLI_REMOTE=1`, you can type one message to an `eri` session that is open on your machine, from ERI Code in the browser
(signed in with your identity provider; not from the phone yet). It is **read-only**: the message starts a turn that can read the project and answer, and nothing
else (no command, no edit, no approval from remote), whatever mode the terminal is in. It is off until you run `eri remote enable` in that terminal and type «yes».

- `eri remote enable|disable|status`. The connection is outbound to your own server: no port is opened on your machine.
- In the session's page in ERI Code: the composer appears only while that session is open and connected; «Revoke this machine» switches it off at once.
- Not verified yet against a real terminal session; see SPEC §580.
- `ERI_NO_SYNC=1` turns it off. With `ERI_TOKEN` in the environment (CI) it is off, unless `eri sync enable --ci`.

## API models and budgets

The CLI can use the API (paid) models you have in ERI Brain, through your server: the provider key never leaves the server. Their cost is
counted in the same monthly budgets as ERI Chat and ERI Code (including your share of a key someone shared with you): when a budget is
used up the call is refused with a «budget used up» message. A call that ends without a usage figure (a cut stream, a timeout) is counted
as an estimate, on the high side.

## Your own API keys (system keychain)

For OpenRouter, Anthropic (Claude), Google Gemini, Mistral and OpenAI, store the key with `eri key set PROVIDER` (`openrouter`, `anthropic`,
`google`, `mistral`, `openai`): the key is typed without echo (or read from stdin with `--stdin`), never as an argument.

- macOS: the login Keychain. Linux: the Secret Service (GNOME Keyring, KWallet) when the session has one. Otherwise (Termux, Windows, a Linux without a keyring) a file with mode 0600 in the agent folder: `eri` says so.
- Pi reads the key from the store when it needs it; it is not put in an environment variable, in `eri.json` or in `models.json`, and a transcript never has it.
- `eri key status` shows which providers have a key and where, never the key; `eri key rm PROVIDER` forgets it; `eri doctor` flags a key that vanished.
- There is no command that shows a key, and the policy refuses the model's own `security find-generic-password` / `secret-tool lookup`. Do not use Pi's `--api-key` flag: it puts the key in the command line.
- Then choose the model with `/model`.

## Is my local model fit? (`eri model doctor`)

`eri login --local` with no address looks for the model server running on this computer (llama.cpp, MLX `mlx_lm.server`, Ollama, LM Studio, vLLM on
ports 8080, 11434, 1234, 8000), lists its models and saves the context it really has. `eri model doctor` checks the three things an agent needs and says what to change in the server:

- reachable, and the model is one the server lists;
- **context**: eri's prompt and tools take about 14000 tokens before your first question. At least 32768 is comfortable; under 16384 the server cuts the prompt without an error (Ollama, for one, runs 4096 unless told: `OLLAMA_CONTEXT_LENGTH=32768`; llama-server needs `-c 32768`);
- **tool calling**: the model must answer a tiny request with a structured tool call (llama-server needs `--jinja`). This is the one step that makes the model generate a few tokens; `--no-tools` skips it.

Exit 0 = fit, 1 = something to fix. `eri model doctor --base-url http://192.0.2.20:8080/v1` checks a server on another machine of your network.

## Without the ERI server (offline)

`eri` starts and works with the server off or out of reach. With a local model, an endpoint of yours or an API key set up, it does not wait for the server
(1.5 s at most; `ERI_OFFLINE=1` or `--offline` asks it nothing), and while it does not answer the Brain, the session mirror, remote control and the update
notice stay off with no error. `eri doctor` treats «not connected to ERI» as information when another source is ready.

The advisor works without the server too, and stays **off** until you turn it on:

1. `eri key set anthropic` (or another provider), then in a session `/advisor on anthropic/MODEL`, with a model id from `/model`.
2. The executor may then ask it for a second opinion; the first time in a session it asks you (every consultation is paid at your provider and sends the session's context out of this computer). It never consults by itself while it is off.
3. `ERI_NO_ADVISOR=1` removes it.

## Limits

- On macOS, «Local Network» privacy can block `node` (`EHOSTUNREACH` to a LAN server). In System Settings →
  Privacy & Security → Local Network, switch your terminal app off and on, then quit it with Cmd+Q and reopen it.
- The sign-in options depend on what the server offers (`GET /v1/auth/providers`).
- The server-side settings are on the [OIDC](oidc.md) page. This page does not cover client-side variables.
