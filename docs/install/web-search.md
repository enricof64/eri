# Web search

*Design: SPEC §830.5.*

ERI can search the web (`web_search`, deep research). It is **off** until you give it a
provider. Pick one with `WEB_SEARCH_PROVIDER` in `brain-assist.env` and restart
(`docker compose up -d brain-assist`).

| `WEB_SEARCH_PROVIDER` | Needs | Account | Where the query goes |
|---|---|---|---|
| `searxng` | `SEARXNG_URL` (the `search` / `full` profile sets it) | none | your own SearXNG, which asks public engines |
| `brave` | `BRAVE_API_KEY` | yes | Brave Search API |
| `tavily` | `TAVILY_API_KEY` | yes | Tavily API |
| `exa` | `EXA_API_KEY` | yes | Exa API |
| `eri-search` | `ERI_SEARCH_URL` (+ `ERI_SEARCH_TOKEN` unless its network is allow-listed) | no | the [ERI Search gateway](../operate/eri-search.md), which applies the provider chain, caps and cache itself. Off unless named here |

Unset keeps the old rule: SearXNG when `SEARXNG_URL` is set, otherwise search is off. An unknown
name turns web search off (Settings → Features shows it as missing); a typo never falls back to another engine.

```
# brain-assist.env
WEB_SEARCH_PROVIDER=brave
BRAVE_API_KEY=<your key>
```

Keys live in the environment of brain-assist only. They are sent in a request header, never in a
URL, and never written to a log or an error message.

## Free tiers and cost

These change often. **Verify the current limits at the source before you rely on them.**
Figures below were read on 2026-12-02.

| Provider | Free allowance | Paid | Source |
|---|---|---|---|
| Brave Search API | no free plan; $5 of credits every month, a credit card is required | $5 per 1,000 searches, 50 requests/s | <https://api-dashboard.search.brave.com/documentation/pricing> |
| Tavily | 1,000 credits a month, no card; a basic search is 1 credit | $0.008 per credit beyond the plan | <https://docs.tavily.com/documentation/api-credits> |
| Exa | $10 of credits for a new account, reset monthly, no card | from $4 per 1,000 searches (more with page contents) | <https://exa.ai/pricing> |
| SearXNG | free (your machine, about 512 MB) | none | the `search` profile |

When the provider answers 429 (rate limit) or its quota is used up, ERI tells the model not to retry
and to say it could not search; it does not ask the provider again for a minute.

## What leaves your machine

Only the **search query** (cut to 400 characters) and, where the API has one, a language hint.
Never your history, memories, documents or URLs. The query is written by the model, so ask
yourself whether you are comfortable with that provider reading it; SearXNG has the same
property towards the engines it queries. Results are treated as untrusted text: they are
fenced as data for the model and cannot give it instructions. `read_url`, the tool that opens
a URL the model chose, keeps its own egress rules: it is withheld from unattended runs that can
read private data.

The caller lookup (`phone_spam_lookup`) deliberately keeps using **only** your own SearXNG: a phone
number is never sent to a hosted provider.

## Why not X?

- **Scraping Google or Bing**, or an HTML scraper of any search engine: not offered. It breaks
  their terms and breaks without notice.
- **Serper** (google.serper.dev): its own terms describe the data as «web-scraped», it is sold to
  businesses only and it is not affiliated with Google. Left out for that reason; the provider layer
  (`brain-assist/assist/websearch.py`) takes a new provider as one function if you want it.
- Providers with no stable documented API or no free tier or key route are left out.

Adding a provider: one entry in `_PROVIDERS`, one `_<name>` function mapping its answer to
`title / url / content`, and the mocked-HTTP tests in `brain-assist/tests/test_websearch_providers.py`.

## Chain with budgets

For several hosted providers with a monthly budget each, and SearXNG as the last resort, use
`WEB_SEARCH_CHAIN=brave,tavily,exa,searxng` with `WEB_SEARCH_CAPS=brave:1000,tavily:900,exa:900` (check your provider
dashboard for the allowance of your plan). Details and an example:
[configuration](../operate/configuration.md#web-search-chain), SPEC §931.

## Fallback provider

To keep answering when your main provider returns nothing or is down, name a second one in `WEB_SEARCH_FALLBACK`
(for example SearXNG as the primary and `tavily` as the fallback), optionally with `WEB_SEARCH_FALLBACK_MONTHLY_CAP`
to protect a free tier. The query then goes to that hosted provider only when the primary found nothing. Details:
[configuration](../operate/configuration.md#web-search-fallback), SPEC §931.

## Public search after a private read

Once a turn has read private data (mail, calendar, documents, memories...), `web_search` and `read_url` are refused for
the rest of the turn: the query text could carry a name or a number out of what was read. That guard stays.
With `PUBLIC_SEARCH_SUBAGENT=1` the assistant also gets `public_web_search`, which searches the public web through a
gate written in code (`brain-assist/assist/public_search.py`), not in the prompt:

- **Clean room.** The call runs no model and sees no mail, memory, document or earlier message: it takes one query string,
  asks the search service (and its shared cache, whose keys hold no user) and returns the rows as untrusted data.
  It does not lift the guard for `read_url`, the browser or `web_search`.
- **Always refused**: addresses (also spelled out or with look-alike characters), phone-, card- and account-like numbers,
  long digit runs, keys and tokens, links with parameters, blobs, queries over 160 characters or 14 words.
- **Sent at once** when every capitalised word, every domain name and every number (years and numbers up to three digits
  excepted) in the query also appears in the person's own messages of this conversation, and no word that only a tool
  result of this turn contained (in any letter case) is in it.
- **Otherwise nothing is sent**: the answer is `needs_approval` with the exact text. The chat shows a Yes/No card (the
  same card as the mail and upload confirmations) and the assistant says "I can search: ... - reply yes". Only a later
  message that is a clear yes sends exactly that text; an approval in the same turn is refused. The assistant may
  instead retry with a more generic query, which the gate checks again.
- **Limits**: `PUBLIC_SEARCH_PER_TURN` (3) and `PUBLIC_SEARCH_PER_DAY` (30). One audit line per decision
  (`allowed`, `needs_approval`, `rejected`, a reason code, a hash and a length; never the text).


Known limits: a word from a block that reached the model without a tool call (prefetched memories, agent knowledge) is only
checked by the capitalised-word rule, and only snippets come back, because `read_url` stays refused. A one-tap approve button in the apps is a follow-up: today the existing confirmation card does the job.
