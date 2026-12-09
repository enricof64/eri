# eri-capture

Records the coding sessions of **any coding CLI** (Claude Code, Codex CLI, Pi, QuERI, ERI Code, or
anything that can run a command) into the Second Brain, and restores the context at the start of the
next session. Design and contract: SPEC §810. Standard library only; Python 3.9+.

```
bin/eri-capture hook {claude|codex|pi}     what the CLIs call (payload on stdin)
bin/eri-capture ingest --client X --transcript FILE|-     any other CLI
bin/eri-capture context --cwd DIR          the recalled context, for a CLI with a SessionStart of its own
bin/eri-capture resume [--to print|file|claude|codex|pi]   carry the latest session to another CLI
bin/eri-capture doctor | flush | configure | install | uninstall
```

## Setup

Short version: `./install.sh --url URL --token-file FILE` (see `docs/install/code-session-capture.md`). Step by step:

1. Mint a **capture** token (only reaches `/v1/capture/*`, revocable, listed with the other tokens):
   `POST /v1/mcp-tokens/ {"name": "capture-laptop", "capabilities": ["code.capture"], "expires_days": 365}`.
   Save it in a file readable only by you.
2. `bin/eri-capture configure --url https://<your server> --token-file ~/.config/eri/capture-token`
   (or `ERI_CAPTURE_URL`, `ERI_CAPTURE_TOKEN_FILE`). The spool lives in `ERI_CAPTURE_HOME`
   (default `~/.local/state/eri-capture`; on a host where the home is RAM, set a persistent path).
3. `bin/eri-capture install --client claude --target ~/.claude/settings.json` shows a diff, makes a
   `.bak-<time>` copy and asks before writing. Same for `--client codex --target ~/.codex/hooks.json`
   (then trust the hooks once with `/hooks`) and `--client pi --target ~/.pi/agent/extensions/eri-capture.ts`.
4. `bin/eri-capture doctor` must be green.

## Resuming a session in another CLI

`eri-capture resume` asks the server for a **resume pack** of the latest session of this project (or `--session ID`):
the goal, a summary, decisions, next steps, files touched and the last turns, as fenced background data (SPEC §810.11).
`--to print` writes it to the terminal, `--to file` to a private file, and `--to claude|codex|pi` starts that CLI with one
short first message that names the file, so the pack never appears on a command line. The destination asks for its own
approvals; nothing is replayed.

## Privacy

Secrets and personal data are redacted before anything touches the disk; `.eri/no-capture` or `.nobrain`
in a project (or any parent), or `ERI_CAPTURE=off`, switches capture off; paths outside the project are
recorded as `<outside>`; tool output is never recorded. Hooks only append to a local spool (<200 ms)
and a detached child sends it; a dead server loses nothing (20 MB / 7 days).

Tests: `cd integrations/eri-capture && python3 -m pytest tests -q`.
