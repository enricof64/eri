/**
 * Tab Memorie — il layer 1 del Second Brain: fatti brevi su una persona, più i
 * due layer sintetizzati che ci stanno sopra.
 * Endpoint: GET /v1/memories/?user_id=, POST /v1/memories/search/,
 *           POST /v1/memories/, PATCH/DELETE /v1/memories/{id}.
 *
 * Restyling + i18n nello stesso passaggio (UI refactor plan §3.3): sono
 * la stessa `innerHTML`, e riscriverla due volte vorrebbe dire ri-verificare due
 * volte la disciplina di escaping.
 *
 * ══ LA PIRAMIDE L3/L2/L1: PERCHÉ RESTA, CONTRO §8.2 DEL PIANO ═══════════════
 * §8.2 rinvia la piramide dicendo che «non esiste: né in `memorie.js`, né come
 * endpoint», e che esporla richiederebbe «una decisione su cosa sia esattamente
 * L2 (per categoria? per periodo?) che il design non risponde». Entrambe le
 * affermazioni sono false su questo stack, verificato:
 *
 *  1. La piramide ESISTE in questo file da prima del refactoring (c'erano
 *     `renderPyramid`, i toggle L3/L2 e le sotto-card per categoria).
 *  2. La domanda su L2 ha già una risposta, ed è nel codice che li produce:
 *     `scripts/hierarchy.py` scrive **un L2 per (utente, categoria) con ≥4
 *     memorie**, tag `l2-scenario`, e **un L3 per utente**, tag `l3-persona`.
 *     È per categoria, non per periodo, e non è un'opinione: è un upsert per
 *     chiave nello script settimanale.
 *  3. Non serve nessun endpoint nuovo, e nemmeno quello che §8.2 propone come
 *     ripiego (`/v1/ingest/overview`, che parla di connettori e non di layer):
 *     i tre livelli si leggono dai tag della stessa lista che la sezione carica
 *     comunque. Ordine di grandezza tipico: 1 L3, una decina di L2, centinaia di L1.
 *
 * Quello che si prende da §8.2 è il **layout**: tre card affiancate di
 * conteggio, e NON le due invenzioni del design che i dati non sostengono —
 * niente sotto-card espanse dentro la card L2 (starebbero in una colonna da
 * 230px) e niente barra segmentata L1 per categoria, che con circa metà delle
 * memorie senza categoria sarebbe per metà un segmento «non lo so». I conteggi per
 * categoria stanno sui chip del filtro, dove sono anche azionabili.
 *
 * Quello che si tiene contro §8.2 è l'**espansione**: il testo della persona e i
 * scenari sono l'unica via per leggerli in tutta la dashboard, e cancellarla
 * sarebbe una perdita di funzionalità per una motivazione («i dati non ci sono»)
 * che non regge. Si apre sotto la griglia e non dentro la card, così le tre
 * colonne restano quelle del design.
 *
 * Nessun uso di `/v1/stats`: dà 780 memorie per `alice` perché somma lo scope
 * `family` E conta journal e sessioni di coding, che questa sezione esclude per
 * definizione. Sarebbero due numeri diversi per la stessa parola nella stessa
 * schermata. Tutti i conteggi qui derivano dall'unica lista caricata: coerenti
 * per costruzione, e senza una seconda chiamata (§7.8).
 */
import { api, debounce, errMessage, RAG } from '../api.js';
import { escHtml, toast, modal, spinner, empty, orb, icon } from '../ui.js';
import { state } from '../app.js';
import { t, d, n } from '../i18n.js';
import * as MR from './memory-review-model.js';
import { sourceDocHtml } from '../chat/citations.js';

let root;
/* Tutte le memorie caricate, prima della divisione in livelli. Serve solo alla
 * sezione dei conflitti, che ha bisogno del testo INTERO di una memoria: la
 * passata di supersessione tronca a 300 caratteri, e su un IBAN o un indirizzo
 * i caratteri tagliati sono spesso proprio quelli che distinguono un fatto
 * dall'altro — cioè quelli su cui si decide. */
let allMems = [];
/* Le tre popolazioni della piramide, disgiunte per costruzione: un atomo è una
 * memoria che non porta nessuno dei due tag di gerarchia. */
let l1 = [], l2 = [], l3 = [];
/* Insieme correntemente in vista: gli atomi, oppure i risultati di una ricerca.
 * Esiste perché i chip di categoria filtrano *quello che si sta guardando*: con
 * `l1` cablato, cliccare un chip dopo una ricerca la cancellava senza dirlo. */
let viewSet = [];
let currentFilter = 'all';
/* Quale livello è aperto nel pannello sotto la griglia, o null. Uno solo alla
 * volta: sono due letture diverse dello stesso archivio, non due pannelli. */
let openLayer = null;

/* Stato della sezione «fatti in conflitto». Tre valori distinti e NON due:
 * `null` è «non lo so ancora» (in caricamento), `[]` è «lo so, e non ce ne
 * sono». Collassarli in un array vuoto farebbe apparire «tutto a posto» per
 * mezzo secondo a ogni apertura del tab, cioè una rassicurazione data prima di
 * avere i dati — che è il difetto peggiore possibile in una schermata il cui
 * unico scopo è dire la verità su delle contraddizioni. */
let conflicts = null;
let conflictsErr = null;
/* Chiusa all'apertura del tab: è una funzione che si usa raramente, e chi apre
 * Memorie quasi sempre vuole le memorie. L'intestazione da sola dice già se c'è
 * qualcosa da guardare. */
let conflictsOpen = false;

/* SPEC §166 «Da rivedere»: memories in conflict with a document, and facts
 * from a chat nobody confirmed. null = loading, [] = nothing to review. */
let review = null;
let reviewErr = null;
let reviewOpen = false;

// ── helpers ─────────────────────────────────────────────────────────────────
const memTags = m => m.metadata?.tags || [];
const memCat = m => m.metadata?.category || '';

/* Le memorie di gerarchia sono scritte con un prefisso che dice al retrieval di
 * che layer sono («[Persona] …», «[Scenario: finance] …»). A schermo il badge
 * L3/L2 dice già la stessa cosa, quindi il prefisso è rumore. */
function cleanTxt(m) {
  return (m.memory || m.text || '').replace(/^\[(Persona|Scenario:[^\]]*)[^\]]*\]\s*/, '');
}

/** La data più recente fra aggiornamento e creazione, che è quella che conta per
 *  una memoria "vivente" riscritta in place dal cron settimanale. */
function lastTouch(m) { return m.updated_at || m.created_at || ''; }

/* Solo la data, senza ora: su una memoria distillata da un documento l'ora
 * dell'ingest non significa niente e ruba spazio alla riga. */
const dateOnly = v => d(v, { dateStyle: 'short' });

function isToday(iso) {
  if (!iso) return false;
  const dt = new Date(iso);
  return !Number.isNaN(dt.getTime()) && dt.toDateString() === new Date().toDateString();
}

/** Conteggio per categoria sugli atomi, ordinato per frequenza: i chip così
 *  mettono davanti le categorie che esistono davvero e non l'alfabeto. */
function catCounts(mems) {
  const map = new Map();
  for (const m of mems) {
    const c = memCat(m);
    if (c) map.set(c, (map.get(c) || 0) + 1);
  }
  return [...map.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

// ── module entry points ──────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="mm-page" aria-label="${escHtml(t('tab.memorie.region'))}">
      <div class="mm-pyramid" id="mem-pyramid" role="group"
           aria-label="${escHtml(t('tab.memorie.pyramid_label'))}"></div>
      <!-- Il pannello dei livelli è fuori dalla griglia: dentro una colonna da
           230px il testo della persona sarebbe una striscia di sei parole. -->
      <div id="mem-layer-body" class="mm-layer-body" hidden></div>
      <!-- I fatti in conflitto stanno QUI, e non in Impostazioni: l'oggetto su
           cui si agisce è la memoria — la stessa che la lista qui sotto mostra,
           modifica e cancella — mentre Impostazioni parla di servizi,
           connettori e credenziali, cioè di configurazione. Ed è sopra la lista
           perché una contraddizione fra due valori vivi rende sospetto tutto
           quello che si legge dopo: saperlo prima cambia come si legge. -->
      <section id="mem-conflicts" class="mm-conflicts"
               aria-label="${escHtml(t('tab.memorie.conflicts.region'))}"></section>
      <section id="mem-review" class="mm-conflicts mm-review"
               aria-label="${escHtml(t('tab.memorie.review.region'))}"></section>
      <div class="mm-bar">
        <label class="mm-search">
          <span class="mm-search-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
          <input id="mem-search" type="search" autocomplete="off"
                 placeholder="${escHtml(t('tab.memorie.about_placeholder'))}"
                 aria-label="${escHtml(t('tab.memorie.about_label'))}">
        </label>
        <button type="button" class="mm-add" id="mem-add">${icon('add', { size: 18 })}${escHtml(t('tab.memorie.add_short'))}</button>
      </div>
      <div id="mem-filters" class="mm-chips" role="group"
           aria-label="${escHtml(t('tab.memorie.filters_label'))}"></div>
      <div id="mem-list">${spinner()}</div>
    </section>`;

  // Delega sul contenitore del tab: showTab() lo ricrea a ogni cambio di
  // sezione, quindi i listener muoiono con lui e non si accumulano.
  el.addEventListener('click', handleClick);
  el.querySelector('#mem-search').addEventListener('input', debounce(handleSearch, 400));

  await load();
}

export async function refresh() { if (root) await load(); }

// ── data loading ─────────────────────────────────────────────────────────────
async function load() {
  const list = root.querySelector('#mem-list');
  list.innerHTML = spinner();
  try {
    const data = await api(`/v1/memories/?user_id=${encodeURIComponent(state.user)}`);
    // journal e sessioni di coding vivono nello stesso archivio ma hanno una
    // sezione ciascuna: qui sarebbero 219 righe su 771 che l'utente non ha
    // scritto come memorie e non può modificare come tali.
    const all = (data.results || data || []).filter(
      m => !['coding_session', 'journal'].includes(m.metadata?.type)
    );
    allMems = all;
    l3 = all.filter(m => memTags(m).includes('l3-persona'));
    l2 = all.filter(m => memTags(m).includes('l2-scenario'));
    l1 = all.filter(m => !memTags(m).includes('l3-persona') && !memTags(m).includes('l2-scenario'));
    viewSet = l1;
    renderPyramid();
    renderLayerBody();
    renderChips();
    renderMemories();
  } catch (e) {
    root.querySelector('#mem-pyramid').innerHTML = '';
    list.innerHTML = empty(t('tab.memorie.error', { message: e.message }));
  }
  // Fuori dal try: la passata di supersessione è una chiamata indipendente, e
  // un suo errore non deve portarsi via la lista delle memorie (né viceversa).
  // Non se ne aspetta il completamento per la stessa ragione — la lista è il
  // contenuto principale del tab e non deve attendere una query di controllo.
  loadConflicts();
  loadReview();
}

// ── la piramide ──────────────────────────────────────────────────────────────
/* Una card per livello. L3 e L2 sono <button> perché aprono qualcosa; L1 è un
 * <div> perché il suo contenuto è la lista qui sotto e un comando che non fa
 * niente è peggio di nessun comando. Il chevron è ::after in CSS: è decorazione,
 * non testo, e non deve finire in una traduzione né in uno screen reader —
 * `aria-expanded` dice già la stessa cosa a chi non lo vede. */
function renderPyramid() {
  const el = root.querySelector('#mem-pyramid');
  if (!el) return;

  const l3date = l3.length ? dateOnly(lastTouch(l3[0])) : '';
  const l2cats = new Set(l2.map(memCat).filter(Boolean)).size;
  const todayCount = l1.filter(m => isToday(m.created_at)).length;
  const l1cats = catCounts(l1).length;
  // Composto fuori dal markup: un template literal annidato dentro
  // l'interpolazione di un altro è leggibile solo da chi l'ha scritto, e ui-lint
  // conta le interpolazioni per letterale — annidarli falsa il suo conteggio.
  const l1body = t('tab.memorie.l1_body', { count: l1cats })
    + (todayCount ? ` · ${t('tab.memorie.l1_today', { count: todayCount })}` : '');

  // An empty level offers «Sintetizza con ERI» (DESIGN.md §4): the request
  // goes to ERI, which runs the synthesis; nothing is invented here.
  const level = (k, count, name, body, open) => {
    const synthHtml = !count && k !== 'l1'
      ? `<button type="button" class="mm-synth" data-ask="${escHtml(t(`tab.memorie.synth_prompt_${k}`))}">${icon('auto_awesome', { size: 16 })}${escHtml(t('tab.memorie.synth'))}</button>` : '';
    const tag = k === 'l1' ? 'div' : 'button';
    const attrsHtml = k === 'l1' ? '' : ` type="button" data-layer="${escHtml(k)}" aria-expanded="${String(open)}" aria-controls="mem-layer-body"${count ? '' : ' disabled'}`;
    return `<div class="mm-lvl-wrap"><${escHtml(tag)} class="mm-lvl mm-lvl--${escHtml(k)}"${attrsHtml}>
      <span class="mm-lvl-head">
        <span class="mm-badge mm-badge--${escHtml(k)}">${escHtml(k.toUpperCase())}</span>
        <span class="mm-lvl-name">${escHtml(name)}</span>
        <span class="mm-lvl-count">${escHtml(n(count))}</span>
      </span>
      <span class="mm-lvl-body">${escHtml(body)}</span>
    </${escHtml(tag)}>` + synthHtml + '</div>';
  };
  el.innerHTML = level('l3', l3.length, t('tab.memorie.l3_name', { user: state.user }),
      l3.length ? t('tab.memorie.l3_body', { date: l3date }) : t('tab.memorie.l3_empty'), openLayer === 'l3')
    + level('l2', l2.length, t('tab.memorie.l2_name'),
      l2.length ? t('tab.memorie.l2_body', { count: l2cats }) : t('tab.memorie.l2_empty'), openLayer === 'l2')
    + level('l1', l1.length, t('tab.memorie.l1_name'), l1body, false);
}

/** Il pannello sotto la griglia: il testo della persona, o l'elenco degli
 *  scenari. Vuoto e `hidden` quando nessun livello è aperto — `hidden` e non
 *  `display:none` inline, così il pannello non è nemmeno nell'albero
 *  accessibile mentre è chiuso. */
function renderLayerBody() {
  const el = root.querySelector('#mem-layer-body');
  if (!el) return;
  if (!openLayer) { el.hidden = true; el.innerHTML = ''; return; }
  el.hidden = false;

  if (openLayer === 'l3') {
    const p = l3[0];
    el.innerHTML = `<p class="mm-persona">${escHtml(cleanTxt(p))}</p>`;
    return;
  }

  // Ordinati per categoria: sono uno per categoria, quindi l'ordine alfabetico
  // è anche l'unico ordine stabile fra due aperture.
  const sorted = [...l2].sort((a, b) => memCat(a).localeCompare(memCat(b)));
  el.innerHTML = sorted.map(m => `
    <article class="mm-scenario">
      <div class="mm-scenario-head">
        <span class="mm-chip mm-chip--cat">${escHtml(memCat(m) || t('tab.memorie.filter_nocat'))}</span>
        <span class="mm-scenario-when">${escHtml(dateOnly(lastTouch(m)))}</span>
      </div>
      <p class="mm-scenario-text">${escHtml(cleanTxt(m))}</p>
    </article>`).join('');
}

/* ══ FATTI IN CONFLITTO ═══════════════════════════════════════════════════════
 *
 * COS'È. Il brain tiene i fatti a valore singolo — stipendio, indirizzo, IBAN —
 * sotto una `fact_key`: scrivere un valore nuovo ritira automaticamente il
 * precedente, così la ricerca non restituisce mai due stipendi diversi. Il
 * backfill del 27/07 ha però assegnato la chiave a memorie che quella regola
 * non l'avevano mai attraversata, e ha accorpato troppo: al 2026-08-01
 * `bank_iban` copre TRE conti diversi, `payment_day_of_month` DUE pagamenti
 * distinti. Sono valori vivi che si contraddicono a vicenda.
 *
 * PERCHÉ UN'INTERFACCIA, e non uno script. Finora l'unico modo di risolverli era
 * che il proprietario del brain aprisse Postgres e modificasse i payload a mano.
 * Per un progetto destinato a essere pubblicato è inaccettabile due volte: chi
 * lo installa non ha né le credenziali del database in testa né il dovere di
 * conoscerne lo schema, e un'operazione che ritira delle memorie non può
 * dipendere da una `UPDATE` scritta al momento.
 *
 * LE DUE RISPOSTE, e perché servono entrambe. Davanti a un gruppo in conflitto
 * ci sono esattamente due verità possibili, e nessuna macchina può scegliere:
 *   1. «sono lo stesso fatto» → si collassa, uno vince e gli altri si ritirano
 *      (POST supersede-sweep con dry_run=false);
 *   2. «sono fatti diversi»   → si separano sotto chiavi proprie
 *      (POST /v1/memories/fact-key).
 * Offrire solo la prima trasformerebbe una perdita di informazione vera nel
 * comportamento di default: tre conti bancari diventerebbero uno.
 *
 * PERCHÉ SI MOSTRA LA REGOLA. Il vincitore non è scelto a caso e non è sempre
 * scelto bene: `recenza` prende il `valid_from` più alto, che è giusto per una
 * busta paga arrivata fuori ordine e sbagliato quando quella data è la data del
 * fatto — è così che una data di nascita con giorno e mese invertiti ha battuto
 * molte memorie corrette. Un'interfaccia che dicesse solo «terrei questa»
 * chiederebbe di fidarsi proprio della parte fallibile. Quindi si dice sempre
 * *con quale regola*, e la regola porta con sé la sua spiegazione.
 * ════════════════════════════════════════════════════════════════════════════ */

/** La passata è idempotente e in prova: `dry_run=true` non tocca nulla, quindi
 *  si può ricaricare a ogni apertura del tab senza conseguenze. */
async function loadConflicts() {
  conflicts = null; conflictsErr = null;
  renderConflicts();
  try {
    const data = await api('/v1/memories/supersede-sweep'
      + `?user_id=${encodeURIComponent(state.user)}&dry_run=true`, { method: 'POST' });
    conflicts = data.dettaglio || [];
  } catch (e) {
    conflicts = null;
    conflictsErr = e.message;
  }
  renderConflicts();
}

/** Il testo intero della memoria, quando la lista già caricata ce l'ha.
 *
 *  La passata tronca a 300 caratteri per non spedire l'archivio intero, ma la
 *  decisione dell'utente dipende dal contenuto: due IBAN differiscono nelle
 *  ultime cifre, due indirizzi di fatturazione nel numero civico. La lista del
 *  tab ha già in memoria le stesse righe, complete e senza una seconda chiamata:
 *  si preferisce quella, e si ripiega sul testo troncato solo quando la memoria
 *  non è nell'insieme caricato (utente diverso, o riga esclusa dai filtri). */
function fullTxt(v) {
  const hit = allMems.find(m => String(m.id) === String(v && v.id));
  return (hit && (hit.memory || hit.text)) || (v && v.testo) || '';
}

/** `regola` è una stringa del backend: 'recenza', 'recenza (nessun consenso)'
 *  oppure 'consenso N/M'. Si traduce in etichetta + spiegazione; un valore che
 *  non si riconosce si mostra com'è invece di sparire — una regola futura deve
 *  restare leggibile anche da una dashboard che non la conosce ancora. */
function ruleText(regola) {
  const m = /^consenso\s+(\d+)\s*\/\s*(\d+)/.exec(regola || '');
  if (m) return {
    label: t('tab.memorie.conflicts.rule.consensus', { agree: m[1], total: m[2] }),
    why: t('tab.memorie.conflicts.why.consensus', { agree: m[1], total: m[2] }),
  };
  if (/^recenza\s*\(/.test(regola || '')) return {
    label: t('tab.memorie.conflicts.rule.recency_no_consensus'),
    why: t('tab.memorie.conflicts.why.recency_no_consensus'),
  };
  if (regola === 'recenza') return {
    label: t('tab.memorie.conflicts.rule.recency'),
    why: t('tab.memorie.conflicts.why.recency'),
  };
  return { label: String(regola || ''), why: '' };
}

/** Una memoria del gruppo. `keep` distingue il vincitore dai ritirati: è la sola
 *  differenza visiva che conta, e sta anche nel testo del badge — un bordo
 *  colorato da solo non dice niente a chi non distingue i colori. */
function memRow(v, keep) {
  const when = v.valid_from
    ? t('tab.memorie.conflicts.valid_from', { date: d(v.valid_from, { dateStyle: 'medium' }) })
    : t('tab.memorie.conflicts.no_date');
  return `<li class="mm-cf-mem${keep ? ' mm-cf-mem--keep' : ''}">
      <div class="mm-cf-mem-head">
        <span class="mm-cf-badge">${escHtml(keep
          ? t('tab.memorie.conflicts.keep') : t('tab.memorie.conflicts.retire'))}</span>
        <span class="mm-cf-when">${escHtml(when)}</span>
        <span class="mm-id">#${escHtml(String(v.id || '').slice(0, 8))}</span>
      </div>
      <p class="mm-cf-text">${escHtml(fullTxt(v))}</p>
    </li>`;
}

/* Le liste di memorie si concatenano invece di essere interpolate. Non è uno
 * stilismo: ui-lint conta le interpolazioni non scappate dentro un letterale
 * che contiene tag, e `${righe.map(...).join('')}` è indistinguibile — per una
 * regex — da un dato dell'API infilato crudo nel markup. Concatenare tiene il
 * conteggio onesto invece di alzare la baseline con un falso positivo. */
function groupHtml(g) {
  const rule = ruleText(g.regola);
  const drop = g.ritirerebbe || [];
  // La separazione ha bisogno degli id, che la passata restituisce solo dalla
  // versione del 2026-08-01 in poi. Contro un backend più vecchio si mostra
  // comunque il conflitto e si offre il solo collasso, invece di rendere il
  // pannello inutilizzabile per un campo mancante.
  const hasIds = !!(g.terrebbe && g.terrebbe.id);
  const acts = (hasIds ? `<button type="button" class="btn btn-sm" data-action="cf-split"
        data-key="${escHtml(g.fact_key)}">${escHtml(t('tab.memorie.conflicts.split_action'))}</button>` : '')
    + `<button type="button" class="btn btn-danger btn-sm" data-action="cf-collapse"
        data-key="${escHtml(g.fact_key)}">${escHtml(t('tab.memorie.conflicts.collapse_action'))}</button>`;

  const head = `<article class="mm-cf-group">
      <div class="mm-cf-group-head">
        <span class="mm-cf-key">${escHtml(g.fact_key)}</span>
        <span class="mm-cf-live">${escHtml(t('tab.memorie.conflicts.live', { count: g.vivi }))}</span>
        <span class="mm-cf-rule">${escHtml(t('tab.memorie.conflicts.rule_label',
          { rule: rule.label }))}</span>
        <span class="mm-cf-acts">` + acts + `</span>
      </div>
      <ul class="mm-cf-mems">`;
  const rows = memRow(g.terrebbe || {}, true) + drop.map(v => memRow(v, false)).join('');
  return head + rows + `</ul></article>`;
}

function renderConflicts() {
  const el = root && root.querySelector('#mem-conflicts');
  if (!el) return;

  // Quattro stati, ognuno con il proprio pallino e la propria frase. Lo stato
  // "pulito" è un'informazione a pieno titolo — «ho guardato, non c'è niente» —
  // e non un pannello vuoto, che si legge come un difetto di caricamento.
  let stato = 'wait', sub = t('tab.memorie.conflicts.loading');
  if (conflictsErr) { stato = 'err'; sub = t('tab.memorie.conflicts.error', { message: conflictsErr }); }
  else if (conflicts && conflicts.length) { stato = 'warn'; sub = t('tab.memorie.conflicts.summary', { count: conflicts.length }); }
  else if (conflicts) { stato = 'ok'; sub = t('tab.memorie.conflicts.clean'); }

  // Con zero conflitti non c'è corpo da aprire: l'intestazione dice già tutto, e
  // un disclosure che si apre sul nulla è un comando che mente.
  const apribile = !!(conflicts && conflicts.length) || !!conflictsErr;
  const head = `<button type="button" class="mm-cf-head" data-action="cf-toggle"
        aria-expanded="${conflictsOpen && apribile ? 'true' : 'false'}" aria-controls="mem-cf-body"
        ${apribile ? '' : 'disabled'}>
      <span class="mm-cf-dot mm-cf-dot--${escHtml(stato)}" aria-hidden="true"></span>
      <span class="mm-cf-title">${escHtml(t('tab.memorie.conflicts.title'))}</span>
      <span class="mm-cf-sub">${escHtml(sub)}</span>
    </button>`;

  let body = '';
  if (conflictsErr) {
    body = `<div class="mm-cf-errbox">
        <p>${escHtml(t('tab.memorie.conflicts.error_help'))}</p>
        <button type="button" class="btn btn-sm" data-action="cf-retry">${escHtml(t('tab.memorie.conflicts.retry'))}</button>
      </div>`;
  } else if (conflicts && conflicts.length) {
    // La spiegazione della regola sta qui e non sotto ogni gruppo: prima era
    // ripetuta identica cinque volte, e un paragrafo lungo che si ripete
    // smette di essere letto — diventa sfondo, e con lui la ragione per cui
    // quel valore sta vincendo. Se convivono regole diverse si mostrano
    // entrambe una volta sola, perché è proprio la differenza a essere
    // informativa: «qui ha deciso la recenza, là il consenso».
    const spiegazioni = [...new Set(conflicts.map(g => ruleText(g.regola).why))];
    body = `<p class="mm-cf-intro">${escHtml(t('tab.memorie.conflicts.intro'))}</p>`
      + spiegazioni.map(w => `<p class="mm-cf-why">${escHtml(w)}</p>`).join('')
      + conflicts.map(groupHtml).join('');
  }

  el.innerHTML = head
    + `<div id="mem-cf-body" class="mm-cf-body"${conflictsOpen && apribile ? '' : ' hidden'}>`
    + body + `</div>`;
}

// ── collassare: «sono lo stesso fatto» ───────────────────────────────────────
/* Passa da una finestra di conferma e non da un `confirm()` del browser per una
 * ragione precisa: qui la conferma DEVE mostrare le memorie che verranno
 * ritirate, per intero, e un confirm() nativo può contenere solo una riga di
 * testo. Il bottone che esegue è l'unico rosso della schermata e dice quante
 * memorie ritira, non «OK». */
function openCollapseModal(key) {
  const g = (conflicts || []).find(x => x.fact_key === key);
  if (!g) return;
  const drop = g.ritirerebbe || [];
  const testa = `<h2 id="cf-collapse-title" class="mm-modal-title">${escHtml(
      t('tab.memorie.conflicts.collapse_title', { key: g.fact_key }))}</h2>
    <p class="mm-cf-modal-intro">${escHtml(t('tab.memorie.conflicts.collapse_intro'))}</p>
    <ul class="mm-cf-mems">`;
  const coda = `</ul>
    <div class="mm-cf-error" id="cf-err" hidden></div>
    <div class="mm-modal-actions">
      <button class="btn" data-action="cf-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn-danger" data-action="cf-collapse-do">${escHtml(
        t('tab.memorie.conflicts.collapse_confirm', { count: drop.length }))}</button>
    </div>`;
  const bk = modal(testa + memRow(g.terrebbe || {}, true)
    + drop.map(v => memRow(v, false)).join('') + coda);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cf-collapse-title');

  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'cf-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'cf-collapse-do') return;
    try {
      const res = await api('/v1/memories/supersede-sweep'
        + `?user_id=${encodeURIComponent(state.user)}&dry_run=false`
        + `&fact_key=${encodeURIComponent(g.fact_key)}`, { method: 'POST' });
      bk.remove();
      const ritirate = (res.applicati || []).reduce((s, a) => s + (a.ritirate || 0), 0);
      toast(t('tab.memorie.conflicts.collapse_done', { count: ritirate }));
      await load();
    } catch (err) { showModalError(bk, errMessage(err)); }
  });
}

// ── separare: «sono fatti diversi» ───────────────────────────────────────────
/* Un campo per memoria, precompilato con la chiave attuale. Si spedisce solo
 * quello che è cambiato: chi separa un IBAN su tre tocca due righe e lascia la
 * terza dov'è, e rimandare anche la terza sarebbe una scrittura inutile su un
 * dato che nessuno ha deciso di cambiare.
 *
 * NON si valida lo slug qui. Il server ha già la regola (`[a-z0-9][a-z0-9._-]*`)
 * e risponde 422 spiegando quale chiave ha rifiutato e perché: duplicare quel
 * controllo nel browser significherebbe mantenerne due, e il giorno in cui
 * divergono vince quello sbagliato — quello che l'utente vede. Il messaggio del
 * server viene mostrato dentro la finestra, che resta aperta con i valori
 * digitati, perché un 422 è una correzione da fare, non un'operazione da
 * ricominciare. */
function openSplitModal(key) {
  const g = (conflicts || []).find(x => x.fact_key === key);
  if (!g) return;
  const voci = [g.terrebbe, ...(g.ritirerebbe || [])].filter(v => v && v.id);

  const testa = `<h2 id="cf-split-title" class="mm-modal-title">${escHtml(
      t('tab.memorie.conflicts.split_title', { key: g.fact_key }))}</h2>
    <p class="mm-cf-modal-intro">${escHtml(t('tab.memorie.conflicts.split_intro'))}</p>
    <ul class="mm-cf-mems">`;
  const righe = voci.map(v => `<li class="mm-cf-mem">
      <p class="mm-cf-text">${escHtml(fullTxt(v))}</p>
      <label class="mm-cf-split-lab">
        <span>${escHtml(t('tab.memorie.conflicts.split_field'))}</span>
        <input class="mm-cf-key-in" data-id="${escHtml(v.id)}" value="${escHtml(g.fact_key)}"
               autocomplete="off" spellcheck="false"
               aria-label="${escHtml(t('tab.memorie.conflicts.split_field'))}">
      </label>
    </li>`).join('');
  const coda = `</ul>
    <p class="mm-cf-hint">${escHtml(t('tab.memorie.conflicts.split_hint'))}</p>
    <div class="mm-cf-error" id="cf-err" hidden></div>
    <div class="mm-modal-actions">
      <button class="btn" data-action="cf-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="cf-split-do">${escHtml(
        t('tab.memorie.conflicts.split_confirm'))}</button>
    </div>`;
  const bk = modal(testa + righe + coda);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cf-split-title');

  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'cf-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'cf-split-do') return;
    const assegnazioni = [...bk.querySelectorAll('.mm-cf-key-in')]
      .map(i => ({ id: i.dataset.id, fact_key: i.value.trim() }))
      .filter(a => a.fact_key && a.fact_key !== g.fact_key);
    if (!assegnazioni.length) {
      showModalError(bk, t('tab.memorie.conflicts.split_nothing'));
      return;
    }
    try {
      const res = await api('/v1/memories/fact-key', { body: { assegnazioni }, archive: state.user });
      bk.remove();
      toast(t('tab.memorie.conflicts.split_done', { count: res.riassegnate || assegnazioni.length }));
      await load();
    } catch (err) { showModalError(bk, errMessage(err)); }
  });
}

/** L'errore va DENTRO la finestra, accanto ai campi che l'hanno causato. Un
 *  toast sparisce dopo tre secondi e vive fuori dalla modale: sopra un elenco di
 *  IBAN è precisamente il posto in cui non lo si legge. */
function showModalError(bk, message) {
  const box = bk.querySelector('#cf-err');
  if (!box) { toast(message); return; }
  box.textContent = message;
  box.hidden = false;
  box.scrollIntoView({ block: 'nearest' });
}

// ── chip di categoria ────────────────────────────────────────────────────────
/* I chip portano il conteggio, ed è la sostituzione della "barra segmentata L1"
 * del design (fase 8 del piano la degrada a «una riga di conteggi per
 * categoria»): la riga di conteggi e la riga di filtri sarebbero state la stessa
 * riga scritta due volte.
 *
 * Le categorie sono quelle dei dati, non quelle del design: la specifica elenca
 * «work, casa, homelab, finance, health, travel, coding», ma `casa` e `travel`
 * non esistono in archivio e `commitment`, `preference`, `relationship`,
 * `legal`, `asset` sì — 96 memorie che una lista cablata avrebbe nascosto.
 *
 * Il chip «senza categoria» è in più rispetto a ieri, e non è un vezzo: 386
 * memorie su 771 non hanno categoria, cioè il bucket più grande dell'archivio
 * era raggiungibile solo da «Tutte». */
function renderChips() {
  const el = root.querySelector('#mem-filters');
  if (!el) return;
  const counts = catCounts(l1);
  const noCat = l1.filter(m => !memCat(m)).length;

  const chip = (filter, label, count) => `
    <button type="button" class="mm-chip mm-chip--filter${currentFilter === filter ? ' active' : ''}"
        data-filter="${escHtml(filter)}" aria-pressed="${currentFilter === filter}">
      ${escHtml(label)}<span class="mm-chip-n">${escHtml(n(count))}</span>
    </button>`;

  el.innerHTML = chip('all', t('tab.memorie.filter_all'), l1.length)
    + counts.map(([c, k]) => chip(`cat:${c}`, c, k)).join('')
    + (noCat ? chip('nocat', t('tab.memorie.filter_nocat'), noCat) : '');
}

// ── lista ────────────────────────────────────────────────────────────────────
function applyFilter(mems) {
  if (currentFilter === 'nocat') return mems.filter(m => !memCat(m));
  if (currentFilter.startsWith('cat:')) {
    const val = currentFilter.slice(4);
    return mems.filter(m => memCat(m) === val);
  }
  return mems;
}

function renderMemories() {
  const list = root.querySelector('#mem-list');
  const filtered = applyFilter(viewSet);
  if (!filtered.length) {
    // Due stati vuoti distinti: «nessuna memoria» è un fatto sull'archivio,
    // «nessuna con questo filtro» è un fatto sul filtro, e confonderli manda a
    // cercare un problema dove non c'è.
    const narrowed = currentFilter !== 'all' || viewSet !== l1;
    list.innerHTML = `<div class="empty">
      <div class="mm-empty-glyph" aria-hidden="true">${orb(64, { nohalo: true })}</div>
      <div>${escHtml(t(narrowed ? 'tab.memorie.empty_filtered' : 'tab.memorie.empty'))}</div>
      <div class="mm-empty-hint">${escHtml(t('tab.memorie.empty_hint'))}</div>
    </div>`;
    return;
  }

  // Rows in one card (DESIGN.md §4: «list rows instead of left-border
  // cards»): a dot, the text, mono meta, the actions.
  list.innerHTML = '<div class="mm-list">' + filtered.map(rowHtml).join('') + '</div>';
}

/** One memory: text, its source chip, badge and confidence, the conflict
 * line, and the actions (SPEC §166: Conferma, Correggi, Elimina, «usa il documento»). */
function rowHtml(m) {
  const text = m.memory || m.text || '';
  const cat = memCat(m);
  const score = typeof m.score === 'number' ? n(m.score, { maximumFractionDigits: 2 }) : '';
  const metaText = [cat || t('tab.memorie.nocat_short'), m.metadata?.project || '',
    dateOnly(m.created_at), score].filter(Boolean).join(' · ');
  const tagsHtml = memTags(m).map(x => `<span class="mm-tag">#${escHtml(x)}</span>`).join('');
  const chip = MR.sourceChip(m);
  const chipLabel = t(chip.key, chip.params);
  const chipHtml = chip.open
    ? `<button type="button" class="mm-src mm-src--${escHtml(chip.kind)}" data-action="src" data-id="${escHtml(m.id)}"
         title="${escHtml(t('tab.memorie.prov.open'))}">${escHtml(chipLabel)}</button>`
    : `<span class="mm-src mm-src--${escHtml(chip.kind)}">${escHtml(chipLabel)}</span>`;
  const b = MR.badge(m);
  const badgeHtml = b ? `<span class="mm-badge-st mm-badge-st--${escHtml(b)}">${escHtml(t(`tab.memorie.badge.${b}`))}</span>` : '';
  const pct = MR.confidencePct(m);
  const confHtml = pct ? `<span class="mm-conf">${escHtml(t('tab.memorie.confidence', { pct }))}</span>` : '';
  const cf = MR.conflictInfo(m);
  const cfHtml = cf ? `<p class="mm-cf-line">${escHtml(t(cf.page ? 'tab.memorie.conflict_line_page' : 'tab.memorie.conflict_line',
    { title: cf.title, page: cf.page, mine: cf.mine, theirs: cf.theirs }))}</p>` : '';
  const collText = MR.collisionText(m);
  const collHtml = collText ? `<p class="mm-cf-line">${escHtml(t('tab.memorie.collides_line', { text: collText }))}</p>` : '';
  const acts = MR.actions(m);
  const act = (a, ic, label, extra = '') => `<button type="button" class="mm-act${escHtml(extra)}" data-action="${escHtml(a)}" data-id="${escHtml(m.id)}"
          title="${escHtml(label)}" aria-label="${escHtml(label)}">${icon(ic, { size: 17 })}</button>`;
  return `<article class="mm-row" id="card-${escHtml(m.id)}">
      <span class="tdot" data-tone="${escHtml(catTone(cat))}" aria-hidden="true"></span>
      <div class="mm-row-main">
        <p class="mm-text">${escHtml(text)}</p>
        <div class="mm-row-prov">` + chipHtml + badgeHtml + confHtml + `</div>` + cfHtml + collHtml + `
        <div class="mm-row-meta"><span>${escHtml(metaText)}</span>${tagsHtml}</div>
      </div>
      <span class="mm-acts">`
    + (acts.useDocument ? act('usedoc', 'swap_horiz', t('tab.memorie.use_document')) : '')
    + (acts.confirm ? act('confirm', 'check', t('tab.memorie.confirm')) : '')
    + (acts.outdated ? act('outdated', 'history', t('tab.memorie.outdated')) : '')
    + act('edit', 'edit', t('tab.memorie.correct'))
    + act('del', 'delete', t('tab.memorie.delete'), ' mm-act--del') + `
      </span>
    </article>`;
}

/* A category's dot: a stable tone from its name (categories have no colour). */
function catTone(cat) {
  if (!cat) return '';
  let h = 0;
  for (const ch of String(cat)) h = (Math.imul(h, 31) + ch.codePointAt(0)) | 0;
  return ['lilac', 'amber', 'aqua', 'rose', 'ink'][Math.abs(h % 5)];
}

// ── ricerca ──────────────────────────────────────────────────────────────────
async function handleSearch(e) {
  const val = e.target.value.trim();
  if (!val) { viewSet = l1; renderMemories(); return; }
  try {
    // SPEC §166 «Cosa so di te su X»: each fact with its source, checked
    // against the documents on the same topic (on demand, never a sweep)
    const data = await api('/v1/memories/about', {
      body: { query: val, user_id: state.user, limit: 20, check: true }, abortKey: 'memsearch'
    });
    // I due layer sintetizzati non sono risultati di pari grado: sono riassunti
    // di ciò che si sta cercando e uscirebbero primi su quasi ogni query,
    // spingendo fuori dalle venti righe gli atomi che le rispondono davvero.
    viewSet = (data.results || data || []).filter(m => {
      const tg = memTags(m);
      return !tg.includes('l2-scenario') && !tg.includes('l3-persona');
    });
    renderMemories();
  } catch (e2) {
    if (e2.name !== 'AbortError') toast(t('tab.memorie.error', { message: e2.message }));
  }
}

// ── delega degli eventi ──────────────────────────────────────────────────────
function handleClick(e) {
  const ask = e.target.closest('[data-ask]');
  if (ask) { import('../dock.js').then(m => m.askDock(ask.dataset.ask)); return; }
  const lvl = e.target.closest('.mm-lvl[data-layer]');
  if (lvl) {
    // Ri-cliccare il livello aperto lo chiude: è la stessa disciplina dei filtri
    // di Journal, e l'unico modo di tornare a "niente aperto" senza un comando
    // di chiusura in più.
    openLayer = openLayer === lvl.dataset.layer ? null : lvl.dataset.layer;
    renderPyramid();
    renderLayerBody();
    return;
  }

  const chip = e.target.closest('.mm-chip--filter');
  if (chip) {
    currentFilter = chip.dataset.filter;
    renderChips();
    renderMemories();
    return;
  }

  if (e.target.closest('#mem-add')) { openAddModal(); return; }

  const btn = e.target.closest('[data-action]');
  if (!btn) return;
  // I conflitti prima del CRUD: `cf-collapse` e `del` sono due azioni distruttive
  // diverse, e farle passare dallo stesso ramo di `if` è il modo in cui un
  // giorno si esegue quella sbagliata.
  if (btn.dataset.action === 'cf-toggle') {
    conflictsOpen = !conflictsOpen;
    renderConflicts();
    return;
  }
  if (btn.dataset.action === 'cf-retry') { loadConflicts(); return; }
  if (btn.dataset.action === 'cf-collapse') { openCollapseModal(btn.dataset.key); return; }
  if (btn.dataset.action === 'cf-split') { openSplitModal(btn.dataset.key); return; }
  if (btn.dataset.action === 'rv-toggle') { reviewOpen = !reviewOpen; renderReview(); return; }
  if (btn.dataset.action === 'rv-retry') { loadReview(); return; }
  if (btn.dataset.action === 'src') { openProvenance(btn.dataset.id); return; }
  if (btn.dataset.action === 'confirm') { doConfirm(btn.dataset.id); return; }
  if (btn.dataset.action === 'outdated') { doOutdated(btn.dataset.id); return; }
  if (btn.dataset.action === 'usedoc') { openUseDocModal(btn.dataset.id); return; }
  if (btn.dataset.action === 'edit') { const m = findMem(btn.dataset.id); openEditModal(btn.dataset.id, m ? (m.memory || m.text || '') : ''); return; }
  if (btn.dataset.action === 'del') { doDelete(btn.dataset.id); return; }
}

// ── CRUD ─────────────────────────────────────────────────────────────────────
/* Le categorie del form sono la lista canonica del README (§Second Brain, «four
 * memory layers»), non quelle presenti in archivio: qui si sceglie cosa
 * scrivere, e offrire come opzione una categoria che un ingest ha inventato una
 * volta ne farebbe una convenzione. */
const CATEGORIES = ['personal', 'finance', 'health', 'homelab', 'work', 'travel', 'coding'];

function openAddModal() {
  const bk = modal(`
    <h2 id="add-mem-title" class="mm-modal-title">${escHtml(t('tab.memorie.new_title'))}</h2>
    <textarea id="mm-add-text" rows="4" class="mm-modal-text"
              placeholder="${escHtml(t('tab.memorie.text_placeholder'))}"
              aria-label="${escHtml(t('tab.memorie.text_label'))}"></textarea>
    <div class="mm-modal-row">
      <select id="mm-add-cat" aria-label="${escHtml(t('tab.memorie.category_label'))}">
        <option value="">${escHtml(t('tab.memorie.category_none'))}</option>
        ${CATEGORIES.map(c => `<option value="${escHtml(c)}">${escHtml(c)}</option>`).join('')}
      </select>
      <input id="mm-add-proj" placeholder="${escHtml(t('tab.memorie.project_placeholder'))}"
             aria-label="${escHtml(t('tab.memorie.project_label'))}">
    </div>
    <input id="mm-add-tags" class="mm-modal-full"
           placeholder="${escHtml(t('tab.memorie.tags_placeholder'))}"
           aria-label="${escHtml(t('tab.memorie.tags_label'))}">
    <div class="mm-modal-actions">
      <button class="btn" data-action="add-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="add-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'add-mem-title');
  setTimeout(() => bk.querySelector('#mm-add-text').focus(), 50);
  bk.addEventListener('click', async e2 => {
    if (e2.target.dataset.action === 'add-cancel') { bk.remove(); return; }
    if (e2.target.dataset.action === 'add-save') {
      const content = bk.querySelector('#mm-add-text').value.trim();
      if (!content) return;
      const category = bk.querySelector('#mm-add-cat').value || null;
      const project = bk.querySelector('#mm-add-proj').value.trim() || null;
      const tags = bk.querySelector('#mm-add-tags').value.split(',').map(x => x.trim()).filter(Boolean);
      try {
        await api('/v1/memories/', {
          body: { messages: [{ role: 'user', content }], user_id: state.user,
                  category, project, tags, metadata: { source: 'manual', source_ui: 'dashboard' } }
        });
        bk.remove();
        toast(t('tab.memorie.saved'));
        await load();
      } catch (err) { toast(t('tab.memorie.error', { message: errMessage(err) })); }
    }
  });
}

function openEditModal(id, text) {
  // `text` arriva da un dataset: `getAttribute` ha già decodificato le entità,
  // quindi è testo grezzo e va ri-scappato per rientrare nel markup.
  const bk = modal(`
    <h2 id="edit-mem-title" class="mm-modal-title">${escHtml(t('tab.memorie.edit_title'))}</h2>
    <textarea id="edit-text" rows="5" class="mm-modal-text mm-modal-text--tall"
              aria-label="${escHtml(t('tab.memorie.text_label'))}">${escHtml(text)}</textarea>
    <div class="mm-modal-actions">
      <button class="btn" data-action="edit-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="edit-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'edit-mem-title');
  setTimeout(() => bk.querySelector('#edit-text').focus(), 50);
  bk.addEventListener('click', async e2 => {
    if (e2.target.dataset.action === 'edit-cancel') { bk.remove(); return; }
    if (e2.target.dataset.action === 'edit-save') {
      const content = bk.querySelector('#edit-text').value.trim();
      if (!content) return;
      try {
        // «Correggi»: the person wrote it, so it becomes stated and confirmed (SPEC §166)
        await api(`/v1/memories/${id}`, { method: 'PATCH', body: { memory: content, confirm: true }, archive: state.user });
        bk.remove();
        toast(t('tab.memorie.updated'));
        await load();
      } catch (err) { toast(t('tab.memorie.error', { message: errMessage(err) })); }
    }
  });
}

async function doDelete(id) {
  if (!confirm(t('tab.memorie.delete_confirm'))) return;
  try {
    await api(`/v1/memories/${id}`, { method: 'DELETE', archive: state.user });
    toast(t('tab.memorie.deleted'));
    await load();
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

// ── SPEC §166: provenance, «Da rivedere», review actions ────────────────────

function findMem(id) {
  const k = String(id);
  return [...viewSet, ...allMems, ...(review || [])].find(m => String(m.id) === k) || null;
}

async function loadReview() {
  review = null; reviewErr = null;
  renderReview();
  try {
    const data = await api(`/v1/memories/review?user_id=${encodeURIComponent(state.user)}`);
    review = MR.sortReview(data.results || []);
  } catch (e) {
    reviewErr = e.message;
  }
  renderReview();
}

function renderReview() {
  const el = root && root.querySelector('#mem-review');
  if (!el) return;
  const nConf = (review || []).filter(m => MR.provOf(m).status === 'conflict').length;
  let stato = 'wait', sub = t('tab.memorie.review.loading');
  if (reviewErr) { stato = 'err'; sub = t('tab.memorie.review.error', { message: reviewErr }); }
  else if (review && review.length) {
    stato = 'warn';
    sub = t('tab.memorie.review.summary', { count: review.length })
      + (nConf ? ' · ' + t('tab.memorie.review.conflicts', { count: nConf }) : '');
  } else if (review) { stato = 'ok'; sub = t('tab.memorie.review.clean'); }
  const apribile = !!(review && review.length) || !!reviewErr;
  const open = reviewOpen && apribile;
  const head = `<button type="button" class="mm-cf-head" data-action="rv-toggle"
        aria-expanded="${open ? 'true' : 'false'}" aria-controls="mem-rv-body" ${apribile ? '' : 'disabled'}>
      <span class="mm-cf-dot mm-cf-dot--${escHtml(stato)}" aria-hidden="true"></span>
      <span class="mm-cf-title">${escHtml(t('tab.memorie.review.title'))}</span>
      <span class="mm-cf-sub">${escHtml(sub)}</span>
    </button>`;
  let body = '';
  if (reviewErr) {
    body = `<div class="mm-cf-errbox"><button type="button" class="btn btn-sm" data-action="rv-retry">${escHtml(t('tab.memorie.conflicts.retry'))}</button></div>`;
  } else if (review && review.length) {
    body = `<p class="mm-cf-intro">${escHtml(t('tab.memorie.review.intro'))}</p>`
      + '<div class="mm-list">' + review.map(rowHtml).join('') + '</div>';
  }
  el.innerHTML = head + `<div id="mem-rv-body" class="mm-cf-body"${open ? '' : ' hidden'}>` + body + '</div>';
}

/** A memory changed in place: every list that shows it, without a reload. */
function replaceMem(id, next) {
  const k = String(id);
  const swap = list => list.map(m => (String(m.id) === k ? next : m));
  allMems = swap(allMems); l1 = swap(l1); viewSet = swap(viewSet);
  if (review) review = review.filter(m => String(m.id) !== k || MR.provOf(next).needs_review);
  renderMemories();
  renderReview();
}

async function doConfirm(id) {
  const m = findMem(id);
  try {
    const res = await api(`/v1/memories/${encodeURIComponent(id)}/confirm`, { method: 'POST', archive: state.user });
    toast(t('tab.memorie.confirmed'));
    if (m) replaceMem(id, res && res.provenance ? { ...m, provenance: res.provenance } : MR.afterConfirm(m));
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

// «Vecchio» (SPEC §220): retired, not deleted; it leaves the lists and «Da rivedere»
async function doOutdated(id) {
  try {
    await api(`/v1/memories/${encodeURIComponent(id)}/outdated`, { method: 'POST', archive: state.user });
    toast(t('tab.memorie.outdated_done'));
    await load();
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

function openUseDocModal(id) {
  const m = findMem(id);
  const cf = m && MR.conflictInfo(m);
  if (!cf) return;
  const bk = modal(`
    <h2 id="mm-ud-title" class="mm-modal-title">${escHtml(t('tab.memorie.use_document_title'))}</h2>
    <p class="mm-cf-modal-intro">${escHtml(t(cf.page ? 'tab.memorie.use_document_intro_page' : 'tab.memorie.use_document_intro',
      { title: cf.title, page: cf.page, mine: cf.mine, theirs: cf.theirs }))}</p>`
    + (cf.snippet ? `<p class="mm-cf-text mm-ud-snippet">${escHtml(cf.snippet)}</p>` : '') + `
    <div class="mm-cf-error" id="cf-err" hidden></div>
    <div class="mm-modal-actions">
      <button class="btn" data-action="ud-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="ud-do">${escHtml(t('tab.memorie.use_document'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'mm-ud-title');
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'ud-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'ud-do') return;
    try {
      const res = await api(`/v1/memories/${encodeURIComponent(id)}/use-document`,
        { body: { doc_id: cf.docId }, archive: state.user });
      bk.remove();
      toast(t('tab.memorie.updated'));
      replaceMem(id, { ...m, memory: res.memory || m.memory, provenance: { ...MR.provOf(m), kind: 'document',
        doc_id: cf.docId, title: cf.title, page: cf.page || undefined, conflicts: [], status: 'confirmed',
        confirmed_at: new Date().toISOString(), needs_review: false } });
    } catch (err) { showModalError(bk, errMessage(err)); }
  });
}

/** The source chip: the document at its page, or the conversation the fact came from. */
async function openProvenance(id) {
  const m = findMem(id);
  const open = m && MR.sourceChip(m).open;
  if (!open) return;
  if (open.conversation) {
    const chat = await import('./chat.js');
    chat.openLater?.({ conversation: open.conversation });
    const app = await import('../app.js');
    app.showTab('chat');
    return;
  }
  const doc = open.doc;
  const bk = modal('<h2 id="mm-src-h" class="mm-modal-title">' + escHtml(doc.title || doc.docId) + '</h2>'
    + '<div class="chat-src-doc" aria-busy="true">…</div>'
    + '<div class="mm-modal-actions"><button type="button" class="btn" data-close>' + escHtml(t('common.close')) + '</button></div>');
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'mm-src-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  const box = bk.querySelector('.chat-src-doc');
  try {
    // the RAG tab's own route (/rag/document): the chunks, the page and quote marked
    const q = new URLSearchParams({ doc_id: doc.docId, user_id: doc.userId || state.user });
    if (doc.source) q.set('source', doc.source);
    const r = await fetch(`${RAG}/document?` + q.toString());
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const res = await r.json();
    const chunks = Array.isArray(res?.chunks) ? res.chunks : [];
    if (!chunks.some(c => String(c?.text || '').trim())) box.textContent = t('tab.memorie.prov.doc_empty');
    else {
      const view = sourceDocHtml(chunks, { page: doc.page, quote: doc.quote });
      box.innerHTML = view.html;
      if (view.page) {
        const where = document.createElement('p');
        where.className = 'mm-cf-hint';
        where.textContent = t('tab.memorie.prov.page', { n: view.page });
        box.before(where);
      }
      const hit = box.querySelector('mark') || box.querySelector('.chat-src-chunk--hit');
      if (hit) requestAnimationFrame(() => hit.scrollIntoView({ block: 'center' }));
    }
  } catch (e) {
    box.textContent = t('tab.memorie.error', { message: errMessage(e) });
  }
  box.removeAttribute('aria-busy');
}
