## 845. Mail profiles of the assistant mailboxes (2026-12-06, branch `feat/mail-profiles`)

Operator and owner guide: [docs/operate/mail-profiles.md](../../operate/mail-profiles.md). Code: `brain-assist/assist/mail_profiles.py` (model, API),
`mail_profile_run.py` (the job), `mail_profile_tools.py` (tool guard), `mail_profile_attach.py` (attachment interface), `mail_profile_actions.py` (triage).

### 845.1 Contract

One profile per assistant address. The job `mail-autoreply` switches to the profile-aware run when a profile store exists; without one nothing changes.
`MAIL_AUTOREPLY_MODE` remains the master switch (anything but `live` = dry run, nothing written).

### 845.2 Who may change it

The owner's own interactive session (`mail_card.require_person`, as §838.2) AND an owner of the feature. Profiles hold no secret. A profile may name only
a mailbox listed by the operator in `MAIL_AUTOREPLY_ACCOUNTS`; `himalaya.is_autoreply` (the unattended-send lock) checks the same list.

### 845.3 Order of decisions (all in code)

Profile by mailbox (or the topmost MX-stamped `Delivered-To`, never `To:`) → automatic/bulk/spam headers, spam score and link thresholds, sender
authentication (fail-closed), blocked list (wins), allowed list → per-profile cooldown and limits plus the global caps → one model call → the model's JSON
verdict → code picks reply mode, actions and audit rows. The reply goes only to the From address; the signature is added by code.

### 845.4 Tools

A closed in-code catalog of three read-only tools. The guard offers only the profile's allowlist, refuses and audits any other name, reduces arguments to one
`query`, takes the project scope from the profile and passes it to the backend as a keyword, caps and wraps results as untrusted. No memory, document,
task or mail tool exists. Tests prove an e-mail cannot reach an out-of-allowlist tool, another project's data or the personal memories.

### 845.5 Trusted senders and attachments

Trusted = authenticated, on the trusted list and not blocked. It affects attachments only: no opening sandbox, antivirus always. No scan, no acceptance.

### 845.6 Triage

Actions are switches run by code (task with a sanitised summary, owner notification, ack, qualify, archive). Unsure = ask the owner only. ERI Code planning is a
hand-off from the ticket (see the operate guide).

### 845.7 Not in this phase

Attachment bytes download, a documents adapter for the archive, a code-graph backend. Rollback: delete the profile store.
