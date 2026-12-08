# Record your coding sessions (Claude Code, Codex, Pi, QuERI, ERI Code)

ERI can remember what you did in your coding sessions and hand it back at the start of the next one:
a short summary, the decisions, and lessons worth keeping. It works for any coding CLI. The design is
[SPEC §810](../brain-assist/spec/0810-native-coding-session-capture.md).

| Client | How it is switched on |
|---|---|
| **QuERI** and **ERI Code** | On by default. Nothing to install. |
| **Claude Code**, **Codex CLI**, **Pi** | One command, below. |
| Any other CLI | `eri-capture ingest --client <name> --transcript FILE` at the end of a session. |

## Install for Claude Code, Codex or Pi (about two minutes)

1. **Mint a capture token.** In the ERI dashboard, Settings, Tokens: a token with the single capability
   `code.capture` (it can only write and read capture data, nothing else, and you can revoke it). Or with the API:
   `POST /v1/mcp-tokens/ {"name": "capture-laptop", "capabilities": ["code.capture"], "expires_days": 365}`.
   Save the token in a file only you can read, for example `~/.config/eri/capture-token`.
2. **Run the installer** from `integrations/eri-capture/` of this repository:

   ```bash
   ./install.sh --url https://YOUR-ERI-SERVER --token-file ~/.config/eri/capture-token
   ```

   It finds the CLIs you have, shows exactly what it will add to each one's hook file (a backup is made first)
   and asks before writing. For Codex, trust the new hooks once with `/hooks`.
3. **Check:** the last line of the installer is `eri-capture doctor`; it must say `status: ok`.

Start a new session in any project. The next session in the same project begins with the recalled context.

## What is recorded, and what never is

- Prompts, the assistant's last message of each turn, the names of the files you edited and the commands run,
  inside the project only. Tool output is never recorded.
- Secrets and personal data (keys, tokens, `.env` lines, emails, phone numbers, private addresses) are removed
  **on your machine before anything is written or sent**.
- Hooks only append to a small local file and exit; a dead server loses nothing (kept 7 days, 20 MB).
- The summary is written by a local model; a cloud model is never used unless you allow it.

## Switch it off

- One project: create an empty `.eri/no-capture` (or `.nobrain`) file in it.
- One shell or machine: `ERI_CAPTURE=off`.
- Remove the hooks: `./install.sh --uninstall`.
- Server side, for QuERI and ERI Code: `CODE_CLI_CAPTURE=0`.
