# Record of processing activities (draft, GDPR art. 30)

**Status: draft of 2026-12-04, derived from the code.** Fill the controller block, confirm the legal bases and the retention
choices (`OWNER-ACTIONS.md`), then keep it current whenever a processing activity is added. For a household installation the
"purely personal or household" exemption (art. 2(2)(c)) is likely to apply and this record is optional; for an organisation (ERI
Team) it is mandatory.

## Controller, processors, contact

| | |
|---|---|
| Controller | *to be filled: name, address, contact of the person or organisation that runs the installation* |
| Data-protection officer | *to be filled, or "not required" with the reason* |
| Processor(s) | the host or hosting provider if different from the controller; cloud model providers (below) |
| Joint controllers | none by design: each person's data is isolated per person |

## Activities

Legal basis column: **proposed**, to confirm. "Consent" = the person turns the feature on; "Contract" = the service the person asked for;
"Legit." = legitimate interest of the controller (needs a balancing note).

| # | Activity | Purpose | Data subjects | Categories of data | Where | Recipients | Retention | Basis (proposed) |
|---|---|---|---|---|---|---|---|---|
| 1 | Memories | remember facts the person asked to keep or confirmed | the person, third parties mentioned | free-text facts, tags, dates | `mem0_memories` (pgvector) | none; the configured model reads them to answer | until deleted; change log 365 days | Contract / Consent |
| 2 | Diary and voice diary | episodic journal, analysis | the person | text, audio transcript (audio is not kept), mood, themes, people | `mem0_memories` | model that analyses it | verbatim text 90 days (class `journal_audio`), summary kept | Consent |
| 3 | Document index (RAG) | search the person's documents | the person, authors and subjects of documents | document text, titles, dates, metadata | `eri_rag`, Markdown mirror | none; a model reads retrieved chunks | until the source document goes or the person is erased | Consent (the person connects each source) |
| 4 | Knowledge graph | entities and relations for search and the graph view | people and places named in memories | names, relations | `mem_graph_cache`, Kuzu | none | with the memory it comes from | Legit. (derived data) |
| 5 | Chats and notes | the assistant's conversations, notes, attachments | the person | messages, files, titles, metadata | SQLite stores of brain-assist | model of the turn | forever by default; optional `CHAT_HISTORY_RETENTION_DAYS`; trash 30 days | Contract |
| 6 | Mail assistance | read, triage and draft replies in the person's mailbox | the person, correspondents | mail headers and bodies (not indexed), triage cards | the mailbox; cards in SQLite | model that triages | cards: no automatic expiry (see DPIA) | Consent |
| 7 | Calls | record, transcribe and summarise calls | the person, the other party | audio, transcript, summary, number | `/data/raw`, SQLite | model that summarises | audio and transcript 90 days; summary kept | Consent of the person; **the other party is not informed** (see DPIA) |
| 8 | Messaging digest and CRM sync | summarise WhatsApp / Matrix conversations, put facts in the CRM | the person, contacts | message summaries, contact facts | SQLite, Monica | model that summarises | digest 14 days; CRM facts until deleted | Consent; contacts not informed |
| 9 | Location | answer "near me", weather, timeline | the person | position (live, not stored by ERI), optional GPS history in Dawarich | the turn; Dawarich separately | Nominatim, Overpass, Photon, Open-Meteo (see the outbound table) | live position never written | Consent |
| 10 | Health and finance connectors | exams, medicines, wearables; portfolio, bank movements | the person | special-category data (health), financial data | the separate `health-agent` / `finance-agent` services, encrypted per person | none; tools refused on a non-local turn model | per those services | Explicit consent (art. 9(2)(a)) |
| 11 | Push notifications | deliver alerts | the person | device token, short text | push registrations | Apple (APNs), ntfy, Web Push services | tokens unused for 180 days are dropped | Contract |
| 12 | Reports («Not right») | improve the assistant | the person | the chat turn, a diagnosis | SQLite, project ticket | project members, only structure unless the person agreed | trace 180 days (class `feedback`), verdict kept | Consent |
| 13 | Administration and audit | security, support | administrators, users | actions on others' configuration, erase/export events | `brain_admin_audit` | administrators | kept | Legit. (accountability) |
| 14 | Backups | recovery | everyone | all of the above | host | the backup host | dumps 14 days; offsite per policy | Legit. |

## Transfers outside the EEA

None by default. A cloud model provider the person adds receives the turn's text under that provider's terms (ZDR can be required
for OpenRouter keys); public geocoders and the update/model-download hosts receive what the outbound table lists. Standard contractual
clauses or the provider's DPA are the controller's to put in place (`OWNER-ACTIONS.md`).

## Security measures (art. 32), summary

Per-person isolation derived from the credential; every write needs approval; secrets of connectors encrypted (AES-256-GCM) per
owner; ports bound to localhost by default; REST authentication enforced; no-new-privileges and capability drops on the agents;
size-limited logs without personal text; `allowBackup=false` on the Android apps; a privacy guard on the repository. Details:
[`../privacy-and-security.md`](../privacy-and-security.md), [`../operate/hardening.md`](../operate/hardening.md).
