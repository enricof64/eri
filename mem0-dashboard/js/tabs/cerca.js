// SPDX-License-Identifier: AGPL-3.0-only
// Cerca section — README.md §"Cerca" + UI refactor plan §4.2, §8.4.
//
// Three localization rules, all visible below:
//   1. every literal a person reads goes through `t()`, key `tab.cerca.*`;
//   2. `t()` does no escaping, so in HTML it is always `escHtml(t(...))`;
//   3. what the *user* wrote (`h.text`) is never translated, only escaped.
//
// WHY THIS SECTION IS NO LONGER JUST A LIST OF RESULTS
// --------------------------------------------------------------
// `POST /v1/ask/answer` (mem0-api, done on 30/07) sends over SSE first the complete
// SOURCES and then the synthesis, token by token. That contract is the reason why
// the «RISPOSTA SINTETIZZATA» card stops being «subordinate to an endpoint that
// doesn't exist» (§8.4): the fallback — count, time and provenance chips — is
// not a separate code branch nobody ever tests, it is what the interface has
// already drawn when the synthesis is late or doesn't arrive at all.
//
// TIMINGS MEASURED against the endpoint, over a few dozen test queries. They are
// the reason for every wait state in this file, not a guess:
//   · `sources`     1.9 – 4.3 s from the start (retrieval; the bottleneck is the
//                   rerank cross-encoder, which runs on CPU)
//   · `thinking`    +0.24 – 0.62 s after `sources`
//   · first `delta` 13.3 – 18.8 s from the start — i.e. the "thinking" state lasts
//                   TEN TO FIFTEEN seconds, not the few one would imagine: Gemma
//                   4 31B is a reasoning model and the monologue precedes the
//                   answer. It is the longest state in the section, so it is
//                   the one that has to be done well.
//   · `error` with `reason: "empty_answer"`: about one time in six. The token
//                   budget runs out in the reasoning and `content` comes out empty.
//                   The distribution matters more than the average: on a question
//                   whose sources do NOT contain the answer,
//                   it happened one time in two — i.e. the model reasoning
//                   without concluding is correlated with the questions the
//                   retrieval cannot answer. It is a hot path, not an edge case, and
//                   that is why it has its own text that doesn't look like a failure.
//
// DEVIATION FROM THE SPEC, declared: the design shows «240 ms» next to the
// count. On this stack that is unreachable — measured: 1.9-4.3 s. Here we
// show the real `took_ms` that the endpoint sends. An invented time, in an
// interface that exists to expose timings, is worse than no time.
import { escHtml, empty, orb, icon } from '../ui.js';
import { state } from '../app.js';
import { t, n, d } from '../i18n.js';
import { scopeHeaders } from '../space-state.js';

// Must match `AskAnswerRequest.synth_limit` on the server side: it is the number of
// excerpts that actually end up in the prompt, and therefore the subset on which the
// provenance chips tell the truth. Sending it explicitly instead of trusting the
// default means that if the default changes, the card doesn't start to lie.
const SYNTH_LIMIT = 8;
const RETRIEVE_LIMIT = 18;

// Chip order: the design's («all layers, memories, documents,
// journal, graph, tasks, people»), followed by the layers the design doesn't list but
// that `/v1/ask` returns anyway. Listing them all is deliberate: a missing
// chip wouldn't hide a chip, it would hide results, and a search
// that is silent about a layer is worse than one chip too many.
const LAYER_ORDER = ['memory', 'document', 'journal', 'graph', 'task', 'crm',
                     'knowledge', 'coding_session', 'finance'];

// The layer comes from the API as an identifier ('coding_session'): it is interface
// vocabulary, not user content, so it gets translated — but on a derived key and with a
// fallback to the raw value, so a new layer on the server side
// still shows up instead of disappearing.
const layerName = key => t(`layer.${key}`, null, key);

// Redesign 2026-10 (DESIGN.md §4 «Cerca»): each layer has an icon and a dot
// tone — Memorie lilac, Documenti aqua, Journal amber, Grafo grey; the
// others stay neutral.
const LAYER_STYLE = {
  memory: ['neurology', 'lilac'], document: ['description', 'aqua'], journal: ['menu_book', 'amber'],
  graph: ['hub', ''], task: ['task_alt', ''], crm: ['group', ''], knowledge: ['article', ''],
  coding_session: ['terminal', ''], finance: ['account_balance_wallet', ''],
};
const layerIcon = k => (LAYER_STYLE[k] || ['label'])[0];
const layerTone = k => (LAYER_STYLE[k] || ['', ''])[1];
// Suggestions shown while the field is empty: PROMPTS, not facts.
const SUGGESTIONS = ['decided', 'expires', 'who', 'spending'];

let root, metaEl, filtersEl, cardEl, ansMetaEl, ansBodyEl, ansProvEl, listEl;
let hits = [];            // the complete sources of the last query
let took = 0;             // `took_ms` dell'evento `sources`, quello vero
let layer = '*';          // active filter chip
let ctrl = null;          // AbortController della richiesta SSE in corso

export async function init(el) {
  // app.js recreates the container on every section change and the listeners die
  // with it, but `ctrl` is module-level and survives: whoever leaves Cerca while the
  // synthesis is arriving would leave a fifteen-second generation running
  // on a shared GPU, which would write into nodes already detached from the DOM.
  ctrl?.abort();
  ctrl = null;

  // The 920px column, the radii, the halo and the layer colors live in
  // css/components.css: they are values that depend on the theme or on a state
  // (:focus-within, :hover), and §2.3 says those cannot be inline.
  el.innerHTML = `
    <section class="cerca" aria-label="${escHtml(t('tab.cerca.region'))}">
      <form class="cerca-field" id="ask-form" role="search">
        <span class="cerca-orb" aria-hidden="true">${orb(40, { nohalo: true, core: 0.6 })}</span>
        <input id="ask-input" class="cerca-input" type="search"
               placeholder="${escHtml(t('tab.cerca.placeholder'))}"
               autocomplete="off" spellcheck="false"
               aria-label="${escHtml(t('tab.cerca.input_label'))}">
        <button type="submit" class="cerca-go" aria-label="${escHtml(t('tab.cerca.go'))}">${icon('arrow_forward', { size: 20 })}</button>
      </form>
      <div class="cerca-meta" id="ask-meta" role="status" aria-live="polite"></div>
      <div class="cerca-filters" id="ask-filters" role="group"
           aria-label="${escHtml(t('tab.cerca.filters_label'))}"></div>
      <article class="ans" id="ask-answer" hidden>
        <header class="ans-head">
          <span class="ans-mark" aria-hidden="true">${orb(24, { nohalo: true })}</span>
          <h2 class="ans-label">${escHtml(t('tab.cerca.answer_label'))}</h2>
          <span class="ans-meta" id="ans-meta"></span>
        </header>
        <div class="ans-body" id="ans-body" aria-live="polite"></div>
        <footer class="ans-prov" id="ans-prov" hidden></footer>
      </article>
      <div id="ask-results"></div>
    </section>`;
  root = el;
  metaEl = el.querySelector('#ask-meta');
  filtersEl = el.querySelector('#ask-filters');
  cardEl = el.querySelector('#ask-answer');
  ansMetaEl = el.querySelector('#ans-meta');
  ansBodyEl = el.querySelector('#ans-body');
  ansProvEl = el.querySelector('#ans-prov');
  listEl = el.querySelector('#ask-results');
  showSuggestions();

  const input = el.querySelector('#ask-input');
  // No debounce on the input, and the removal is intentional. Every keystroke here costs
  // 2-4 seconds of retrieval *plus* a fifteen-second generation on a
  // GPU shared with the other services. The 400 ms debounce was fine for
  // `/v1/ask`, which was retrieval only; with the synthesis attached it would mean
  // a generation thrown away on every word typed. The search starts on Enter —
  // which is also what the design suggests, putting the result count
  // as the field's meta and not as a continuous hint.
  el.querySelector('#ask-form').addEventListener('submit', e => { e.preventDefault(); run(input.value); });
  input.addEventListener('input', () => { if (!input.value.trim() && !ctrl) { reset(); cardEl.hidden = true; metaEl.textContent = ''; showSuggestions(); } });
  el.addEventListener('click', e => {
    const sug = e.target.closest('[data-suggest]');
    if (!sug) return;
    input.value = sug.dataset.suggest;
    run(input.value);
  });
  // A click on a [n] reference in the synthesis leads to the matching card.
  // Delegated on the container because the answer body is rewritten on every
  // `delta`: a listener attached to a link wouldn't survive the next
  // token.
  root.addEventListener('click', onCiteClick);
  filtersEl.addEventListener('click', onFilterClick);
  if (matchMedia('(min-width: 900px)').matches) input.focus();
}

// ── lifecycle of a query ─────────────────────────────────────────────────────

async function run(q) {
  q = (q || '').trim();
  ctrl?.abort();
  reset();
  if (q.length < 3) {
    ctrl = null;
    cardEl.hidden = true;
    if (q) listEl.innerHTML = empty(t('tab.cerca.min_chars'));
    else showSuggestions();
    return;
  }
  setOrb('thinking');
  // The wait state lives on the card, it is not a spinner in place of the results:
  // the 2-4 seconds of retrieval are the only moment when nothing is known yet,
  // and keeping the card already laid out there avoids the layout jump that
  // would happen when `sources` makes it appear out of nowhere.
  cardEl.hidden = false;
  metaEl.textContent = t('tab.cerca.searching');
  ansBodyEl.innerHTML = dots(t('tab.cerca.searching'));

  ctrl = new AbortController();
  const mine = ctrl;
  let answer = '';
  try {
    const res = await fetch('/api/v1/ask/answer', {
      method: 'POST', signal: mine.signal,
      // a work space's archive chosen in the section names its space (SPEC §131)
      headers: { 'Content-Type': 'application/json', ...scopeHeaders(state.user) },
      body: JSON.stringify({ query: q, user_id: state.user, include_shared: true,
                             limit: RETRIEVE_LIMIT, synth_limit: SYNTH_LIMIT }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    for await (const ev of sse(res, mine)) {
      if (mine !== ctrl) return;          // a more recent query has taken over
      if (ev.type === 'sources') {
        setOrb('idle');
        took = ev.took_ms | 0;
        hits = ev.results || [];
        renderSources();
        if (!hits.length) { cardEl.hidden = true; return; }
        // `thinking` arrives 0.2-0.6 s after `sources`, but it is not guaranteed by the
        // contract («zero or more times»): the label has to be changed here, or on a
        // model that doesn't reason the card would stay stuck on «Cerco…» while
        // the retrieval is already finished.
        ansBodyEl.innerHTML = dots(t('tab.cerca.answer_thinking'));
      } else if (ev.type === 'delta' && ev.text) {
        answer += ev.text;
        ansBodyEl.innerHTML = answerHtml(answer);
      } else if (ev.type === 'done') {
        // We restart from `ev.answer` and not from the accumulated deltas: the server
        // already sends it cleaned (`.strip()`), and it is the only version that matches
        // the one the model ended on.
        if (ev.answer) ansBodyEl.innerHTML = answerHtml(ev.answer);
        else fallback(ev.reason);
        return;
      } else if (ev.type === 'error') {
        fallback(ev.reason);
        return;
      }
    }
    // Stream ended with neither `done` nor `error`: contract violated, or connection
    // dropped mid-generation. With the sources already on screen the fallback is the
    // same; without this branch the card would keep pulsing forever.
    if (mine === ctrl) fallback(answer ? null : 'stream_truncated');
  } catch (e) {
    if (e.name === 'AbortError' || mine !== ctrl) return;
    setOrb('error');
    setTimeout(() => setOrb('idle'), 2400);
    cardEl.hidden = true;
    metaEl.textContent = '';
    listEl.innerHTML = empty(t('tab.cerca.error', { message: e.message }));
  }
}

function setOrb(mode) {
  const o = root && root.querySelector('.cerca-orb eri-orb');
  if (o) o.setAttribute('mode', mode);
}

/** «Prova a chiedere»: example questions while the field is empty. */
function showSuggestions() {
  if (!listEl) return;
  listEl.innerHTML = `<div class="cerca-sug"><div class="cerca-sug-label">${escHtml(t('tab.cerca.try'))}</div>`
    + SUGGESTIONS.map(k => {
      const q = t(`tab.cerca.suggest.${k}`);
      return `<button type="button" class="cerca-sug-row" data-suggest="${escHtml(q)}">${icon('search', { size: 17 })}<span>${escHtml(q)}</span></button>`;
    }).join('') + '</div>';
}

function reset() {
  hits = []; took = 0; layer = '*';
  filtersEl.textContent = '';
  ansMetaEl.textContent = '';
  ansProvEl.hidden = true;
  ansProvEl.textContent = '';
  listEl.textContent = '';
}

/** Reads an SSE `Response` and yields the `data:` objects one at a time. */
async function* sse(res, mine) {
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let carry = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    // Second safety net besides the abort in init(): if the card is no longer in the document,
    // the section was unmounted by a path that doesn't go through init() (a
    // language reload, an error in another tab), and continuing to
    // read would keep the generator alive for nothing.
    if (mine !== ctrl || !cardEl.isConnected) { reader.cancel(); return; }
    carry += dec.decode(value, { stream: true });
    const lines = carry.split('\n');
    // The last piece may be a half line: it stays in the carry, otherwise
    // we lose a token every time a TCP chunk boundary falls inside a JSON.
    carry = lines.pop();
    for (const line of lines) {
      if (!line.startsWith('data:')) continue;
      try { yield JSON.parse(line.slice(5)); } catch { /* riga di keep-alive o commento */ }
    }
  }
}

// ── synthesis card ───────────────────────────────────────────────────────────

/** Pulsing dots + label: the credible wait state that the ten-
 *  to fifteen-second reasoning requires. `sb-pulse` and the three delays
 *  live in components.css. */
function dots(label) {
  return `<span class="cerca-dots" aria-hidden="true"><i></i><i></i><i></i></span>
    <span class="cerca-dots-label">${escHtml(label)}</span>`;
}

/**
 * The §8.4 fallback — and deliberately NOT an error.
 *
 * `empty_answer` is not a failure: the sources are on screen, complete and ordered,
 * and the model simply spent its budget on reasoning. Describing it in the same
 * words as a network failure would teach people to distrust a card that in the
 * rest of the cases works. The technical `reason` stays visible for the other
 * cases, because there a diagnosis is useful: `llm_unconfigured` and `llm_unreachable`
 * can be fixed, `empty_answer` cannot — you retry.
 */
function fallback(reason) {
  const text = (reason === 'empty_answer' || !reason)
    ? t('tab.cerca.answer_empty')
    : t('tab.cerca.answer_off', { reason });
  ansBodyEl.innerHTML = `<p class="ans-fallback">${escHtml(text)}</p>`;
}

/**
 * Synthesis text → HTML.
 *
 * A single pass, in this order, and the order IS the security: everything is escaped
 * first, and only afterwards are the only two allowed constructs reintroduced. There
 * is no way for the model — or for a source that influenced it — to
 * make appear a tag that is not `<b>` or the anchor built here.
 *
 *   1. `**data**` → `<b>`. The design wants «`<b>` on key data» and the model
 *      emits Markdown bold: the design's bold already exists, it has to be
 *      translated, not invented.
 *   2. `[3]` → anchor to the matching card. The server's system prompt
 *      ASKS for numbered citations, and measured they arrive in two forms, `[1][3]`
 *      and `[2], [3]`: without this pass they end up on screen as square-bracket
 *      noise instead of the link to the source that they are.
 *      Only for indexes that really exist: a hallucinated `[12]` among eight
 *      excerpts stays text, it doesn't become a broken link.
 */
function answerHtml(text) {
  let h = escHtml(text).replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
  const max = Math.min(hits.length, SYNTH_LIMIT);
  h = h.replace(/\[(\d{1,2})\]/g, (m, i) => {
    const k = Number(i);
    if (k < 1 || k > max) return m;
    // `escHtml(String(k))` repeated three times on a number is a no-op, and it stays
    // anyway: the rule of §3.4 is that in an HTML context you always escape, and
    // an exception «it's only a number» is the precedent from which a string
    // later slips through. Repeated and not put in a variable because ui-lint only recognizes
    // a `${…}` that *starts* with escHtml(): an already-escaped variable is
    // indistinguishable to it from an unescaped one, and rightly so.
    return `<a class="ans-cite" href="#cerca-hit-${escHtml(String(k))}"` +
           ` data-cite="${escHtml(String(k))}"` +
           ` title="${escHtml(t('tab.cerca.cite_label', { n: k }))}">${escHtml(String(k))}</a>`;
  });
  // Concatenated and not interpolated: `h` is HTML deliberately built above,
  // and it is the only place in the file where markup that doesn't come from escHtml() enters.
  // Interpolating it would make it indistinguishable from the cases where that must NOT be done —
  // which is also why ui-lint counts the unescaped `${…}`.
  return '<p>' + h + '</p>';
}

function onCiteClick(e) {
  const a = e.target.closest('.ans-cite');
  if (!a) return;
  e.preventDefault();
  // An active filter chip may have hidden the cited card, and following the
  // reference to a card that isn't there would be a jump to nothing: the filter
  // opens by itself. The reference wins over the filter because it is the last thing
  // the user asked for.
  if (layer !== '*') { layer = '*'; renderFilters(); renderList(); }
  const card = root.querySelector(`#cerca-hit-${a.dataset.cite}`);
  if (!card) return;
  card.scrollIntoView({ block: 'center', behavior: 'smooth' });
  card.classList.remove('hit--flash');
  // Double requestAnimationFrame: removing and re-adding the class in the same
  // frame doesn't restart the animation, the browser never sees the DOM without it.
  requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add('hit--flash')));
}

// ── sources: meta, filter chips, provenance chips, list ──────────────────────

function renderSources() {
  // The time is the endpoint's real one, not the mockup's «240 ms». `n()` for
  // the thousands separator: «3 055 ms» is readable, «3055» is not.
  metaEl.textContent = t('tab.cerca.results_count', { count: hits.length }) +
    ' · ' + t('tab.cerca.took', { ms: n(took) });
  if (!hits.length) { listEl.innerHTML = empty(t('tab.cerca.no_results')); return; }

  // The two rows of chips are NOT the same information, and that is why
  // the design asks for two. The filter counts ALL the retrieved results; the
  // provenance counts only the first `SYNTH_LIMIT`, which are the only ones the
  // model saw. Writing «4 memorie» under the synthesis while also counting the
  // memories that weren't passed to it would be attributing a source wrongly.
  const used = hits.slice(0, SYNTH_LIMIT);
  ansMetaEl.textContent = t('tab.cerca.answer_meta',
    { count: used.length, total: hits.length });
  root.querySelector('.ans-label').textContent = t('tab.cerca.answer_sources', { count: used.length });
  ansProvEl.innerHTML =
    `<span class="ans-prov-label">${escHtml(t('tab.cerca.answer_prov_label'))}</span>` +
    counts(used).map(([k, c]) => `<span class="prov-chip" data-layer="${escHtml(k)}">` +
      `<span class="tdot" data-tone="${escHtml(layerTone(k))}" aria-hidden="true"></span>${escHtml(layerName(k))}<b>${escHtml(n(c))}</b></span>`).join('');
  ansProvEl.hidden = false;

  renderFilters();
  renderList();
}

/** Per-layer counts in the design's order; absent layers don't appear. */
function counts(rows) {
  const by = new Map();
  for (const h of rows) by.set(h.layer, (by.get(h.layer) || 0) + 1);
  const known = LAYER_ORDER.filter(k => by.has(k));
  // A layer that the server introduces tomorrow and that LAYER_ORDER doesn't know goes at the
  // end instead of disappearing: that list is an order of preference, not an
  // allowlist.
  const rest = [...by.keys()].filter(k => !LAYER_ORDER.includes(k));
  return [...known, ...rest].map(k => [k, by.get(k)]);
}

function renderFilters() {
  const chip = (key, label, count, on) =>
    `<button type="button" class="filter-chip${on ? ' active' : ''}"` +
    ` data-layer="${escHtml(key)}" aria-pressed="${on ? 'true' : 'false'}">` +
    `<span class="tdot" data-tone="${escHtml(key === '*' ? 'ink' : layerTone(key))}" aria-hidden="true"></span>` +
    `${escHtml(label)}<b>${escHtml(n(count))}</b></button>`;
  filtersEl.innerHTML =
    chip('*', t('tab.cerca.filter_all'), hits.length, layer === '*') +
    counts(hits).map(([k, c]) => chip(k, layerName(k), c, layer === k)).join('');
}

function onFilterClick(e) {
  const b = e.target.closest('.filter-chip');
  if (!b) return;
  layer = b.dataset.layer;
  renderFilters();
  renderList();
}

function renderList() {
  const rows = layer === '*' ? hits : hits.filter(h => h.layer === layer);
  if (!rows.length) { listEl.innerHTML = empty(t('tab.cerca.no_results')); return; }

  // `rank_score` is the RRF fusion, the only number comparable across layers. The raw
  // `score` is NOT: measured on the same query, 0.57 for a memory
  // (cosine), 1.5 for a contact and 6.0 for a graph edge — showing it as
  // «↑ 6,00» would say the edge is ten times more relevant than the memory, which
  // is false. Here we show the ratio to the best result, which is the only
  // interpretable thing: 1,00 is the first, and the scale goes down from there.
  //
  // DEVIATION: the design shows «↑ 0.94» as if it were a confidence. In
  // this pipeline a confidence doesn't exist, and the gap between the first and
  // the last of an RRF is by construction small (measured: 0.0673 → 0.0625 over
  // eight results, i.e. 1.00 → 0.93). It must be read as an order and not as a
  // probability: that is what the `title` says.
  const top = rows.reduce((m, h) => Math.max(m, h.rank_score || 0), 0);
  const scoreTitle = t('tab.cerca.score_label');

  // Rows in one card (DESIGN.md §4): icon, title, snippet, «layer · score».
  listEl.innerHTML = '<div class="hits">' + unmark(rows.map(h => {
    const i = hits.indexOf(h) + 1;
    const cited = i <= SYNTH_LIMIT;
    const rel = top ? (h.rank_score || 0) / top : 0;
    const metaBits = [layerName(h.layer), rel ? n(rel, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '',
      h.date ? d(h.date, { dateStyle: 'medium' }) : ''].filter(Boolean).join(' · ');
    return `<article class="hit" data-layer="${escHtml(h.layer)}"${cited ? ` id="cerca-hit-${i}"` : ''}>
      ${icon(layerIcon(h.layer), { size: 19, cls: 'hit-icon' })}
      <div class="hit-main">
        ${h.meta?.title ? `<h3 class="hit-title">${escHtml(h.meta.title)}</h3>` : ''}
        <p class="hit-text">${escHtml(clip(h.text))}</p>
        <div class="hit-meta">${cited ? `<span class="hit-idx" title="${escHtml(t('tab.cerca.excerpt_label', { n: i }))}">${escHtml(n(i))}</span>` : ''}
          <span class="tdot" data-tone="${escHtml(layerTone(h.layer))}" aria-hidden="true"></span>
          <span title="${escHtml(scoreTitle)}">${escHtml(metaBits)}</span>
          ${h.user_id && h.user_id !== state.user ? `<span class="sbadge">${escHtml(t('tab.cerca.shared_badge'))}</span>` : ''}</div>
      </div>
    </article>`;
  }).join('')) + '</div>';
}

/** Truncates the passage to 400 characters on a word boundary. */
function clip(s) {
  s = String(s || '');
  if (s.length <= 400) return s;
  const cut = s.slice(0, 400);
  const sp = cut.lastIndexOf(' ');
  return (sp > 320 ? cut.slice(0, sp) : cut) + '…';
}

/**
 * Last pass over the already-assembled and already-escaped list: restores ONLY the
 * `<mark>` tags with which Postgres full-text search surrounds the terms found.
 *
 * WHY it is needed: `ts_headline` returns the passages with the highlighting inside
 * the text, and `escHtml` — rightly — displayed them literally. The result
 * measured on 30/07 on the `knowledge` layer: «Contain<mark>e</mark>r IP
 * Rol<mark>e</mark> caddy…», i.e. an unreadable passage for every single «e»
 * in the query. It is not a defect of this section — it is `/v1/ask`'s, which
 * also highlights loose letters — but this is the section where it shows.
 *
 * WHY it is safe: we operate on a string in which every `<`, `>`, `"`, `'` and `&`
 * is already an entity, and we un-escape exactly two fixed sequences, with no
 * attributes. The only possible side effect is that a memory containing
 * a literal «<mark>» is seen as highlighting: a tag with no attributes
 * and no executable content, a fair price for readability.
 *
 * WHY it is not inside the interpolation: ui-lint counts as unescaped every
 * `${…}` that doesn't start with `escHtml(`/`t(`, and it would be right — it would be the only
 * point from which HTML could re-enter without it being visible. A single pass
 * over the finished HTML can be verified by reading one line; fifty "almost
 * safe" interpolations cannot.
 */
function unmark(html) {
  return html.replace(/&lt;mark&gt;/g, '<mark>').replace(/&lt;\/mark&gt;/g, '</mark>');
}

export function refresh() {
  const i = document.getElementById('ask-input');
  if (i?.value) run(i.value);
}
