# How this project is built

ERI is built by one person, the owner, working with AI coding agents. This page
says so plainly, because anyone deciding whether to run this software in their
home, or to send a patch, should know how it came to exist and what stands
between a model's output and the `main` branch.

*One sentence version: the owner decides what to build and what to merge; AI
agents write much of the code under a written contract, and automated checks
that the owner did not have to remember to run decide whether it may land.*

## Who does what

- **The owner** sets direction, writes or approves the specification for each
  behaviour, reviews what the agents produce, and is the only person who
  merges. The commit history shows the owner's sign-off on every change.
- **AI agents** (for example Claude Code and Codex) write code, tests and
  documentation in separate worktrees, one task per branch. They run with the
  same rules and the same checks as any human contributor; they have no
  special path into `main`.
- **No agent merges by itself.** Merging is a separate, deliberate step done
  by the owner's tooling after the checks below pass.

Commits that an AI helped to write carry the trailer `Assisted-by: AI`. It
does not name a model or a vendor on purpose: the model changes from week to
week and the responsibility does not. The human who signs off
(`Signed-off-by`, the Developer Certificate of Origin) is the person who
certifies the right to submit the work and answers for it.

## The contract comes first: the SPEC

Every behaviour that crosses a boundary (an endpoint, a WebSocket message, a
tool, an environment variable) is described in
[`docs/brain-assist/spec/`](brain-assist/spec/), one numbered file per section
(`NNNN-slug.md`, more than 500 of them). A change to that behaviour must
update its SPEC section in the **same pull request**, and CI checks the
numbering. Architectural decisions that are expensive to reverse are written
as ADRs in [`docs/adr/`](adr/) and design notes in [`docs/design/`](design/)
before the code.

The point is that an agent is never asked to "make it work". It is asked to
make a documented behaviour true, and the document stays as the reference when
the next agent, or the next human, touches the same code.

## What the checks are

Nothing is merged on the strength of "the agent said it works". A change goes
through, among others:

| Check | What it enforces |
|---|---|
| **Tests**, several hundred Python, TypeScript, Kotlin and Go test files | Behaviour, per component; the agents write tests with the code, and a bug fix starts with a failing test |
| **Linting and type checks** | Python (ruff), TypeScript, Kotlin, shell; the translation catalogue (`i18n-lint`) |
| **Privacy guard** | No real personal data in a commit, a commit message or a PR text (see below) |
| **gitleaks** | No secrets in any commit of the range |
| **DCO check** | Every commit is signed off; no AI session links; no vendor co-author trailers |
| **Licence check** | Every dependency's licence is compatible with AGPL-3.0; notices are up to date |
| **Pin check** | Every GitHub Action and container image is pinned by digest or commit |
| **Runner guard** | Workflows cannot run untrusted code on the project's own machines |
| **SPEC and migration gates** | The contract is updated; database migrations apply and roll back cleanly on a throw-away database |
| **Install smoke** | `./install.sh` works from scratch on a clean Docker, against a fake model endpoint |
| **Full CI on the merged tree** | A "merge train" builds and tests the combination of pull requests that are about to land, not each in isolation, and merges only when that is green |

The details are in [`docs/dev/ci-policy.md`](dev/ci-policy.md) and
[`docs/dev/testing-and-ci.md`](dev/testing-and-ci.md). Answer quality of the
assistant itself is measured with a replayable evaluation
([`docs/dev/eval.md`](dev/eval.md)), since a green unit test says little about
whether the assistant answered well.

## Privacy: the project grew up on a real home server

ERI runs on its author's own server, with real memories, mail, contacts and
photos behind it. A coding agent that needs "an example" will happily reach
for whatever is at hand. So the repository is protected by a **privacy
guard** that runs before every commit and push on the owner's machine, inside
the coding agents' own hooks, in the sandbox that runs ERI Code, and in CI.
It combines generic rules (private addresses, e-mail addresses, phone
numbers, coordinates, host paths) with a personal blocklist stored as salted
hashes that never leaves the owner's machine. It reports file, line and
category, never the matched text. Tests and fixtures use invented data
(Alice, Bob, `example.com`, documentation address ranges).
See [`docs/dev/privacy-guard.md`](dev/privacy-guard.md).

Before the repository was opened, its full history, including pull request
refs, release notes and image files, was scanned with the same tools.

## What this does not mean

- **It is not a promise of correctness.** It is a one-person project, built
  fast with AI assistance. Expect rough edges, and expect parts (marked
  *experimental* in the docs) to change. The install path in particular has
  had far fewer outside users than the code behind it; first-run reports are
  the most useful contribution you can make.
- **It is not unreviewed.** Generated code is read by the owner and by the
  checks above before it lands, and the history of each change is public.
- **It is not a licence loophole.** The code is AGPL-3.0-only. Contributions
  are accepted under the DCO, and contributors, human or AI-assisted, remain
  responsible for what they submit. See [`CONTRIBUTING.md`](../CONTRIBUTING.md)
  and [`docs/legal/licensing-notes.md`](legal/licensing-notes.md), which are
  working notes, not legal advice.

## If you contribute with an AI agent

You are welcome to. Point your agent at [`AGENTS.md`](../AGENTS.md): the repo
map, the exact commands CI runs, and the hard rules (invented data only, SPEC
in the same PR, English for new prompts and comments). Run the
checks it lists before you push, and keep `Assisted-by: AI` on commits
the agent wrote.
