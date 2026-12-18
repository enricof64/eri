# Where help is needed

Moved out of the README.

## Where help is needed

Concretely, in rough order of usefulness:

1. **Somebody installing this on a machine that isn't the author's, and saying
   what happened.** One clean install on an Apple-Silicon Mac has worked, and the
   `memory` and `essential` profiles were run on one Linux x86_64 host; other
   Linux hosts, Intel Macs, Windows and NAS boxes have no report yet. A bug report from such a run — the
   variable that was unclear, the container that never went healthy, the step
   the README skips — is worth more than any new feature. Same for the parts
   deliberately left out of the compose file (`vdirsyncer`, `agentmemory`,
   `wa-bridge`, ERI Code, the reverse-proxy setup in front of the `auth`
   profile): they are documented in place, not solved.
2. **New connectors.** One file, no plumbing — Readeck, Joplin, Obsidian
   vaults, Actual Budget are all natural fits, and Linkding, Miniflux and
   Karakeep are already in as worked examples to copy. Start from
   [`packages/brain_core/connectors/CONTRIBUTING.md`](../../packages/brain_core/connectors/CONTRIBUTING.md).
3. **New agents.** A tool server that verifies the broker's signed identity and
   works with the caller's own credentials —
   [`integrations/broker-example/`](../../integrations/broker-example/) is the
   smallest one, `integrations/mealie/` a complete one.
4. **A third language.** The dashboard is fully localised in English and
   Italian, with a linter in CI that fails on a missing key. Adding a language
   is a JSON file and an entry in the picker; [`docs/i18n.md`](../i18n.md) §4
   is the procedure. What is *not* localised, deliberately, is API error text:
   it is diagnostics, and it is English. The agents answer in the language
   of the person (English unless `ASSIST_LANG` says otherwise).
5. **Tests.** Offline suites — no network, no database, no containers — cover
   the auth and scope resolvers, the connector registry, the ingest pipeline,
   the RAG search path, brain-assist and every agent. Still bare: most
   ingestors other than Nextcloud, the multi-layer fusion behind `/v1/ask`, and
   everything whose semantics belong to PostgreSQL — queue leases, advisory
   locks, `websearch_to_tsquery` — which needs a container to mean anything.
6. **Documentation of real deployments.** [`docs/deploy/`](../deploy/) covers
   reverse proxies, OIDC providers and backup/restore, written by reading the
   code rather than by operating a cluster: every claim cites a file, and every
   procedure nobody has run says so. Corrections from someone who *has* run
   them are worth more than new sections.

See [CONTRIBUTING.md](../../CONTRIBUTING.md) for the practical details.
