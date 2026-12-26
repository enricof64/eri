# 16. Issue triage: the assistant reproduces public issues and answers them, by code-built replies only

Status: accepted (owner decision, 2026-12-26). Slices land as separate pull requests; each one says what is live.

## Context

A work project can sync with a public tracker (SPEC §68). Strangers' issues arrive as `trust=external` tickets, held in
quarantine (SECURITY.md, «Tracker sync»). The maintainer wants the assistant to do the first pass on those issues: read
the report, try to reproduce it in a sandbox, tell the reporter what happened, and prepare a fix.

The risk is known: an agent that reads private material and can write a public comment can be talked into pasting that
material into the comment (a vendor agent leaked private repositories that way). An instruction to the model ("never leak")
is not a defence. The defence has to be a property of the code path.

## Decision

1. **Text is data, and the model never writes the public reply.** Issue and comment text from strangers is wrapped as
   untrusted data and neutralised (the `_external` wrapper). The model's only outputs are a **structured result** (a verdict
   from a closed list, a one-sentence summary, question ids from a closed list, an internal log excerpt). The public comment
   is built in code from a **fixed template** chosen by id; the only free text is the summary, which passes a filter that
   **fails closed**.
2. **Triage reads the forge payload, not the quarantine.** The sync engine has just fetched the issue and its comments from
   the forge. Triage works from that in-memory payload. It never calls the ticket routes, so the quarantine needs no
   exception and no other agent gets one: a quarantined ticket stays a stub everywhere.
3. **Cheap gate first.** The injection heuristics (`mail_report_intake.injection_reason`) run on the issue text. A suspicious
   issue gets no sandbox run and no public reply: an internal note and a counter for the owner.
4. **Reproduction is OFF by default (`TICKETS_TRIAGE_REPRO=off`) and runs only in a dedicated `isolated` profile, never on the ordinary ERI Code sandbox** (a sandbox audit of 26/12 found that profile unfit for untrusted issue text). A `reproduced` verdict is impossible without it. The profile must meet the conditions listed in SECURITY.md (own network per run, no gateway tunnels, no MCP or gateway token, one local model with a per-run budget, read-only fresh clone at a pinned commit, no host-side reads of the tree, ephemeral container, caps, tools off, output untrusted, kill switch, audit, digest-pinned image). Original intent, kept as the minimum: network `code-sandbox` (internal, egress only through
   the gateway allowlist), no Brain MCP, no secrets, no write token, read-only root, a fresh clone of the default branch, no
   host tools, never Full-auto. The session runs only commands from a documented allowlist of the repository's own test and
   build commands. If the sandbox is not there, triage says so internally and does not guess.
5. **Two comments, two audiences.** The internal analysis is a ticket comment by `agent:eri` that **never** enters the sync
   outbox (written by a dedicated route, marked `via=triage:*`, and `enqueue` refuses that prefix). The public reply is one
   outbox row with `origin=triage`, carrying only a **template id and its parameters**, never free text. At send time the
   engine re-renders the body from those fields, compares it with the stored comment, and runs the filter again. Any
   difference or rejection: the row fails for good and nothing is sent.
6. **The write token is one repository, `issues: write`.** The reply is sent with a GitHub App installation token minted for
   that single repository with only `issues: write` (and the implied `metadata: read`), never the sync's broader token and
   never a PAT whose scope cannot be checked. No App connection, no automatic reply.
7. **Limits live in the database.** Replies per issue (3 over its life, one per verdict change), per hour (20) and per day
   (100) are counted from triage events, so a restart resets nothing. The same limits are enforced in the server in the
   transaction that records the reply, not only in the caller.
8. **Never reply** to our own comments, to bots, on locked or closed issues, when a maintainer has already answered in the
   thread, or in a thread whose content did not change since the last triage (content hash). The first import of a tracker
   never triages (it would reply to years of old issues).
9. **Three modes, default `draft`.** `TICKETS_TRIAGE=off|draft|auto`. `draft` stores the reply held in the existing held
   outbox for a person to publish; `auto` sends it. A tracker can override the mode in its `meta` (`triage`). Nothing changes
   until configured.
10. **A fix is a plan, not a push.** After a reproduction the assistant may prepare a Plan-mode session in the sandbox
    workspace attached to the internal ticket. Opening a PR or pushing stays behind the owner's phone approval.

## Consequences

- The public text is a closed set (templates in it/en/fr) plus at most 300 characters that passed the filter. The worst case
  of a fully compromised model is a wrong verdict, an unhelpful summary rejected by the filter, or no reply.
- Because replies are not model-written, they read plainly. That is accepted.
- The slice that connects triage to a real sandbox is NOT built. An ERI Code session mints an MCP token for the egress proxy
  when remote MCP is configured (`code_runner/session_run.py`); no per-session switch that turns that off was verified. Until an
  adapter is written and shown to carry no MCP token, the default runner reports `unavailable`: no run happens, and the
  only public reply possible is a `precheck` request that says nothing was run and lists the basics the report lacks.
- Everything the triage writes into a ticket (the internal note and the reply copy) is model output built from a stranger's
  text, so it is stored with `trust=external` and stays wrapped as data for every reader, even after the owner approves the ticket.
- Triage starts only on: a new external ticket, an edit of its title or body, a new external comment. A maintainer's label or
  assignee change starts nothing. Bot-authored issues are never triaged.
- Deviations from the first request, on purpose: triage reads the forge payload instead of a quarantine read path (stronger:
  no new reader of quarantined text); the confirmed / needs-info state is the labels `triage:confirmed` and `triage:needs-info`,
  not a workflow status (workflows are per project).
- Counting from events instead of a new table avoids a migration.

- What remains for the isolated profile: all of it (runner adapter, per-run network, offline package route, egress budget, read-only clone mechanism, artefact channel, audit record and alert, digest pin). Until then triage only classifies.
