## 132. The project is the unit; a space is for sharing (2026-10-29, branch `feat/spaces-docs`)

The decision behind §126–§131 is [ADR 0008](../../adr/0008-the-project-is-the-unit.md); the person-facing
explanation, including installations with several people, is
[`docs/guide/spaces-and-projects.md`](../../guide/spaces-and-projects.md) (Italian:
`spaces-and-projects.it.md`). In short:

| Rule | Where |
|---|---|
| A project lives in one space; the space is a property of the project | ADR 0008 |
| «Nuovo progetto» goes to the person's projects space (`projects_space`, else auto) | §126, §127 |
| The server derives the space from the project / chat folder / conversation a request names; a disagreeing `X-Brain-Space` is a 409 | §128 |
| A move is not stuck on idle ERI Code sessions | §129 |
| One list of projects in every client; labels only with 2+ spaces | §130, §95.10 |
| «Modalità Lavoro» is a per-device lens; no remembered active space, no switcher | §131 |
| Work-space isolation unchanged; only tools reading no personal data may join `SPACE_TOOLS` | §46, §54, §133 |

The space switcher of `docs/design/spaces-and-work.md` §7.1 is marked superseded there.

