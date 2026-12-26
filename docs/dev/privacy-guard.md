# privacy-guard: no personal data in a repository

A machine that runs a personal assistant is full of real data — contacts,
messages, calendars, the customers of the services it hosts. A coding agent
that needs "an example" reaches for whatever is at hand, and it has already
happened that a contact's birthday and the ID of a real WhatsApp group ended up
in a test. `privacy-guard` is the gate that stops that before a commit is
made, before it is pushed, and again in CI.

It is a **machine-wide tool**, not part of one project: it is installed once,
outside every repository, and covers every repository on the machine through
global git hooks and the coding-agent hooks. This repository ships the generic
engine (`scripts/privacy-guard/`), its tests and its own
[`.privacy-guard.json`](../../.privacy-guard.json); nothing personal.

The rules for writing code are in [`AGENTS.md` → Personal data](../../AGENTS.md#personal-data).

## Where it runs

| Where | When | What it scans | Personal blocklist |
|---|---|---|---|
| global git hooks (`git config --global core.hooksPath`) | `pre-commit`, `commit-msg`, `pre-push`, in **every** repository | the index; the message; every commit being pushed | yes |
| Claude Code / Codex `PreToolUse` hook, Pi `tool_call` extension | before a shell `git commit` / `git push`, in any folder | the same; denies `--no-verify`, `-n`, `core.hooksPath`, `PRIVACY_GUARD_*=` | yes |
| ERI Code runner (`code-runner`) | before every push and draft PR | commits not on any remote, the PR title and body | yes (read-only mount) |
| CI (`.github/workflows/privacy.yml`) | every pull request and push | every commit of the range | **no** — gitleaks + generic rules only |

The global hooks still run each repository's own `.git/hooks/<name>` after
theirs. A repository with a **local** `core.hooksPath` overrides the global one
and is not covered: list them with `privacy-guard repos`.

The runner cannot rely on git hooks: it runs git with `core.hooksPath=/dev/null`
on purpose (#380 — a hook in a sandbox-writable repository is code chosen by the
sandbox), so it calls the engine itself (`code_runner/privacy.py`).

## Three layers

1. **gitleaks** (secrets), when the binary is available. Mandatory in CI
   (`--require-gitleaks`); locally it is skipped with a note if missing.
2. **Generic public rules**, the same for everyone:

   | rule | fires on | does not fire on |
   |---|---|---|
   | `private-ip` | an RFC 1918 / CGNAT (100.64/10) host address | CIDR ranges (`10.0.0.0/8` in an SSRF block list), `.0`/`.255`, `192.168.0.1`, RFC 5737 addresses |
   | `email` | a real-looking address | `example.*`, `*.example`, `*.test`, `*.invalid`, `*.local`, noreply, `user:token@host` URLs |
   | `phone` | international numbers, FR `0X XX XX XX XX`, IT mobiles | anything with `555`, `123456`, the FR fiction range `06 39 98`, `+39 000`, the UK `07700 900` range |
   | `whatsapp-jid` | `<10+ digits>@g.us`, `@s.whatsapp.net`, `@lid` | the same fake digit patterns |
   | `coordinates` | a lat,lon pair or `"lat": …` with ≥ 4 significant decimals | vectors of floats, values below 1, `45.5000` |
   | `host-path` | `/mnt/user/…`, `/mnt/cache/…`, `/boot/config/…` beyond the generic Unraid profile | share roots, `appdata/…`, `system`, `domains`, `isos`, `projects/<name>`, stock `/boot/config` paths | <!-- privacy-guard: allow -->
   | `birthdate` | a date next to a birthday word (*birthday, born, compleanno, nato/a, née, …*) and a name | Alice & co., `1970-01-01`, future dates, fractions |

3. **The personal blocklist**: the owner's real values as **salted
   fingerprints**, built on the machine from local sources (below). Only on the
   machine — never in CI.

A finding prints `file:line` and the rule or `fingerprint:<category>` —
**never the matched value**.

### Allowing a generic rule

- on one line: put `privacy-guard: allow` in a comment on that line;
- for a path: an entry in the repository's `.privacy-guard.json` (`rules`,
  `paths` as fnmatch globs, `reason`). CI and the runner read it **as committed
  at the base** of the change, so a PR cannot widen it for itself.

`.privacy-guard.json` accepts only `allow`, `skip_paths` and `_comment`; any
other key is refused. It relaxes generic rules for paths and **never** holds
personal values or fingerprints. A `fingerprint:*` finding cannot be allowed
from a repository at all: the value is on the owner's list because it is real.
Remove it.

## The blocklist: fingerprints, not values

`build_fingerprints.py` reads the sources and writes only
`sha256(salt ‖ kind ‖ value)` truncated to 64 bits, one per line with a
category:

- **words**: the entry's normalised word sequence (accents stripped, case
  folded; up to 6 words). A name, an e-mail, a domain, an IP and a street
  address are all word sequences, so the engine hashes every 1…6-gram of each
  added line and looks them up. A subdomain of a listed domain matches too.
- **phones**: the last 9 digits **and** the whole normalised number (digits
  only, international `00` dropped), whatever the spelling (`+39 347…`,
  `0039…`, dashes, a JID that embeds the number).
- **one word is not enough** for names, nicknames, addresses, companies,
  calendar titles and customers: a value of these categories is stored only
  with at least two words ("Luca" alone, or a pet's name, would block every
  unrelated use). A hand-curated list may still list single words on purpose.

### Noise: common words, initials, false positives

A source copies whatever its database holds, and some of it is not personal:
a contact saved as two initials, `Apple Inc` from a calendar's `PRODID`, a
holiday, a shop chain, an appliance. On a list such values block ordinary text
and random letter runs in minified files. Three filters keep them out:

1. **Length** (every source value): fewer than 3 letters/digits in all, or —
   for names, nicknames, companies, calendar titles and customers — fewer than
   two words of 2+ characters (`E F`, `Marco R`: an initial is not a name).
2. **Common words** (`--stopwords FILE`, `--common-words FILE`): a company,
   calendar or customer value made only of stopwords, common words and numbers
   is dropped (`Apple Inc`, `Easter Monday 2026`); a contact or nickname only
   when it is made of stopwords alone — first names are common words too, so
   contacts are not judged by frequency. Never applied to an address, an
   e-mail or a value with a run of 5+ digits. A word that is a one-word value
   of the owner's manual list is never common.
   The lists come from `common_words.py`: stopwords from a
   [stopwords-iso](https://github.com/stopwords-iso/stopwords-iso) style JSON,
   and the words present in at least N distinct files of **public** texts (a
   code repository's tracked files, package documentation, public
   administration documents). Only public texts: a word common there can no
   longer protect anything.
3. **The ignore list** (`--ignore FILE`, the manual format): values the owner
   saw as false positives. It drops their keys from every source **and** from
   the parts kept from earlier runs. It lives next to the fingerprints, mode
   600 — never in a repository, so an agent cannot widen it.

The hand-curated source (`--manual`, `--tsv`, a plugin whose name ends in
`manual`) is the owner's choice: only the ignore list applies to it. The build
summary and `status.json` count the values dropped by each reason.

### Why the fingerprints never leave the machine

The salt is what stops a stranger from testing guesses against a fingerprint.
But whoever has **both** the fingerprints and the salt can test guesses at
full speed — and some values have tiny spaces: a 9-digit phone tail is at most
10⁹ candidates, minutes of work. So the protection rests entirely on the two
files staying on the owner's machine:

- mode `600`, in a folder outside every repository;
- never committed, never uploaded as CI secrets or artifacts, never copied to
  another host; the ERI Code runner gets them as **read-only file mounts** on
  the same machine;
- CI therefore runs only gitleaks and the generic rules — by design.

### Sources are plugins

The tool's folder has a `sources.d/` directory with one executable per source.
Each prints `category<TAB>value` lines on **stdout** and nothing else; the
generator reads the pipe in memory, so no value is ever written to disk in
clear. A plugin:

- exits `0` when done, `3` when the source is not available right now (the
  previous fingerprints of that source are kept), anything else on error (kept
  too, and the build exits 1 so a scheduler notices);
- writes owner-facing messages on stderr prefixed with `pg:` (counts and
  reasons only); other stderr lines are counted and never shown;
- is **disabled** by removing its executable bit or naming it `*.disabled`: its
  fingerprints are dropped at the next build;
- reads production data **read-only** (`START TRANSACTION READ ONLY`,
  `default_transaction_read_only=on`, a copy of a SQLite file in a
  `--network none` container), with the service's own credentials, never
  printed.

Typical sources: a hand-curated file (`category: value` lines: family, domain,
LAN addresses, employer…), a contacts database (names in both orders,
nicknames, phones, e-mails, street + number and street + city, companies), a
WhatsApp bridge session (JIDs, contact names), calendar event titles and
places, the user tables of services with real customers, the deployment
`.env` (private IPs, the instance's domain).

Each source's fingerprints are kept as a separate part (`parts/<source>.fp`,
mode 600) and merged into `fingerprints.txt`; `status.json` records the counts
of the last build — never a value. Rebuild on a schedule (a daily cron with a
memory cap is enough).

### Files and variables

| Variable | Meaning | Default |
|---|---|---|
| `PRIVACY_GUARD_HOME` | the folder with `fingerprints.txt` and `salt` | `~/.config/privacy-guard` |
| `PRIVACY_GUARD_FINGERPRINTS` | the fingerprint file | `$PRIVACY_GUARD_HOME/fingerprints.txt` |
| `PRIVACY_GUARD_SALT_FILE` | the salt file | `salt` next to the fingerprints |
| `PRIVACY_GUARD_GITLEAKS` | the gitleaks binary | `gitleaks` on `PATH` |

Both come from **files** only; there is no variable that carries the values.
Missing, empty or wrong-salt blocklist = a loud warning and only the generic
rules — or, with `--require-fingerprints` (what the machine's hooks pass), a
**blocked** commit: the hooks fail closed.

## The machine-wide tool

One folder outside every repository holds the installed engine (a copy the
agents cannot edit from a repository), the generator, `sources.d/`, the
fingerprints and the salt, the hooks and a small CLI:

```text
privacy-guard build [--only SOURCE]   rebuild the blocklist from sources.d/
privacy-guard sources                 sources, enabled or not, counts of the last build
privacy-guard status                  fingerprints per category, age, file modes, hooks installed
privacy-guard check --repo DIR …      a scan with the repository's policy (used by the agent hooks)
privacy-guard hook NAME …             what the global git hooks call
privacy-guard policy [DIR]            the mode that applies to a repository
privacy-guard repos [ROOT…]           repositories whose local core.hooksPath bypasses the global hooks
privacy-guard scan …                  the bare engine
```

### Per-repository policy (on the machine, not in the repository)

A `policy.conf` next to the fingerprints maps repositories to a mode, by path
or by remote URL (first match wins; default `enforce`):

| mode | effect |
|---|---|
| `enforce` | generic rules + personal blocklist + gitleaks; findings block |
| `personal` | only the personal blocklist (minus the `infra` category) + gitleaks: for private infrastructure repositories, where addresses and paths are the content |
| `warn` | everything is reported (stderr and a log with `file:line:category`), nothing blocks: for unattended jobs that must not break, e.g. a nightly backup of the machine's configuration to a git server on the same machine |
| `off` | no check |

It lives on the machine because it describes the machine; a repository can only
relax generic rules for its own paths through `.privacy-guard.json`.

The same file can turn off the **personal blocklist only** for some files:

```text
nofp  *                                  **/*.min.js
nofp  *                                  **/vendor/**
nofp  https://github.com/you/project.git LICENSE   contact,customer
```

`nofp <repository> <file glob> [categories]`: the repository is `*` or a glob
on its top-level path or remote URL; the file glob is relative to the
repository root (`*` crosses `/`, a leading `**/` also matches at the root);
without categories, every category. Generic rules and gitleaks still run on
those files. Typical uses: vendored and minified files (random letter runs hit
fingerprints of initials), and the author's own name in `LICENSE`/`NOTICE`.
The engine receives these as `--fp-skip GLOB[=CAT,…]`; `privacy-guard policy
DIR` shows what applies to a repository.

### Agent hooks

- **Claude Code**: a `PreToolUse` group with matcher `Bash` in
  `~/.claude/settings.json` running the hook script.
- **Codex CLI**: the same structure in `~/.codex/hooks.json` (trust it once in
  Codex).
- **Pi**: an extension in `~/.pi/agent/extensions/` whose `tool_call` handler
  feeds the same JSON to the same script and returns `{ block: true, reason }`.

The script (`scripts/privacy-guard/agent-hooks/pretooluse-git.py`, installed
as `<tool folder>/agent-hooks/pretooluse-git.py`; it finds the tool in the
parent of its own folder) parses the command like a shell: quotes, `;` `&&`
`||` `|` `&`, redirections and their targets (`2>&1`, `>/dev/null`, `&>log` are
not git arguments), here-document bodies (a commit message with an apostrophe),
`cd DIR` / `git -C DIR`, wrappers such as `timeout`, and `bash -c '…'`. A git
command it cannot parse is denied. For every `git commit` or `git push` it runs
`privacy-guard check` on what the command could record or send (`--staged`, or
`--worktree` when it also runs `git add`/`-a`; the commits not on the remote for
a push) and answers `{"hookSpecificOutput": {"hookEventName": "PreToolUse",
"permissionDecision": "deny", "permissionDecisionReason": "<report>"}}` on a
finding. It is fail-closed: if the tool is missing or crashes, the commit or
push is denied. The git hooks run underneath anyway; the agent hook gives the
agent a readable reason and blocks the bypass flags.

### ERI Code (code-runner)

Mount the fingerprints and the salt **read-only**, and nothing else from that
folder (the hand-curated source file is plaintext):

```yaml
  code-runner:
    environment:
      PRIVACY_GUARD_FINGERPRINTS: /run/privacy/fingerprints.txt
      PRIVACY_GUARD_SALT_FILE: /run/privacy/salt
    volumes:
      - /path/to/privacy-guard/fingerprints.txt:/run/privacy/fingerprints.txt:ro
      - /path/to/privacy-guard/salt:/run/privacy/salt:ro
```

The two paths above are the defaults, so the variables are optional. A push
the guard refuses fails with `push refused by privacy-guard: …` (the phone
sees it); the session's commits stay local. The checkpoint commits after each
turn are not blocked (they never leave the machine): the gate is the push.

### CI

The `Privacy` workflow runs gitleaks and the generic rules on every commit of
a pull request or push, with the engine and `.privacy-guard.json` taken from
the base. It has no personal blocklist and needs no secret. Make the
**Privacy guard** check required on `main`.

## Setting it up on your own machine

```sh
mkdir -p ~/.config/privacy-guard && chmod 700 ~/.config/privacy-guard
$EDITOR ~/.config/privacy-guard/manual.txt          # one value per line, `category: value`
python3 scripts/privacy-guard/build_fingerprints.py --new-salt \
  --salt-file ~/.config/privacy-guard/salt \
  --manual ~/.config/privacy-guard/manual.txt \
  --out ~/.config/privacy-guard/fingerprints.txt
```

Add `--sources-dir <dir> --parts-dir <dir>` for plugins, `--ignore
~/.config/privacy-guard/ignore.txt` for false positives, and the noise-filter
lists made by `common_words.py --stopwords-json … --git-corpus <repo>:5
--corpus <public docs>:10 --out-stopwords … --out-common …` as `--stopwords` /
`--common-words`. Then copy the engine
outside the repository and point `git config --global core.hooksPath` at three
small hooks: `pre-commit` → `scan --staged`, `commit-msg` → `scan --commit-msg
"$1"`, `pre-push` → `scan --pre-push "$1"` (stdin passed through), each with
`--require-fingerprints`, each running the repository's own hook afterwards.

## Before a repository goes public

A private repository that becomes public (this one did, on the runbook of `going-public.md`) publishes **everything**: every commit,
the identity of whoever made it, every branch and tag, annotated tag messages.
`scan` only sees what a change adds, so the one-off check before the switch is
`prepublish.py audit` (same folder, read-only, standard library only, no values
printed):

```bash
git fetch --all --tags                       # the audit reads what the clone has
python3 scripts/privacy-guard/prepublish.py audit                 # all branches, remotes, tags
python3 scripts/privacy-guard/prepublish.py audit --revs main --tags --require-gitleaks
python3 scripts/privacy-guard/prepublish.py audit --json         # for a script
```

| check | looks at | result |
|---|---|---|
| `identity` | author, committer and tagger name and e-mail of every commit and tag (default revs `--branches --tags --remotes`; pull refs only if fetched into `refs/remotes/`; `commit-metadata.py` below names the refs) | **blocker** on any address that is not noreply or an example name, and on any personal-blocklist hit |
| `history` | every line, file name and commit message ever added (the generic rules and the blocklist) | **blocker**: a value removed later is still in the history |
| `secrets` | gitleaks over the whole history | **blocker**; a warning when gitleaks is missing, a blocker with `--require-gitleaks` |
| `refs` | branch and tag names, annotated tag messages; how many branches would be published | blocker on a hit; a warning above `--max-branches` (50) |
| `blobs` | objects over `--max-blob-mb` (5) anywhere in the history | warning |
| `project` | `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md` | warning |

The report ends with `GO` or `NO-GO` and the exit code says the same (0 / 1; 2 is a usage error). A
missing personal blocklist is reported as a warning: without it the audit checks the generic rules only,
so run it on the machine that has the blocklist.

**Commit metadata over the whole graph.** `scripts/privacy-guard/commit-metadata.py` checks `%an %ae %cn %ce` of every commit
reachable from any ref (`--all`: fetch the pull refs first with
`git fetch origin '+refs/pull/*:refs/remotes/origin/pr/*'`) with the same engine: an address that is not a noreply/example
form, the generic e-mail rule, and the personal blocklist (name or address). It prints counts per rule and per role and the
**names of the refs** that contain a flagged commit (a commit reachable only from `refs/pull/*` cannot be rewritten, so the
ref names decide what is possible), never a name or an address. Exit 0 clean, 1 flagged, 2 error;
`--require-fingerprints` makes a missing blocklist an error. **Accept list:** an explicit, narrow list of deliberate public
addresses (`scripts/privacy-guard/accepted-identities.txt`, one per line, only for addresses not on the blocklist; `--accept-email ADDR`, repeatable; env
`COMMIT_METADATA_ACCEPT`, comma list) is exempt from `email-not-noreply` and `email-generic` only (the name is still checked),
and is reported as `accepted N commits`, never by address. Accepted wins over the owner's blocklist unless `--strict-accept`;
`prepublish.py audit` reads the same list (accepted wins there). Tests: `tests/test_commit_metadata.py`.

Fixing an `identity` or `history` blocker means rewriting history (`git filter-repo --mailmap FILE` for
identities), which changes every hash from the first touched commit on: tags, release assets and images named
after a sha move with it, and every open pull request and worktree has to be rebased. Do it once, as the last
step before the switch, and set the commit e-mail of the hosting account to a noreply or dedicated address
first, or each new squash merge brings the old one back. The alternative that avoids rewriting is publishing
a fresh repository with only the branches and tags you choose.

The audit is an idea from the sanitiser step of
[Everything Claude Code](https://github.com/affaan-m/ECC)'s open-source release flow (scan, report, go/no-go),
built on this engine's rules; no code was taken.

## What it cannot catch

- A personal value that is **not on the blocklist** and fits no generic rule
  (a new acquaintance's name, a street you never stored, a story). The
  blocklist is as good as its sources; review still matters.
- Single words (deliberately not stored for names and the like) and
  paraphrases ("my sister's birthday is in March").
- Values split across lines or encoded (base64, an image, a binary file, a
  PDF): only text lines are read, binaries are skipped.
- Content that does not go through git: a paste in an issue, a PR comment
  written by hand, a gist, a log uploaded as an artifact.
- A commit made with `--no-verify` by a human, a repository with its own
  `core.hooksPath`, or a repository whose policy is `warn`/`off`. In CI only
  the generic layer exists.
- History made before the guard existed: `scan` looks at changes, not the past.
  For the past, run the pre-publish audit below.

## Private words in a public test

A test that must prove "no real identifier" (the shipped tax packs, `tax_packs_shipped.rs`) lists only generic patterns in the repository. The words that are specific to a deployment come from the optional CI secret `ERI_PRIVATE_MARKERS` (comma separated), or from the same environment variable locally. Never write them in a test, a fixture, a doc or a commit message.
