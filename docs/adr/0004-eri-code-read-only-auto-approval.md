# ADR 0004: ERI Code approves provably read-only commands by itself, and gets permission modes

- Status: **accepted, implemented** (proposed 2026-10-15): read-only command classifiers in `code-runner/code_runner/asklist.py` and the permission modes `ask|auto|plan|bypass` of the sessions API
- Contract: SPEC §25.17 (permission modes), §27.8 (read-only commands, protected reads)

## Context

In a `server` session (§27) every `host_exec` asked for a phone approval, also pure reads such as
`grep -niE … Caddyfile`, `ls -1 …` or `find …`. One read-only investigation took six taps. The owner
asked whether simple greps really need an approval. He also asked to switch the mode from the chat
during a session, as with Claude Code's Shift+Tab.

The host tools run as root on the Unraid host, and a prompt-injected model is the threat we design for.
Whatever an approval-free command prints goes into the conversation store, to the phone, and to the
model's provider when the model is a paid API.

## Decision

1. **A conservative classifier, written for the purpose** (`code_runner/readonly.py`): a strict
   tokenizer of a small POSIX-shell subset, an allowlist of programs, and per-program checks of
   writing or executing options. Anything outside the model, including anything unparseable, is "not
   read-only", which means *ask*, never *refuse*. We do not use bashlex: it is GPL, and it accepts much
   more grammar than we want to reason about.
2. **On the host the bar is higher than in the sandbox**:
   - the `host_read` secrets denylist applies to every word of the command;
   - no content reads through globs, `..`, or sandbox-writable trees (planted symlinks);
   - recursive searches get the denylist appended as exclusions;
   - walks of a whole pool ask;
   - `git` is never auto-approved, because repository config runs commands;
   - `docker inspect` only with a format that cannot print the environment;
   - no `curl`.
3. **Defence in depth in code-hostd**: an `auto:` approval id is re-classified by the broker, and
   it never lifts the read denylist.
4. **Permission modes on their own axis** (`ask`, `auto`, `plan`, `bypass`), next to the workflow
   `session_mode`, switchable both ways by the person only. Each change is recorded in the timeline.
   Auto never relaxes host writes. Bypass is opt-in for the operator and never offered with host tools,
   on direct folders or in work spaces.
5. **Protected reads by approval**: a denylisted `host_read` asks instead of failing. The approval card
   never shows the content.

## Consequences

- Read-only server investigations need no tap. Each such command is still visible in the timeline as
  «auto (sola lettura)» and in `docker logs code-hostd`.
- The classifier is a security boundary for approval-free root reads. Changes to it need a row in the
  `tests/test_readonly.py` tables, both the commands that must pass and the ones that must still ask.
- Known, accepted leaks: `ps aux` shows command lines, and `docker logs` shows what applications log.
  The denylist is a heuristic (§27.3).
- A false "not read-only" costs one tap; we chose that over a false "read-only".
