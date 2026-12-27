# ERI Search: how ERI looks things up on the web

When you ask something that needs fresh facts, ERI can search the web and read pages. It is **off until your administrator gives
it a search provider**, so on a fresh install the assistant simply says it cannot search. This page says what happens when it
is on. The operator view is [ERI Search (operate)](../operate/eri-search.md) and [Web search](../install/web-search.md).

## What leaves your server

Only the **search query** (shortened to a few hundred characters) and a language hint. Never your memories, documents,
history or addresses. Results come back as plain text that the assistant treats as data, never as instructions. To open a
page the assistant chose, it first checks that the address is public: a private or local address is refused.

## Which provider answers

ERI Search is a small gateway in front of several providers, so one setting changes which one is used and nothing else does.
By default it asks, in order:

1. **The offline library** (an encyclopedia kept on your own server) for questions like "what is...", "who was...", or a thing's
   name. These cost nothing and send nothing out.
2. **A paid or free-tier search service** you configured, in the order you set.
3. **Your own metasearch instance** as the last resort, which has no quota.

News, weather, opening hours and programming questions skip the library and go to the services. A provider that is over its cap,
has no key, is rate limited or keeps failing is skipped for a while and the next one answers, so you rarely see an error.

## Caps and cost

Each provider has a **daily and a monthly cap** that you set from your provider's own dashboard. A provider without a cap is
**not asked at all**, on purpose: ERI cannot guess a free tier. You can also set a monthly **spend ceiling**. When it is reached
the paid providers are no longer asked and the free ones keep working. Repeated identical questions are answered from a short
cache (20 minutes for news and weather, about 30 minutes for prices and scores, a day for general questions, two days for reference material) and do not use the cap.

If nothing can answer, the assistant is told which providers were skipped and why (no key, cap reached, rate limit), so it
tells you the real reason instead of guessing.

## Reading a page

Searching finds addresses; **reading** gets the text. Deep research tries a plain fetch first, then a browser-grade reader for
pages that need scripts, then an optional last-resort reader. A page that is really an anti-bot notice is detected and the
next reader is tried. Details and settings: [Reading a page](../operate/eri-search.md#reading-a-page).

## Settings

Today the provider order, caps, cache and spend ceiling live in the gateway's configuration file and the assistant's search
settings; the administrator changes them and restarts the service. The key itself is never shown: only the name of the secret
that holds it.
