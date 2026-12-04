# Personal-data breach procedure

For an installation where the owner is the controller (a household or an organisation). GDPR art. 33-34: tell the supervisory authority
**within 72 hours of becoming aware**, unless the breach is unlikely to put people at risk; tell the people concerned without undue
delay when the risk is high. `SECURITY.md` covers vulnerabilities in the software, not an incident on an installation.

## 1. Recognise it (minutes)

A breach is any loss, theft, unauthorised reading or alteration of personal data: a leaked token, a public port, a stolen phone with a
signed-in app, a mis-sent export, a backup copied somewhere it should not be, an admin acting outside their role.

Where to look: `GET /v1/admin/audit` (who did what on whose data), the host's authentication logs, the reverse proxy logs, the
healthchecks, the list of MCP tokens (`/v1/mcp-tokens`).

## 2. Contain (first hour)

1. Revoke the credential: MCP token, API key, OIDC session, "configure as" session; deactivate the account (`DELETE /v1/users/{id}`
   revokes its tokens).
2. Close the exposure: unpublish the port or route, rotate the shared secrets (`BRAIN_REST_TOKEN`, `INTERNAL_TOKEN`, the signing key
   of the push relay), rotate provider keys.
3. Keep the evidence: copy the relevant log lines before they rotate (containers keep 3 files of 10 MB).

## 3. Assess (first day)

Write down: what data (categories: identity, contacts, mail, calls, location, health, finance, credentials), whose, how many people,
since when, how it was found, whether it was read or only exposed, whether it was encrypted. Rate the risk to the people: low (not
intelligible: encrypted, or only identifiers), or likely / high.

## 4. Notify (within 72 hours when required)

- **Authority**: the national authority of the controller's main establishment. Content: nature of the breach, categories and number
  of people and records, contact point, likely consequences, measures taken. A first notice may be incomplete; complete it later.
- **People concerned**, when the risk is high: plain language, what happened, what data, what they should do (change a password, watch
  an account), who to ask.
- **A customer organisation** (ERI Team): the processor tells the controller **without undue delay** (contractually: 24 hours is
  customary) with the same facts.
- Always record the breach, even when not notifying: facts, effects, remedy, and why you did not notify.

## 5. Recover and learn

Restore from a clean backup if data was altered; run `POST /v1/admin/erase` (dry run first) for anyone who asks for erasure as a
result; fix the cause; add a test or a check; update the record of processing and the DPIA.

## Contact point

The owner of the installation decides and writes the name and address here: `OWNER-ACTIONS.md` item "contact point".
