# Contributing

*Italiano: [CONTRIBUTING.it.md](CONTRIBUTING.it.md)*

Thanks for looking. This project is a working personal system being extracted
into something installable by anyone, so the most valuable contributions right
now are the ones that make it work on a machine that is not the author's.

Working with an AI coding agent (Claude Code, Codex, Cursor…)? Point it at
[`AGENTS.md`](AGENTS.md): repo map, the exact CI commands and the hard rules.
Task-oriented guides — connectors, tool servers, built-in tools, Android, the
dashboard, testing, security — are in [`docs/dev/`](docs/dev/README.md).

## Good first contributions

- **An install on a machine that is not the author's, and a report of what
  broke.** `docker-compose.yml` now exists and is written for a clean clone —
  named volumes, no absolute paths, everything driven by `.env.example` — and
  the dashboard image carries its whole static tree. What nobody has is the
  evidence that it works: it has never been started anywhere, not even here.
  A first-run report, however unflattering, is worth more than any patch.
- **A new connector.** One file in `packages/brain_core/connectors/`, no
  registration step anywhere. Read
  [`packages/brain_core/connectors/CONTRIBUTING.md`](packages/brain_core/connectors/CONTRIBUTING.md)
  first — it has a fully commented template and the traps that are worth knowing
  before you start.
- **Translation and i18n.** Much of the UI and the inline documentation is in
  Italian.
- **Tests.** See below.

## Ground rules

- **No new dependencies without a strong reason.** The standard library plus
  what is already vendored. One extra SDK for one connector is one more thing
  that can break the whole ingest.
- **Comment the *why*, not the *what*.** Hard-won traps — a parameter an API
  silently omits unless you ask for it, a header that must be overwritten rather
  than removed — belong next to the code that avoids them, or someone will
  "simplify" them away.
- **No secrets in logs**, ever, and no `print`.
- **Libraries must not import services.** If `brain_core` needs something from
  `server.py` or `ingest.py`, move it into `brain_core` rather than importing
  across the boundary.
- **Never commit personal data.** Read `.gitignore` before adding paths: it
  excludes live datadirs that contain third-party personal information. A secret
  can be rotated; other people's data, once published, cannot be withdrawn.

## Tests

The shared library has offline suites — no network, no database, no containers:

```bash
python3 -m pytest packages/brain_core/auth/test_auth.py -q
python3 -m pytest packages/brain_core/scopes/test_scopes.py -q
python3 packages/brain_core/connectors/test_registry.py
```

The two services with the most moving parts have one too. They stub the
network at the module boundary — a `httpx` that raises on any call, a fake
WebDAV server, a `psycopg2` that answers by inspecting the SQL — so they run
anywhere, in under a second:

```bash
python3 -m pytest mem0-ingest/test_ingest.py -q       # the ingest pipeline
python3 -m pytest eri-rag-api/test_search.py -q    # chunking, RRF, reranking
```

Anything new should be testable the same way. If a test needs a live service to
pass, it is testing the service, not the code.

## Security

If you find a vulnerability — anything touching identity, scope resolution, or
credential handling in particular — please report it privately through GitHub's
security advisory form rather than opening a public issue. See [`SECURITY.md`](SECURITY.md) for the
policy. Community standards are in [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## Pull requests

Small and focused beats large and complete. Explain what you changed and why in
the description; if it is a behaviour change, say what the old behaviour was.
