# ADR 0006: `eri` is Pi re-bodied, and ERI Code and the CLI share one ERI layer (`eri-pi/`)

- Status: **accepted** (2026-10-20; plan approved by the owner with all ten
  recommendations)
- Contract: SPEC §93 (the `eri` CLI)
- Note (2026-12-26): the `eri-pi/` directory is now `apps/eri-cli/`; the npm package names are unchanged. Paths below are as decided.

## Context

ERI Code runs Pi (`@earendil-works/pi-coding-agent`, MIT) inside the
`code-sandbox` container, driven over RPC by `code-runner`. The owner wants the
same agent in a terminal: on the Mac, on ERI over ssh, in Termux on the
phone. It must look and behave like ERI Code (QuERI, the activity line, the
approval matrix, the models, memory and skills) and it must **stay** the same
as ERI Code, not drift into a second product.

Three ways to build it were weighed (plan §1): a Pi package only (no product:
the command is still `pi`, the config `~/.pi`), a fork of Pi (two releases a
week to chase by hand), or a thin wrapper around Pi's exported `main()` plus a
package with all the ERI behaviour.

## Decision

1. **The CLI is Pi, not a fork and not a rewrite.** `eri` (npm
   `@enricof64/eri`, `eri-pi/cli`) calls Pi's own `main()` with the ERI layer
   as an inline extension. Pi is a pinned dependency; `eri --version` credits
   it with its licence; `THIRD_PARTY_NOTICES.md` and `CREDITS.md` say so. A
   missing hook in Pi is an upstream PR first, then at most a small pinned
   patch, never a fork.
2. **One ERI layer, `eri-pi/core` (npm `@enricof64/eri-pi`), loaded by both
   the CLI and the runner.** Every ERI behaviour on top of Pi (header, provider,
   policy, activity, prompts, i18n) is written there once, with one test, and
   reaches the terminal and ERI Code together. Terminal-only parts are guarded by
   `ctx.mode === "tui"`, so in the runner's RPC Pi they are no-ops by contract.
   `gate.ts` and the runner prompts move into it in M1 (the first real parity
   step); until then the runner is unchanged.
3. **One Pi pin in the repository.** `pin-check.py` fails when the
   `code-sandbox/tools` lock and the `eri-pi` lock resolve different Pi
   versions (`pi-pin-diverged`); Renovate bumps both in one PR, weekly, after
   three days.
4. **The CLI keeps its own home.** Pi runs with `PI_CODING_AGENT_DIR` set to
   `~/.eri/agent` (or `ERI_CODING_AGENT_DIR`): a person's own `pi` setup is
   never read or changed. Pi's version check and telemetry are off.
5. **Auth (staged).**
   - M0: a pasted bearer token for an OpenAI-compatible endpoint
     (`eri login --token-stdin`), checked against `GET /models` before it is
     stored, in `~/.eri/agent/eri-credentials.json` (0600, directory 0700).
     `ERI_TOKEN` is accepted for CI and is **removed from the environment**
     before Pi starts, because the agent's shell tools inherit it.
   - M1 (decisions 3, 5, 9): Pocket ID device login → a named, revocable
     `sbmcp_` device token (`eri-cli-<user>-<host>`), exchanged by brain-assist
     for short-lived code-egress session tokens; models go through code-egress
     (GPU priority, activity, LiteLLM key never on the client). The OS keychain
     comes first, this file is the fallback (only the file on Termux). A CLI
     token does not approve server requests unless the owner enables it per
     token.
   - Tokens are accepted only in RFC 6750 token68 form, so Pi can never read
     one as `$ENV` or `!command`; they are sent only over https, or plain
     http to loopback and private addresses.

## Consequences

- A feature for ERI Code is a change in `eri-pi/core` plus, where needed, the
  runner's wiring: the PR checklist carries «Parità: CLI ☐ · runner ☐ ·
  app/web ☐».
- The npm package cannot rename Pi's own strings (`piConfig` is read only next
  to a compiled binary): `eri --help` shows Pi's help with `pi` in it, under
  an `eri` section. The bun binaries of M2 carry `piConfig { name: "eri" }`.
- Two artefacts to publish (the layer and the CLI), from one workspace and
  one CI job (`checks.yml` → `test-eri-pi`).
- QuERI's pixels now exist in three copies (web, Android, eri-pi); a test keeps
  them identical until `scripts/gen-queri.py` generates them from one JSON.
