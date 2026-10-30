// Sezione Cerca — README.md §"Cerca" + UI refactor plan §4.2, §8.4.
//
// Tre regole di localizzazione, tutte visibili qui sotto:
//   1. ogni letterale che legge una persona passa da `t()`, chiave `tab.cerca.*`;
//   2. `t()` non fa escaping, quindi in HTML è sempre `escHtml(t(...))`;
//   3. quello che ha scritto l'*utente* (`h.text`) non si traduce mai, si scappa.
//
// PERCHÉ QUESTA SEZIONE NON È PIÙ UNA LISTA DI RISULTATI E BASTA
// --------------------------------------------------------------
// `POST /v1/ask/answer` (mem0-api, fatto il 30/07) manda in SSE prima le FONTI
// complete e poi la sintesi, token a token. Quel contratto è la ragione per cui
// la card «RISPOSTA SINTETIZZATA» smette di essere «subordinata a un endpoint
// che non c'è» (§8.4): il ripiego — conteggio, tempo e chip di provenienza — non
// è un ramo di codice separato che nessuno prova mai, è ciò che l'interfaccia ha
// già disegnato quando la sintesi tarda o non arriva affatto.
//
// TEMPI MISURATI contro l'endpoint, su qualche decina di query di prova. Sono
// il motivo di ogni stato di attesa di questo file, non un'ipotesi:
//   · `sources`     1,9 – 4,3 s dal via (retrieval; il collo di bottiglia è il
//                   cross-encoder di rerank, che gira su CPU)
//   · `thinking`    +0,24 – 0,62 s dopo `sources`
//   · primo `delta` 13,3 – 18,8 s dal via — cioè lo stato "pensa" dura DIECI-
//                   QUINDICI secondi, non i pochi che si immaginerebbero: Gemma
//                   4 31B è un modello di ragionamento e il monologo precede la
//                   risposta. È lo stato più lungo della sezione, quindi è
//                   quello che deve essere fatto bene.
//   · `error` con `reason: "empty_answer"`: circa una volta su sei. Il budget di
//                   token finisce nel ragionamento e `content` esce vuoto.
//                   La distribuzione conta più della media: su una domanda
//                   le cui fonti NON contengono la risposta,
//                   è successo una volta su due — cioè il modello che ragiona senza
//                   concludere è correlato alle domande a cui il retrieval non
//                   sa rispondere. È un percorso caldo, non un caso limite, e per
//                   questo ha un testo suo che non somiglia a un guasto.
//
// SCOSTAMENTO DALLA SPECIFICA, dichiarato: il design mostra «240 ms» accanto al
// conteggio. Su questo stack sono irraggiungibili — misurato: 1,9-4,3 s. Qui si
// mostra il `took_ms` vero che l'endpoint manda. Un tempo inventato, in una
// interfaccia che esiste per esporre i tempi, è peggio di nessun tempo.
import { escHtml, empty, orb, icon } from '../ui.js';
import { state } from '../app.js';
import { t, n, d } from '../i18n.js';
import { scopeHeaders } from '../space-state.js';

// Deve combaciare con `AskAnswerRequest.synth_limit` lato server: è il numero di
// estratti che finiscono davvero nel prompt, e quindi il sottoinsieme su cui le
// chip di provenienza dicono il vero. Mandarlo esplicito invece di fidarsi del
// default significa che se il default cambia, la card non inizia a mentire.
const SYNTH_LIMIT = 8;
const RETRIEVE_LIMIT = 18;

// Ordine delle chip: quello del design («tutti i layer, memorie, documenti,
// journal, grafo, task, persone»), seguito dai layer che il design non elenca ma
// che `/v1/ask` restituisce comunque. Elencarli tutti è deliberato: una chip
// mancante non nasconderebbe una chip, nasconderebbe dei risultati, e una
// ricerca che tace su un layer è peggio di una chip in più.
const LAYER_ORDER = ['memory', 'document', 'journal', 'graph', 'task', 'crm',
                     'knowledge', 'coding_session', 'finance'];

// Il layer arriva dall'API come identificatore ('coding_session'): è vocabolario
// dell'interfaccia, non contenuto dell'utente, quindi si traduce — ma su chiave
// derivata e con ripiego sul valore grezzo, così un layer nuovo lato server
// compare comunque invece di sparire.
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
let hits = [];            // le fonti dell'ultima query, complete
let took = 0;             // `took_ms` dell'evento `sources`, quello vero
let layer = '*';          // chip di filtro attiva
let ctrl = null;          // AbortController della richiesta SSE in corso

export async function init(el) {
  // app.js ricrea il contenitore a ogni cambio di sezione e i listener muoiono
  // con lui, ma `ctrl` è di modulo e sopravvive: chi lascia Cerca mentre la
  // sintesi sta arrivando lascerebbe in corso una generazione da quindici
  // secondi su una GPU condivisa, che scriverebbe in nodi già staccati dal DOM.
  ctrl?.abort();
  ctrl = null;

  // La colonna a 920px, i raggi, l'alone e i colori dei layer stanno in
  // css/components.css: sono valori che dipendono dal tema o da uno stato
  // (:focus-within, :hover), e §2.3 dice che quelli non possono stare inline.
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
  // Nessun debounce sull'input, e la rimozione è voluta. Ogni battuta qui costa
  // 2-4 secondi di retrieval *più* una generazione da quindici secondi su una
  // GPU condivisa con gli altri servizi. Il debounce a 400 ms andava bene per
  // `/v1/ask`, che era solo retrieval; con la sintesi attaccata significherebbe
  // una generazione buttata a ogni parola scritta. La ricerca parte su Invio —
  // che è anche ciò che il design suggerisce, mettendo il conteggio dei
  // risultati come meta del campo e non come suggerimento continuo.
  el.querySelector('#ask-form').addEventListener('submit', e => { e.preventDefault(); run(input.value); });
  input.addEventListener('input', () => { if (!input.value.trim() && !ctrl) { reset(); cardEl.hidden = true; metaEl.textContent = ''; showSuggestions(); } });
  el.addEventListener('click', e => {
    const sug = e.target.closest('[data-suggest]');
    if (!sug) return;
    input.value = sug.dataset.suggest;
    run(input.value);
  });
  // Un clic su un riferimento [n] della sintesi porta alla card corrispondente.
  // Delegato sul contenitore perché il corpo della risposta viene riscritto a
  // ogni `delta`: un listener attaccato a un link non sopravviverebbe al token
  // successivo.
  root.addEventListener('click', onCiteClick);
  filtersEl.addEventListener('click', onFilterClick);
  if (matchMedia('(min-width: 900px)').matches) input.focus();
}

// ── ciclo di una query ───────────────────────────────────────────────────────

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
  // Lo stato di attesa sta sulla card, non è uno spinner al posto dei risultati:
  // i 2-4 secondi del retrieval sono l'unico momento in cui non si sa ancora
  // nulla, e tenere lì la card già impaginata evita il salto di layout che
  // arriverebbe quando `sources` la fa comparire dal nulla.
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
      if (mine !== ctrl) return;          // una query più recente ha preso il posto
      if (ev.type === 'sources') {
        setOrb('idle');
        took = ev.took_ms | 0;
        hits = ev.results || [];
        renderSources();
        if (!hits.length) { cardEl.hidden = true; return; }
        // `thinking` arriva 0,2-0,6 s dopo `sources`, ma non è garantito dal
        // contratto («zero o più volte»): l'etichetta va cambiata qui, o su un
        // modello che non ragiona la card resterebbe con «Cerco…» addosso mentre
        // il retrieval è già finito.
        ansBodyEl.innerHTML = dots(t('tab.cerca.answer_thinking'));
      } else if (ev.type === 'delta' && ev.text) {
        answer += ev.text;
        ansBodyEl.innerHTML = answerHtml(answer);
      } else if (ev.type === 'done') {
        // Si riparte da `ev.answer` e non dai delta accumulati: il server lo
        // manda già ripulito (`.strip()`), ed è l'unica versione che coincide
        // con quella su cui il modello ha chiuso.
        if (ev.answer) ansBodyEl.innerHTML = answerHtml(ev.answer);
        else fallback(ev.reason);
        return;
      } else if (ev.type === 'error') {
        fallback(ev.reason);
        return;
      }
    }
    // Flusso finito senza `done` né `error`: contratto violato, o connessione
    // caduta a metà generazione. Con le fonti già a schermo il ripiego è lo
    // stesso; senza questo ramo la card resterebbe a pulsare per sempre.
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

/** Legge un `Response` SSE e produce gli oggetti `data:` uno alla volta. */
async function* sse(res, mine) {
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let carry = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    // Seconda rete oltre all'abort in init(): se la card non è più nel documento
    // la sezione è stata smontata per una via che non passa da init() (un
    // ricaricamento della lingua, un errore di un'altra scheda), e continuare a
    // leggere terrebbe vivo il generatore per nulla.
    if (mine !== ctrl || !cardEl.isConnected) { reader.cancel(); return; }
    carry += dec.decode(value, { stream: true });
    const lines = carry.split('\n');
    // L'ultimo pezzo può essere una riga a metà: resta nel carry, altrimenti si
    // perde un token ogni volta che un confine di chunk TCP cade dentro un JSON.
    carry = lines.pop();
    for (const line of lines) {
      if (!line.startsWith('data:')) continue;
      try { yield JSON.parse(line.slice(5)); } catch { /* riga di keep-alive o commento */ }
    }
  }
}

// ── card della sintesi ───────────────────────────────────────────────────────

/** Puntini che pulsano + etichetta: lo stato di attesa credibile che i dieci-
 *  quindici secondi di ragionamento richiedono. `sb-pulse` e i tre ritardi
 *  stanno in components.css. */
function dots(label) {
  return `<span class="cerca-dots" aria-hidden="true"><i></i><i></i><i></i></span>
    <span class="cerca-dots-label">${escHtml(label)}</span>`;
}

/**
 * Il ripiego di §8.4 — e deliberatamente NON un errore.
 *
 * `empty_answer` non è un guasto: le fonti sono a schermo, complete e ordinate,
 * e il modello ha solo speso il budget a ragionare. Raccontarlo con le stesse
 * parole di un fallimento di rete insegnerebbe a diffidare di una card che nel
 * resto dei casi funziona. Il `reason` tecnico resta visibile per gli altri
 * casi, perché lì una diagnosi serve: `llm_unconfigured` e `llm_unreachable` si
 * risolvono, `empty_answer` no — si riprova.
 */
function fallback(reason) {
  const text = (reason === 'empty_answer' || !reason)
    ? t('tab.cerca.answer_empty')
    : t('tab.cerca.answer_off', { reason });
  ansBodyEl.innerHTML = `<p class="ans-fallback">${escHtml(text)}</p>`;
}

/**
 * Testo della sintesi → HTML.
 *
 * Un solo passaggio, in quest'ordine, e l'ordine È la sicurezza: si scappa tutto
 * per primo, e solo dopo si reintroducono i due soli costrutti ammessi. Non
 * esiste modo per il modello — né per una fonte che lo abbia influenzato — di
 * far comparire un tag che non sia `<b>` o l'ancora costruita qui.
 *
 *   1. `**dato**` → `<b>`. Il design vuole «`<b>` sui dati chiave» e il modello
 *      emette grassetto Markdown: il grassetto del design esiste già, va
 *      tradotto, non inventato.
 *   2. `[3]` → ancora alla card corrispondente. Il prompt di sistema del server
 *      CHIEDE le citazioni numerate, e misurate arrivano in due forme, `[1][3]`
 *      e `[2], [3]`: senza questo passaggio finiscono a schermo come rumore fra
 *      parentesi quadre invece che come il collegamento alla fonte che sono.
 *      Solo per gli indici che esistono davvero: un `[12]` allucinato su otto
 *      estratti resta testo, non diventa un link rotto.
 */
function answerHtml(text) {
  let h = escHtml(text).replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
  const max = Math.min(hits.length, SYNTH_LIMIT);
  h = h.replace(/\[(\d{1,2})\]/g, (m, i) => {
    const k = Number(i);
    if (k < 1 || k > max) return m;
    // `escHtml(String(k))` ripetuto tre volte su un numero è un no-op, e resta
    // comunque: la regola di §3.4 è che in contesto HTML si scappa sempre, e
    // un'eccezione «tanto è un numero» è il precedente da cui poi passa una
    // stringa. Ripetuto e non messo in una variabile perché ui-lint riconosce
    // solo un `${…}` che *inizia* con escHtml(): una variabile già scappata gli
    // è indistinguibile da una non scappata, ed è giusto che sia così.
    return `<a class="ans-cite" href="#cerca-hit-${escHtml(String(k))}"` +
           ` data-cite="${escHtml(String(k))}"` +
           ` title="${escHtml(t('tab.cerca.cite_label', { n: k }))}">${escHtml(String(k))}</a>`;
  });
  // Concatenato e non interpolato: `h` è HTML costruito deliberatamente sopra,
  // ed è l'unico posto del file dove entra markup che non venga da escHtml().
  // Interpolarlo lo renderebbe indistinguibile dai casi in cui NON va fatto —
  // che è anche il motivo per cui ui-lint conta i `${…}` non scappati.
  return '<p>' + h + '</p>';
}

function onCiteClick(e) {
  const a = e.target.closest('.ans-cite');
  if (!a) return;
  e.preventDefault();
  // Una chip di filtro attiva può aver nascosto la card citata, e seguire il
  // riferimento a una card che non c'è darebbe un salto a vuoto: il filtro si
  // apre da sé. Il riferimento vince sul filtro perché è l'ultima cosa che
  // l'utente ha chiesto.
  if (layer !== '*') { layer = '*'; renderFilters(); renderList(); }
  const card = root.querySelector(`#cerca-hit-${a.dataset.cite}`);
  if (!card) return;
  card.scrollIntoView({ block: 'center', behavior: 'smooth' });
  card.classList.remove('hit--flash');
  // Doppio requestAnimationFrame: togliere e rimettere la classe nello stesso
  // frame non riavvia l'animazione, il browser non vede mai il DOM senza.
  requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add('hit--flash')));
}

// ── fonti: meta, chip di filtro, chip di provenienza, lista ──────────────────

function renderSources() {
  // Il tempo è quello vero dell'endpoint, non i «240 ms» del mockup. `n()` per
  // il separatore delle migliaia: «3 055 ms» si legge, «3055» no.
  metaEl.textContent = t('tab.cerca.results_count', { count: hits.length }) +
    ' · ' + t('tab.cerca.took', { ms: n(took) });
  if (!hits.length) { listEl.innerHTML = empty(t('tab.cerca.no_results')); return; }

  // Le due file di chip NON sono la stessa informazione, ed è il motivo per cui
  // il design ne chiede due. Il filtro conta TUTTI i risultati recuperati; la
  // provenienza conta solo i primi `SYNTH_LIMIT`, che sono gli unici che il
  // modello ha visto. Scrivere «4 memorie» sotto la sintesi contando anche le
  // memorie che non le sono state passate sarebbe attribuire una fonte a torto.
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

/** Conteggi per layer nell'ordine del design; i layer assenti non compaiono. */
function counts(rows) {
  const by = new Map();
  for (const h of rows) by.set(h.layer, (by.get(h.layer) || 0) + 1);
  const known = LAYER_ORDER.filter(k => by.has(k));
  // Un layer che il server introduce domani e che LAYER_ORDER non conosce va in
  // coda invece di scomparire: quella lista è un ordine di preferenza, non una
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

  // `rank_score` è la fusione RRF, l'unico numero comparabile fra layer. Lo
  // `score` grezzo NON lo è: misurato sulla stessa query, 0,57 per una memoria
  // (cosine), 1,5 per un contatto e 6,0 per un arco del grafo — mostrarlo come
  // «↑ 6,00» direbbe che l'arco è dieci volte più pertinente della memoria, che
  // è falso. Qui si mostra il rapporto col risultato migliore, che è l'unica
  // cosa interpretabile: 1,00 è il primo, e la scala scende da lì.
  //
  // SCOSTAMENTO: il design mostra «↑ 0.94» come se fosse una confidenza. In
  // questa pipeline una confidenza non esiste, e lo scarto fra il primo e
  // l'ultimo di una RRF è per costruzione piccolo (misurato: 0,0673 → 0,0625 su
  // otto risultati, cioè 1,00 → 0,93). Va letto come ordine e non come
  // probabilità: è quello che dice il `title`.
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

/** Taglia il passaggio a 400 caratteri su un confine di parola. */
function clip(s) {
  s = String(s || '');
  if (s.length <= 400) return s;
  const cut = s.slice(0, 400);
  const sp = cut.lastIndexOf(' ');
  return (sp > 320 ? cut.slice(0, sp) : cut) + '…';
}

/**
 * Ultimo passaggio sulla lista già assemblata e già scappata: ripristina i SOLI
 * `<mark>` con cui la ricerca full-text di Postgres circonda i termini trovati.
 *
 * PERCHÉ serve: `ts_headline` restituisce i passaggi con l'evidenziazione dentro
 * il testo, e `escHtml` — giustamente — li mostrava letterali. Il risultato
 * misurato il 30/07 sul layer `knowledge`: «Contain<mark>e</mark>r IP
 * Rol<mark>e</mark> caddy…», cioè un passaggio illeggibile per ogni singola «e»
 * della query. Non è un difetto di questa sezione — è di `/v1/ask`, che
 * evidenzia anche le lettere sciolte — ma questa è la sezione dove si vede.
 *
 * PERCHÉ è sicuro: si opera su una stringa in cui ogni `<`, `>`, `"`, `'` e `&`
 * è già entità, e si de-scappano esattamente due sequenze fisse, senza
 * attributi. L'unico effetto collaterale possibile è che una memoria contenente
 * alla lettera «<mark>» venga vista come evidenziazione: un tag senza attributi
 * né contenuto eseguibile, prezzo giusto per la leggibilità.
 *
 * PERCHÉ non è dentro l'interpolazione: ui-lint conta come non-scappato ogni
 * `${…}` che non inizi per `escHtml(`/`t(`, e avrebbe ragione — sarebbe l'unico
 * punto da cui l'HTML potrebbe rientrare senza che si veda. Un passaggio unico
 * sull'HTML finito è verificabile leggendo una riga; cinquanta interpolazioni
 * «quasi sicure» non lo sono.
 */
function unmark(html) {
  return html.replace(/&lt;mark&gt;/g, '<mark>').replace(/&lt;\/mark&gt;/g, '</mark>');
}

export function refresh() {
  const i = document.getElementById('ask-input');
  if (i?.value) run(i.value);
}
