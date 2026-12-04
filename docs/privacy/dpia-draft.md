# Data-protection impact assessment (draft, GDPR art. 35)

**Status: draft of 2026-12-04, written from the code and the audit; not reviewed by a lawyer or a DPO.** A DPIA is required before
processing that is likely to result in a high risk. ERI combines several markers (systematic monitoring of private communications,
special-category data, large-scale profiling of one person's life, new technology), so an organisation running it for staff or
customers should complete and sign this one. A household installation is likely outside the GDPR (art. 2(2)(c)) but benefits from
the same reasoning.

## 1. What is processed and why

See [`records-of-processing.md`](records-of-processing.md). The five activities that drive the risk:

1. **Mail** read and triaged by a model (content of other people's messages).
2. **Calls** recorded on the phone, transcribed and summarised (the other party's voice and words).
3. **Messages** of WhatsApp and Matrix summarised and mined for facts about contacts.
4. **Location**: live position per turn, optional GPS history.
5. **Health and finance** connectors (special-category and financial data) and the voice diary.

Purpose: a personal assistant that remembers and acts for one person (or a household, or a team). The assistant never writes
outside the person's own data without an approval.

## 2. Necessity and proportionality

- Data minimisation: mail is **not** indexed (read through the tool on request); a live position is never stored by ERI; call audio and
  raw transcripts expire after a chosen number of days once the summary exists; the diary's verbatim text likewise.
- Local by default: background jobs refuse a non-local model while `private_data_models=local_only`; finance and health tools are
  refused on a non-local turn model.
- Control by the person: each connector is switched on by them; export and erasure exist (`retention-and-erasure.md`).
- Open gaps: see section 4.

## 3. Risks to the people concerned, and measures

| Risk | Who | Likelihood x severity (draft) | Measures in place | Residual |
|---|---|---|---|---|
| Another person of the household or team reads data meant for one person | users | medium x high | isolation by credential, grants are explicit and not transitive, impersonation is read-only, time-limited and audited | an administrator can still read what the person can; say it in the policy |
| Personal data reaches a cloud model provider | users, third parties | medium x high | local-only policy at the model layer, finance and health refused on cloud, ZDR option, per-person keys | what the person sends on a cloud turn goes to the provider; mail/camera/location tools are not yet blocked on a cloud turn |
| Third parties recorded or summarised without knowing | callers, correspondents | high x medium | household exemption; replies by the assistant are signed "AI assistant"; raw audio expires | **no notice to the other party**; for an organisation a call announcement or a lawful basis note is needed |
| Deletion that does not delete (copies elsewhere) | users | was high | erase endpoint across the layers; change log without text; graph cache cleaned; mirror swept | backups keep data until they age out; items in shared scopes stay |
| Data kept for ever | users | high x medium | retention classes (calls, diary, events, reports, change log); chat history optional limit | memories, documents, mail cards and messaging facts have no automatic expiry; retention mode starts as `dry_run` |
| Breach of the host | all | low x very high | hardening (ports, containers), encrypted connector secrets, audit | host actions in `OWNER-ACTIONS.md` (shell access, disk encryption, offsite backup encryption) |
| Personal text in logs and tickets | users | was medium | logs carry sizes and classes, not text; log rotation; "Not right" tickets carry structure only unless the person agrees | third-party MCP servers see what their tools are given |
| Push notifications reveal content | users | was low x medium | generic text by default; encrypted payloads for Web Push | the iOS apps have no switch yet to opt in to previews |

## 4. Consultation and open points

- Confirm the lawful basis per activity and the retention numbers (owner).
- Decide the rule for a person's contributions to shared scopes (kept, or anonymised) (owner).
- Decide the notice to third parties for calls and messages (owner, product).
- Obtain a DPA and sub-processor list from any cloud model provider used (owner).
- If processing special-category data for staff or customers, the DPO (if any) and, where required, the supervisory authority must be
  consulted before starting.

## 5. Decision

*To be signed by the controller: processing may start / may start with the measures above / must not start.* Review at every
new connector, every new category of data, and at least once a year.
