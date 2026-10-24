# CLAUDE.md

The instructions for coding agents in this repository live in `AGENTS.md`, so
that Claude Code, Codex, Cursor and the others all read the same file. Claude
Code imports it here:

@AGENTS.md

Task-oriented guides: `docs/dev/README.md`.

## Personal data

Never put real personal data in this repository — code, tests, fixtures,
docs, commit messages or PR text. Use invented values (Alice/Bob, Acme Care,
`example.com`, `+1 555 0100`, `+33 6 39 98 xx xx`, `192.0.2.x`); the real data
stays on the server. A `privacy-guard` hook checks every commit and push and
denies `--no-verify`: if it blocks you, fix the data or ask the owner. Details:
the "Personal data" section of `AGENTS.md` and `docs/dev/privacy-guard.md`.
