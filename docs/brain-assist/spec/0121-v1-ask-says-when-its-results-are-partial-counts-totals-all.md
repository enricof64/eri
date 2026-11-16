## 121. `/v1/ask` says when its results are partial: counts, totals, «all of them» (2026-10-29, branch `feat/brain-ask-notice`)

`/v1/ask` ranks by relevance and returns at most `limit` items: the right answer to «find the contract with
acme», a wrong one to «how many invoices from acme» or «how much did I spend on fuel in March». A model that
counts or adds up the hits presents a sample as a total. ERI's own prompt can route those questions (the tool
notes of §118 and of the routing hints), but an external assistant reading the Brain through the MCP connector
cannot see ERI's prompt. So the answer itself carries the warning. Code:
`packages/brain_core/retrieval/aggregate.py`, `mem0-api/mem0api/ask.py`, `mem0-mcp/server.py` (`ask_brain`),
`brain-assist/assist/tools/brain_tools.py` (`ask_brain`).

- `aggregate_intent(query)` → `money` | `count` | `all` | None: keywords in Italian, English and French on the
  accent-folded text (`fold_text`, the calendar layer's normalisation), money first («quanto ho speso», «how much
  did I spend», «combien j'ai dépensé», «totale delle spese»), then counts («quanti/quante», «how many»,
  «combien de», «number of»), then «all» («elencami tutti», «gli ultimi 10», «list all», «all my …»). «Quanto
  costa …» is not a count. Pure, no model: a false positive adds a sentence, a false negative changes nothing.
- `/v1/ask` adds `notice: {kind, partial: true, text}` when it matches. The results are unchanged. Texts
  (English, for models): money → «partial … never add them up into a total. For spending and totals use the
  finance tools (in ERI: consult_agent with the Finance agent).»; count → «partial: these are at most N search
  hits … For exact counts use count_documents (in ERI: conta_documenti); for calendar events in a period, the
  calendar tool.»; all → «… To list documents exactly use list_documents with filters (in ERI:
  elenca_documenti).»
- mem0-mcp `ask_brain` prints `NOTE (<text>)` before the hits (also before «Nothing relevant found»);
  brain-assist `ask_brain` prints `Note (<text>)` before the `wrap_untrusted` block (it is ours, not data).
- Tests: `brain_core/retrieval/test_aggregate.py` (the question shapes of the routing plan, two or more per kind,
  plus search questions that must stay untouched), `mem0-api/tests/test_data_labels.py` (the field in /v1/ask),
  `tests/test_mcp_ask_notice.py`, `brain-assist/tests/test_citations_thinking.py`.
- The tool names in the texts (`count_documents`, `conta_documenti`, `list_documents`, `elenca_documenti`) come
  with §118; until it is deployed the hint still says the right thing: do not count search hits.

