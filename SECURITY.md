# Security Policy

## Supported versions

The project has no tagged release yet. Only `main` is supported: security
fixes land there.

## Reporting a vulnerability

**Do not open a public issue for a security problem.**

Report it privately with GitHub's "Report a vulnerability" form (Security tab,
then Advisories):
https://github.com/enricof64/eri/security/advisories/new

Please include:

- the affected service or path (for example `mem0-api`, `brain-assist`, a
  connector or a tool server) and the commit you tested;
- the steps to reproduce, or a test that fails;
- what an attacker gains: whose data, which credential, which write;
- whether the issue needs a non-default setting such as
  `BRAIN_TRUST_IDENTITY_HEADER=1`.

Do not include real personal data, live tokens or real hostnames in the report.
Use fictional data (`alice`, `bob`, `*.example`).

## What to expect

The project is maintained by one person. Reports are handled on a best-effort
basis; no response or fix time is promised. You will get a reply through the
advisory thread, and you are welcome to ask for a status update there.

## Scope

Reports are most useful when they touch:

- **Identity.** A request acting for a user other than the caller. Identity
  must come from authentication, never from a parameter or prompt. The OIDC
  header is read only when `BRAIN_TRUST_IDENTITY_HEADER=1`; it defaults to `0`.
- **Scopes and isolation.** One person reading or writing another person's
  data without an explicit share.
- **Connector credentials.** Credentials are encrypted at rest and reach a tool
  server only through the signed broker (`X-Brain-Connectors`).
- **Outbound requests (SSRF).** Fetching a URL that came from a user, a
  connector or a document, without the guards in `netguard.py`.
- **Write approvals.** A write that runs without its approval or confirmation.
- **Secrets.** Tokens or secrets in code, logs or URLs.

The full rules are in [`docs/dev/security.md`](docs/dev/security.md). Deployment
notes (reverse proxy, OIDC, backups) are in [`docs/deploy/`](docs/deploy/).

## Italiano

### Versioni supportate

Il progetto non ha ancora una release taggata. Viene supportato solo `main`: le
correzioni di sicurezza arrivano lì.

### Segnalare una vulnerabilità

**Non aprire una issue pubblica per un problema di sicurezza.**

Segnalala in privato con il modulo "Report a vulnerability" di GitHub (scheda
Security, poi Advisories):
https://github.com/enricof64/eri/security/advisories/new

Includi:

- il servizio o il percorso coinvolto (per esempio `mem0-api`, `brain-assist`,
  un connettore o un tool server) e il commit testato;
- i passi per riprodurre il problema, oppure un test che fallisce;
- cosa ottiene un attaccante: di chi sono i dati, quale credenziale, quale
  scrittura;
- se serve un'impostazione non predefinita, come
  `BRAIN_TRUST_IDENTITY_HEADER=1`.

Non includere dati personali reali, token validi o hostname reali. Usa dati
fittizi (`alice`, `bob`, `*.example`).

### Cosa aspettarsi

Il progetto è mantenuto da una sola persona. Le segnalazioni sono gestite con
la migliore disponibilità possibile; non promettiamo tempi di risposta né di
correzione. Riceverai risposta nel thread dell'advisory.

### Ambito

Le segnalazioni sono più utili se riguardano:

- **Identità.** Una richiesta che agisce per un utente diverso da chi chiama.
  L'identità arriva dall'autenticazione, mai da un parametro o da un prompt.
  L'header OIDC viene letto solo con `BRAIN_TRUST_IDENTITY_HEADER=1` (predefinito
  `0`).
- **Scope e isolamento.** Una persona che legge o scrive i dati di un'altra
  senza una condivisione esplicita.
- **Credenziali dei connettori.** Sono cifrate a riposo e arrivano a un tool
  server solo tramite il broker firmato (`X-Brain-Connectors`).
- **Richieste in uscita (SSRF).** Il recupero di un URL proveniente da un
  utente, un connettore o un documento senza i controlli di `netguard.py`.
- **Approvazioni di scrittura.** Una scrittura eseguita senza la sua
  approvazione o conferma.
- **Segreti.** Token o segreti in codice, log o URL.

Le regole complete sono in [`docs/dev/security.md`](docs/dev/security.md) (in
inglese). Le note di deploy (reverse proxy, OIDC, backup) sono in
[`docs/deploy/`](docs/deploy/).
