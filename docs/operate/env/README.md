[Index](../README.md)

# Environment variables by area

[`configuration.md`](../configuration.md) and [`.env.example`](../../../.env.example) cover the settings
an operator is expected to change. The pages in this folder cover **every other variable** the stack
reads, grouped by the part of the system that reads it. Each page opens with a short introduction of
the area and lists its variables in tables with three columns: `Variable`, `Default` and
`What it does`. The default is the one in the code, checked when the page was written.

| Page | Area |
|---|---|
| [assist-security-and-stores.md](assist-security-and-stores.md) | brain-assist: state stores and their paths, token files, secret rotation, messaging limits, the secretary store, owner identity. |
| [assist-tuning.md](assist-tuning.md) | brain-assist: background workers, timeouts, budgets, previews, camera, speech and evaluation knobs. |
| [ingest.md](ingest.md) | Ingest: connector schedule, retention windows, distillation limits, media, OCR, vision and speech endpoints. |
| [brain-api-and-core.md](brain-api-and-core.md) | Brain API, RAG API, shared core features, REST auth limits, the models catalogue, the repository graph tooling. |
| [integrations.md](integrations.md) | The finance, health and chef agents, capture, the bridges, calendar sync and the browser agent. |
| [mail-client.md](mail-client.md) | ERI Mail: the core switches (client, writes, send, import, contacts, invitations, events, watch, JMAP) and where a mailbox may connect. |
| [code-sandbox.md](code-sandbox.md) | ERI Code runner, the Docker proxy and the attachment gate (antivirus). |
| [host-scripts-and-ci.md](host-scripts-and-ci.md) | Host scripts (guards, insights, wiki import) and the variables GitHub Actions provides. |
| [compose-and-tests.md](compose-and-tests.md) | Variables only compose interpolates or a third-party container reads, and test-only knobs. |

## Rules

- **A new variable is documented in the same pull request.** Add a row to the page of its area. If it
  is a setting that people are expected to change, add a commented example to `.env.example` as well.
- The check is `python3 scripts/env-audit.py --check` (also in `scripts/precheck.sh` and CI). It counts a
  variable as documented when its exact name appears in `.env.example` or in a tracked Markdown page.
- A variable with no reader left in the code is deleted, not documented.
- The complete generated list (class, readers, compose usage) is described in
  [`configuration.md`](../configuration.md#complete-variable-list-generated).
