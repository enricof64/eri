## 484. `eri profile` and `--profile`: several servers, people and spaces on one machine (2026-11-24, branch `feat/cli-profiles`, stacked on §483)

Design §5 item 10. A **profile** is one server + one login (so one person) + optionally a work space and a model. It is chosen once per run, and a session
never spans two.

**Files** (all under `~/.eri/agent`, as before): `eri.json` keeps the **default** profile at its top level, exactly as every earlier eri wrote it
(nothing to migrate), `profiles.<name>` the named ones (`server`, `baseUrl`, `model`, `space`, `brainPersonal`, `personalConfirmed`: no secret) and `active`
the one used when nothing says otherwise. The tokens are in the **same credentials file as before, mode 0600**: `token` for the default profile,
`profiles.<name>` for the others. Moving a profile to **another server** drops what was granted for the old one (the personal switch of §482, the one-time
confirmation of §483, the space).

**Choosing.** `--profile NAME`, else `ERI_PROFILE`, else `active`, else the default. Names: `[a-z0-9][a-z0-9_-]{0,31}`, `default` reserved. An unknown
profile stops the run (`eri login --profile NAME` is what creates one when it signs in, `eri profile add NAME [--server URL] [--space ID] [--model M]`
what prepares one first). `ERI_TOKEN` and `ERI_SERVER` still win over the profile, as they always did.

**No mixing.** A named profile keeps its sessions in its own folder (`sessions-<name>`, passed as Pi's `--session-dir` unless the person set
`ERI_CODING_AGENT_SESSION_DIR` or `--session-dir`), so `-c` and `--resume` of one profile never offer or continue another's session; the default profile's
folder is unchanged. A profile is one token and one space, so the Brain tools (§482), the shell commands (§483) and the model relay of a run all speak to
the same server as the same person in the same space.

**Commands.** `eri profile list` (`*` marks the active; server host, space, «logged in», never a token), `add`, `use NAME` (sets `active`), `rm NAME`
(refuses while it holds a token unless `--yes`: `eri logout --profile NAME` revokes it on the server first; the default is never removed, `eri logout`
clears it). In the TUI the status line shows `profile: NAME` for a named profile (nothing for the default).

**Tests** (`eri-pi/cli/test/profile.test.ts`): an earlier eri's files keep working, profiles are separate in config and credentials (0600, no token in
`eri.json`), a logout of one leaves the other, the server move drops grants, `active` and a vanished `active`, the command's every verdict, and `run()` with a
stub engine: `--profile`/`ERI_PROFILE`/`active` pick the profile and the session folder, an unknown profile never starts Pi. **Not verified:** two real
servers; the TUI status segment on a real terminal; the mirror's per-machine state (`sync`, `machineName`) is still one per agent folder, shared by profiles
(session ids are unique, so nothing collides, but `eri sync pause` is machine-wide).
