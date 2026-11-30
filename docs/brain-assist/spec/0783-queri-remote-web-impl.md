## 783. QuERI remote session, web: implementation log (2026-11-30, branch `feat/queri-remote-p1-web`)

Phase 1c of SPEC §771, kept in its own section so the PRs of §771 never conflict on one file.


`mem0-dashboard/js/chat/code-cli.js`, `code-ui.js`, `nginx.conf`, `locales/{en,it}.json`. The viewer of a mirrored CLI session becomes a chat screen of a driven session: the SSE stream (`EventSource`, resumes by itself with `Last-Event-ID`; the 3 s poll takes over if the stream cannot be had), a state chip (running, idle, waiting for you, offline), the composer, Stop, ERI Code's four modes with its own confirmation for Semi-auto and Full-auto (`auto_confirmed`), approval cards (Yes, Yes for this session, No, with a local countdown), and «Disconnect» (the revoke). A machine that still speaks the read-only protocol keeps the §580 composer. The nginx allowlist gains `…/stream` and `…/machines/m_<id>/requests`. This PR's allowlist test needs the routes of the server PR (a): it is green once that is merged.
