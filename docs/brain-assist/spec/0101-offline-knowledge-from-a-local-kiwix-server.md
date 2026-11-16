## 101. Offline knowledge from a local Kiwix server (2026-10-27, branch `feat/kiwix-tool`)

ERI answered encyclopedic and technical questions from the model's memory, and sometimes invented them. A local
kiwix-serve 3.x (Wikipedia, Stack Exchange sites, DevDocs, Arch Wiki, iFixit, medicine, travel, dictionary ZIMs)
now backs two read-only tools. Module: brain-assist `tools/kiwix.py`.

- Optional add-on, off by default: the tools are registered only when `KIWIX_URL` is set (e.g.
  `http://kiwix:8080`); unset or empty = they do not exist, the model never sees them and the prompt does not
  change. There is no default URL in code.
- `cerca_wiki(query, fonte?, limite=5)`: full-text search (`/search?...&format=xml`, 10 s). `fonte` is a book,
  a family (`wikipedia`, `stackoverflow`, `stackexchange`, `devdocs`, `linux`, `medicina`, `viaggi`,
  `dizionario`, `riparazioni`, `libri`, `matematica`) or a substring of a book name (`docker`, `python`).
  Families are resolved against the OPDS catalog (`/catalog/v2/entries`, cached 10 min); the book id passed to
  the search is the one in the entry's `/content/<id>` link, not `<name>`. No `fonte` = Wikipedia + Stack
  Exchange + DevDocs. Result: title, book, path, short snippet.
- `leggi_wiki(percorso, max_chars=8000)`: the article (`/content/<path>`, 15 s) as text, headings as `#`, code
  blocks fenced, scripts/navigation dropped, truncated (500-20000).
- Both are external content (`untrusted="kiwix"`), in `PUBLIC_TOOLS` (no private data, only the local server),
  at the end of `CANONICAL` (with Kiwix on, the cached prefix changes once). Unreachable server = one short line, the turn goes on.
- The descriptions tell the model to look up stable facts here before answering from memory, and to keep
  `web_search` for news, recent events, prices and schedules.
- ERI Code (code-runner) has its own Pi toolset and does not get these tools.

