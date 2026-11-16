## 103. ERI Code: offline programming docs from the local Kiwix server (2026-10-27, branch `feat/code-kiwix`)

ERI Code guessed API signatures, error meanings and server commands from the model's memory. The same local
kiwix-serve as §101 now backs two read-only tools of the eri-coding MCP (module `eri-coding-mcp/kiwix.py`, a
standalone port of brain-assist `tools/kiwix.py`: same catalog parsing, family mapping and HTML→text).

- Optional add-on, off by default: registered only when `KIWIX_URL` is set on the `eri-coding-mcp` service
  (e.g. `http://kiwix:8080`); unset = the tools do not exist and the guide does not mention them. No default
  URL in code. That service lists its environment explicitly, so the variable goes in its `environment`.
- `search_offline_docs(query, source?, limit=5)`: full-text search, book ids taken from the catalog entry's
  `/content/<id>` link (dated), 1-10 results. Default set = programming and server books only: Stack Overflow,
  Super User, Server Fault, Unix & Linux, Ask Ubuntu, Security SE, Android SE, Arch Wiki, every `devdocs_*`.
  `source` = a family (`stackoverflow`, `stackexchange`, `devdocs`, `linux`, `archlinux`) or a book; any other
  catalog book (e.g. `wikipedia`) only when named explicitly, never by default.
- `read_offline_doc(path, max_chars=8000)`: the page as text, headings and code blocks kept, 500-20000 chars.
- Content is external: successful answers are wrapped in `<external-content source="kiwix" …>` like the
  external ticket text of §67. Errors and an unreachable server are one short line, never an exception.
- Both tools go through the coding owner gate like the rest of the server.
- ERI Code reaches them two ways. Sandbox sessions: two Pi tools `docs_search` / `docs_read`
  (`eri-pi/core/src/runner/gate.ts`) over the read-only `eri.graph` bridge of §28.4 (`code-runner` `graph.py`
  ops `docs_search` / `docs_read`, also read-only in planning). If the MCP has no `KIWIX_URL` the bridge answers
  "offline docs are not enabled". Full-access sessions: the direct MCP tools `eri-coding_search_offline_docs` /
  `eri-coding_read_offline_doc` through the egress proxy (§83.3); their read verbs pass the policy without a tap.
  eri-coding stays a private server for the exfiltration guard of §83.2.
- Nothing new crosses the sandbox boundary: the sandbox talks to the runner, the runner (or the egress proxy)
  to the MCP, and only the MCP talks to Kiwix.

