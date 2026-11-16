/**
 * Scheda Oggi — la home. Riscritta per la fase 6 del refactoring
 * (UI refactor plan § "Fase 6"): dai 4 widget di prima ai 9 della
 * specifica, restyling e localizzazione nello stesso passaggio perché sono la
 * stessa `innerHTML` (§3.3: separarli vuol dire riscriverla due volte e
 * riverificare a mano ogni escHtml).
 *
 * QUATTRO SORGENTI, NON UNA. Prima c'era una sola `GET /v1/today`; ora:
 *   · /v1/today            → agenda, task, persone, journal di ieri
 *   · /v1/stats            → i 4 KPI (via app.js, cache condivisa con i
 *                            sottotitoli della topbar: una fetch, due lettori)
 *   · /v1/health/services  → card Salute sistema (idem, condivisa con la pill)
 *   · /v1/ingest/recent    → card Ingest recente
 *   · /v1/location/points  → i pin della mini-mappa
 *   · /v1/insights         → card Insight (spenta di default, vedi sotto)
 * Ognuna ha il suo try/catch e degrada dentro la propria card: è la Definition
 * of done della fase («una card che fallisce non svuota la sezione»), e si prova
 * fermando un container — /v1/today isola già le sue sezioni lato server.
 *
 * COSA LA SPECIFICA CHIEDE E QUESTO FILE NON FA, per mancanza di dati e non di
 * tempo — inventare un numero in home è il difetto peggiore di una dashboard di
 * memoria, perché non è distinguibile da un ricordo:
 *   · «Insight del brain»: `/v1/insights` ora esiste, ma il timore di §8.1 —
 *     4-6 giorni e falsi positivi che colpiscono la credibilità di tutto il
 *     prodotto — non è stato smentito da nessuno, quindi la funzione è SPENTA
 *     di default e la card mostra lo stato vuoto dichiarato di prima finché
 *     qualcuno non la accende (`BRAIN_INSIGHTS_ENABLED=1`). Accesa, ogni
 *     segnalazione porta le sue prove: il bottone «prove» apre le memorie
 *     citate, ed è quello che rende la card verificabile invece che oracolare.
 *   · «TORINO · 3 luoghi · 11,4 km» e le righe orario+luogo+distanza sotto la
 *     mappa: `/v1/location/points` restituisce SOLO coppie [lat,lon], senza
 *     orario, senza nome di luogo e senza distanza. I pin sono veri (coordinate
 *     reali normalizzate nel riquadro), l'etichetta dice quello che si sa —
 *     quanti punti — e le righe non ci sono. Servirebbero reverse-geocoding e
 *     clustering lato server.
 *   · «sync 12 min» nella testata dell'agenda: gli eventi arrivano da un proxy
 *     CalDAV in tempo reale, non da un ingest periodico. Non esiste un istante
 *     di sincronizzazione da mostrare; l'ultimo ingest che la pill in topbar
 *     mostra è quello del brain, e attribuirlo al calendario sarebbe falso.
 *   · il tipo di insight «SILENZIO» fra le persone (nessuno lo calcola).
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, spinner, empty, modal, agoText, orb, icon } from '../ui.js';
import { t, n, d } from '../i18n.js';
import { state, showTab, brainStats, brainHealth, brainToday } from '../app.js';
import { mountWelcome } from '../welcome.js';

let root;

// Le card della colonna sinistra e destra, nell'ordine della specifica. La
// tabella serve a due cose: costruire le testate senza ripetere il markup, e
// dare a `fail()` l'elenco delle card che dipendono da /v1/today — così un
// guasto di quella rotta degrada esattamente quelle quattro e non le altre.
// Redesign 2026-10 (DESIGN.md §4 «Oggi»): monochrome cards with a Material
// icon; «La tua giornata» (the mini-map) left the home — it lives in Mappa.
const CARDS = [
  { id: 'agenda',  icon: 'calendar_month', go: 'calendario' },
  { id: 'task',    icon: 'task_alt',       go: 'task' },
  { id: 'people',  icon: 'group',          go: 'crm' },
  { id: 'health',  icon: 'monitor_heart',  go: 'sistema' },
  { id: 'ingest',  icon: 'download',       go: 'sistema' },
  { id: 'journal', icon: 'menu_book',      go: 'journal' },
];
// The brief's prompt chips: PROMPTS for ERI, not facts about the world.
const BRIEF_PROMPTS = ['open_threads', 'week', 'today'];
const TODAY_CARDS = ['agenda', 'task', 'people', 'journal'];

export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="oggi" aria-label="${escHtml(t('topbar.oggi.title'))}">
      <header class="oggi-head">
        <div class="oggi-id">
          <!-- Kicker: il maiuscolo è in CSS (text-transform) e non in JS. Un
               toUpperCase() in JavaScript è sbagliato in almeno una lingua che
               questa dashboard potrebbe parlare (il turco e la ı senza punto),
               mentre il CSS applica le regole del locale del documento. -->
          <div class="oggi-kicker">${escHtml(d(new Date(),
            { weekday: 'long', day: 'numeric', month: 'long' }))}</div>
          <h1 class="oggi-greet">${greetingHtml()}</h1>
        </div>
        <div class="oggi-qa" role="group" aria-label="${escHtml(t('tab.oggi.quick_actions'))}">
          <button type="button" class="qa-btn" data-action="qa-mem">${icon('neurology', { size: 16 })}${escHtml(t('tab.oggi.qa_memory'))}</button>
          <button type="button" class="qa-btn" data-action="qa-task">${icon('task_alt', { size: 16 })}${escHtml(t('tab.oggi.qa_task'))}</button>
          <button type="button" class="qa-btn" data-action="qa-event">${icon('event', { size: 16 })}${escHtml(t('tab.oggi.qa_event'))}</button>
          <button type="button" class="qa-btn" data-action="qa-note">${icon('edit_note', { size: 16 })}${escHtml(t('tab.oggi.qa_note'))}</button>
          <button type="button" class="qa-btn" data-action="qa-voice">${icon('graphic_eq', { size: 16 })}${escHtml(t('tab.oggi.qa_voice'))}</button>
        </div>
      </header>

      <div id="oggi-welcome"></div>

      <form class="askbar" id="oggi-ask">
        <span class="askbar-mark" aria-hidden="true">${orb(52, { core: 0.56, live: true })}</span>
        <span class="askbar-field">
          <input id="oggi-ask-input" type="text" autocomplete="off"
                 placeholder="${escHtml(t('tab.oggi.ask_placeholder'))}"
                 aria-label="${escHtml(t('tab.oggi.ask_label'))}">
          <span class="askbar-hint">${escHtml(t('tab.oggi.ask_layers'))}</span>
        </span>
        <button class="askbar-go" type="submit">${escHtml(t('tab.oggi.ask_send'))}${icon('arrow_forward', { size: 18 })}</button>
      </form>

      <div class="kpi-row" id="oggi-kpi">${spinner()}</div>

      <div class="oggi-cols"></div>

    </section>`;
  // Le due colonne si compongono per CONCATENAZIONE e non interpolando card()
  // nel template letterale di sopra. Motivo: ui-lint conta ogni `${…}` dentro
  // markup che non passi per escHtml()/t(), ed è giusto che lo faccia — è la
  // regola che tiene lontano l'XSS. Ma card() *emette* markup già costruito da
  // lei, quindi non è un valore da sfuggire; farlo lo distruggerebbe. La
  // concatenazione dice questa differenza in modo verificabile a occhio, senza
  // allargare la lista di eccezioni del linter per comodità nostra.
  root.querySelector('.oggi-cols').innerHTML =
      '<div class="oggi-col">' + briefCard() + card('agenda')
    +   '<div class="oggi-pair">' + card('task') + card('people') + '</div>'
    + '</div>'
    + '<div class="oggi-col">'
    +   card('health') + card('ingest') + card('journal')
    + '</div>';
  el.addEventListener('click', handleClick);
  el.querySelector('#oggi-ask').addEventListener('submit', e => {
    e.preventDefault();
    ask(el.querySelector('#oggi-ask-input').value);
  });
  // La card Insight non ha una fetch: il suo stato è noto staticamente.
  renderInsight();
  // First-run welcome (#381): not awaited, the cards below do not wait for it.
  mountWelcome(el.querySelector('#oggi-welcome'), {
    user: state.user, health: () => brainHealth(), go: openSettings,
  }).catch(() => { /* no welcome: the page works without it */ });
  await load();
}

/** Open Settings on one section (welcome's «Next steps»). */
function openSettings(section) {
  try { localStorage.setItem('sb-set-section', section); } catch { /* private mode */ }
  return showTab('sistema');
}

export async function refresh() { if (root) await load(true); }

/**
 * «Il brief di ERI» (DESIGN.md §4): it replaces the «Insight del brain» card
 * and keeps its content — the insights when they are on, each with its
 * evidence — with ERI's orb and three prompt chips for the dock. No invented
 * sentence: without insights the card says so and offers the prompts.
 */
function briefCard() {
  return '<article class="card oggi-card oggi-brief" id="w-insight">'
    + '<span class="oggi-brief-orb" aria-hidden="true">' + orb(40, { nohalo: true }) + '</span>'
    + '<div class="oggi-brief-main">'
    +   '<div class="oggi-card-h"><span class="oggi-card-t oggi-card-t--static">' + escHtml(t('tab.oggi.card_brief')) + '</span>'
    +   '<span class="oggi-card-m" data-meta="insight"></span></div>'
    +   '<div class="oggi-card-b" data-body="insight">' + spinner() + '</div>'
    +   '<div class="oggi-brief-chips">' + BRIEF_PROMPTS.map(k => {
          const label = t(`dock.starter.${k}`);
          return '<button type="button" class="oggi-chip" data-ask="' + escHtml(label) + '">' + escHtml(label) + '</button>';
        }).join('') + '</div>'
    + '</div></article>';
}

/** Testata + corpo di una card: icona Material, titolo, meta mono. */
function card(id) {
  const c = CARDS.find(x => x.id === id);
  const title = escHtml(t(`tab.oggi.card_${id}`));
  // Il titolo è un <button> quando porta a una sezione: prima era un <div> con
  // `cursor:pointer`, cioè un comando invisibile alla tastiera e agli screen
  // reader. Il focus visibile arriva da button:focus-visible in base.css.
  const head = c.go
    ? '<button class="oggi-card-t" data-action="go-' + escHtml(c.go) + '">' + title + '</button>'
    : '<span class="oggi-card-t oggi-card-t--static">' + title + '</span>';
  return '<article class="card oggi-card" id="w-' + escHtml(id) + '">'
    + '<div class="oggi-card-h">'
    +   icon(c.icon, { size: 19, cls: 'oggi-card-g' })
    +   head
    +   '<span class="oggi-card-m" data-meta="' + escHtml(id) + '"></span>'
    + '</div>'
    + '<div class="oggi-card-b" data-body="' + escHtml(id) + '">' + spinner() + '</div>'
    + '</article>';
}

const body = id => root.querySelector(`[data-body="${id}"]`);
const meta = id => root.querySelector(`[data-meta="${id}"]`);
function setMeta(id, text) { const el = meta(id); if (el) el.textContent = text; }
function fail(id, e) { const el = body(id); if (el) el.innerHTML = empty(t('tab.oggi.card_error', { message: e.message })); }

/**
 * La data di oggi come 'YYYY-MM-DD' nel fuso di CHI GUARDA.
 *
 * NON `toISOString().slice(0,10)`, che è la data UTC: a Torino d'estate, fra
 * mezzanotte e le 02:00, quella è la data di IERI. Il codice di prima ne
 * dipendeva per decidere se un evento fosse «oggi» o «domani», e in quelle due
 * ore etichettava tutta l'agenda come domani. La stessa stringa serve
 * all'intervallo dei punti GPS, dove l'errore sarebbe silenzioso: chiederebbe i
 * punti del giorno prima.
 */
function todayLocal() {
  const t0 = new Date();
  const p = k => String(k).padStart(2, '0');
  return `${t0.getFullYear()}-${p(t0.getMonth() + 1)}-${p(t0.getDate())}`;
}

/** Saluto in base all'ora, col nome visualizzato dell'utente attivo. */
function greeting() {
  const h = new Date().getHours();
  const part = h < 12 ? 'morning' : h < 18 ? 'afternoon' : 'evening';
  const me = state.users.find(u => u.user_id === state.user);
  return { text: t(`tab.oggi.greet_${part}`, { name: me?.display_name || state.user }), name: me?.display_name || state.user };
}

/** The greeting with the name in the amber→lilac gradient (DESIGN.md §4). */
function greetingHtml() {
  const g = greeting();
  const at = g.name ? g.text.lastIndexOf(g.name) : -1;
  if (at < 0) return escHtml(g.text);
  return escHtml(g.text.slice(0, at)) + '<span class="oggi-name">' + escHtml(g.name) + '</span>'
    + escHtml(g.text.slice(at + g.name.length));
}

// ── caricamento: cinque catene indipendenti ──────────────────────────────────
// Nessun Promise.all a monte e nessun await in serie: una rotta lenta (§7.8:
// /v1/stats scandisce due tabelle grandi) non deve trattenere le altre card, e
// una che cade non deve interrompere il caricamento delle altre.
async function load(force = false) {
  await Promise.allSettled([loadToday(force), loadKpi(), loadHealth(), loadIngest(), loadInsight()]);
}

async function loadToday(force) {
  let dd;
  try {
    dd = await brainToday(state.user, force);
  } catch (e) {
    for (const id of TODAY_CARDS) fail(id, e);
    return;
  }
  // Ogni renderer è avvolto per conto suo: un campo inatteso in `events` non
  // deve lasciare vuote anche task, persone e journal.
  const safe = (id, fn) => { try { fn(); } catch (e) { fail(id, e); } };
  safe('agenda', () => renderAgenda(dd.events));
  safe('task', () => renderTasks(dd.tasks));
  safe('people', () => renderPeople(dd.birthdays, dd.reminders));
  safe('journal', () => renderJournal(dd.journal));
}

async function loadKpi() {
  const el = root.querySelector('#oggi-kpi');
  try {
    renderKpi(await brainStats());
  } catch (e) {
    el.innerHTML = empty(t('tab.oggi.card_error', { message: e.message }));
  }
}

async function loadHealth() {
  try { renderHealth(await brainHealth()); } catch (e) { fail('health', e); }
}

async function loadIngest() {
  try {
    renderIngest(await api(`/v1/ingest/recent?user_id=${encodeURIComponent(state.user)}&limit=5`));
  } catch (e) { fail('ingest', e); }
}

// ── KPI ──────────────────────────────────────────────────────────────────────
/** Una cella KPI. Nome corto perché ui-lint la conosce come helper di markup. */
function kpi({ label, value, delta, tone, sub, dotTone }) {
  return `<div class="kpi">
    <div class="kpi-l"><span class="tdot" data-tone="${escHtml(dotTone || '')}" aria-hidden="true"></span>${escHtml(label)}</div>
    <div class="kpi-v">${escHtml(value)}</div>
    ${delta ? `<div class="kpi-d" data-tone="${escHtml(tone || 'green')}">${escHtml(delta)}</div>` : ''}
    ${sub ? `<div class="kpi-s">${escHtml(sub)}</div>` : ''}
  </div>`;
}

function renderKpi(s) {
  const tasks = s.tasks;
  // `tasks: null` significa «non ho potuto contare», non «zero». Un 0 al suo
  // posto direbbe «non hai niente da fare», che è la lettura opposta di
  // «l'archivio dei task non risponde». Da qui l'em dash e il sottotitolo che lo spiega.
  const taskKnown = tasks && typeof tasks.open === 'number';
  const overdue = taskKnown ? (tasks.overdue || 0) : 0;
  root.querySelector('#oggi-kpi').innerHTML = [
    kpi({ label: t('tab.oggi.kpi_memories'), dotTone: 'lilac', value: n(s.memories?.total ?? 0),
          delta: s.memories?.today ? t('tab.oggi.kpi_today_delta', { count: s.memories.today }) : '' }),
    kpi({ label: t('tab.oggi.kpi_documents'), dotTone: 'aqua', value: n(s.documents?.total ?? 0),
          delta: s.documents?.today ? t('tab.oggi.kpi_today_delta', { count: s.documents.today }) : '',
          sub: t('tab.oggi.kpi_chunks', { count: s.documents?.chunks ?? 0, value: n(s.documents?.chunks ?? 0) }) }),
    kpi({ label: t('tab.oggi.kpi_tasks'), dotTone: 'amber', value: taskKnown ? n(tasks.open) : '—',
          delta: overdue ? t('tab.oggi.kpi_overdue', { count: overdue }) : '',
          tone: 'red',
          sub: taskKnown ? '' : t('tab.oggi.kpi_tasks_unknown') }),
    kpi({ label: t('tab.oggi.kpi_history'), dotTone: '', value: n(s.history?.days ?? 0),
          sub: s.history?.since ? t('tab.oggi.kpi_since',
            { date: d(s.history.since, { dateStyle: 'medium' }) }) : '' }),
  ].join('');
}

// ── Insight ──────────────────────────────────────────────────────────────────
// Tre stati, e tenerli distinti è metà del valore della card: `disabled` («non
// sto guardando»), `empty` («ho guardato e non ho niente da dirti») e `ok`.
// Confonderli è il difetto che il piano temeva al contrario — una card muta che
// sembra un giudizio invece di un interruttore spento.
function renderInsight(data) {
  const el = body('insight');
  const list = Array.isArray(data?.insights) ? data.insights : [];
  if (data?.status === 'disabled') {
    setMeta('insight', t('tab.oggi.insight_meta'));
    el.innerHTML = `<div class="oggi-blank">
      <div>${escHtml(t('tab.oggi.insight_off'))}</div>
      <div class="oggi-blank-why">${escHtml(t('tab.oggi.insight_why'))}</div>
    </div>`;
    return;
  }
  if (!list.length) {
    setMeta('insight', data?.generated_at ? agoText(data.generated_at) : t('tab.oggi.insight_meta_on'));
    el.innerHTML = `<div class="oggi-blank">
      <div>${escHtml(t('tab.oggi.insight_empty'))}</div>
      <div class="oggi-blank-why">${escHtml(t('tab.oggi.insight_none_why'))}</div>
    </div>`;
    return;
  }
  setMeta('insight', [t('tab.oggi.insight_count', { count: list.length }),
                      data.generated_at ? agoText(data.generated_at) : ''].filter(Boolean).join(' · '));
  el.innerHTML = list.map(i => `<div class="ins">
    <div class="ins-h">
      <span class="ins-k" data-tone="${escHtml(i.type)}">${escHtml(t(`tab.oggi.insight_type.${i.type}`, null, i.type))}</span>
      <button class="ins-x" data-action="ins-dismiss" data-id="${escHtml(i.id)}"
              title="${escHtml(t('tab.oggi.insight_dismiss'))}"
              aria-label="${escHtml(t('tab.oggi.insight_dismiss'))}">${icon('close', { size: 16 })}</button>
    </div>
    <div class="ins-t">${escHtml(i.text)}</div>
    <button class="ins-e" data-action="ins-evidence" data-id="${escHtml(i.id)}">
      ${escHtml(t('tab.oggi.insight_evidence', { count: i.evidence_ids.length }))}
    </button>
  </div>`).join('');
  // Le prove restano qui e non nel DOM: un `data-` con dodici UUID dentro è
  // markup che nessuno rilegge, e li vuole solo il click su «prove».
  INSIGHT_EVIDENCE = new Map(list.map(i => [i.id, i.evidence_ids]));
}

// id insight → id delle memorie che lo sostengono, per il modale delle prove.
let INSIGHT_EVIDENCE = new Map();

async function loadInsight() {
  try {
    renderInsight(await api(`/v1/insights?user_id=${encodeURIComponent(state.user)}&limit=5`));
  } catch (e) { fail('insight', e); }
}

/** Il modale «prove»: le memorie citate, testo intero, una per riga.
 *
 * È il motivo per cui un insight senza `evidence_ids` non viene nemmeno
 * scritto (`brain_core.facts.insights`): una segnalazione che non si può
 * controllare non si può nemmeno smentire, e in una dashboard di memoria
 * quella è la differenza fra uno strumento e un oracolo.
 */
async function showEvidence(id) {
  const ids = INSIGHT_EVIDENCE.get(id) || [];
  const bk = modal(`
    <h2 id="ins-ev-title" class="modal-t">${escHtml(t('tab.oggi.insight_evidence_title'))}</h2>
    <div id="ins-ev-body">${spinner()}</div>
    <div class="modal-foot">
      <button class="btn" data-action="ins-ev-close">${escHtml(t('common.close'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'ins-ev-title');
  bk.addEventListener('click', e => {
    if (e.target.dataset.action === 'ins-ev-close') bk.remove();
  });
  const box = bk.querySelector('#ins-ev-body');
  const mems = await Promise.all(ids.map(m =>
    api(`/v1/memories/${encodeURIComponent(m)}`).catch(() => null)));
  // Una memoria cancellata fra il caricamento della card e il click: la rotta
  // filtra già gli insight le cui prove non esistono più, ma fra le due
  // chiamate passa del tempo e la lista è in cache per un minuto.
  box.innerHTML = mems.map((m, k) => m
    ? `<div class="ins-ev">
         <div class="ins-ev-t">${escHtml(m.memory || m.text || '')}</div>
         <div class="ins-ev-m">${escHtml(m.created_at ? d(m.created_at, { dateStyle: 'medium' }) : '')}</div>
       </div>`
    : `<div class="ins-ev"><div class="ins-ev-m">${escHtml(t('tab.oggi.insight_evidence_gone', { id: ids[k] }))}</div></div>`
  ).join('') || empty(t('tab.oggi.insight_evidence_none'));
}

// ── Agenda ───────────────────────────────────────────────────────────────────
// La specifica assegna un colore fisso a tre calendari ("lavoro", "personale",
// "casa"): nomi che su questo CalDAV non esistono — qui il calendario si chiama
// "Family Calendar". Invece di cablare tre stringhe che non corrisponderanno a
// nulla, il colore si ricava dal nome con un hash stabile sulle tre tinte della
// specifica: lo stesso calendario ha sempre lo stesso colore, calendari diversi
// tendono a colori diversi, e nessuna configurazione è richiesta.
const CAL_TONES = ['accent', 'violet', 'amber'];
function calTone(name) {
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.codePointAt(0)) % 9973;
  return CAL_TONES[h % CAL_TONES.length];
}

function renderAgenda(events) {
  const el = body('agenda');
  // /v1/today mette un {error} al posto della lista quando la sezione fallisce
  // lato server: è il suo modo di isolare i guasti, e va distinto dal vuoto.
  if (!Array.isArray(events)) { el.innerHTML = empty(events?.error || t('tab.oggi.unavailable')); return; }
  setMeta('agenda', `${t('tab.oggi.agenda_source')} · ${t('tab.oggi.agenda_count', { count: events.length })}`);
  if (!events.length) { el.innerHTML = empty(t('tab.oggi.no_events')); return; }
  const todayIso = todayLocal();
  el.innerHTML = events.map(e => {
    const day = String(e.start || '').slice(0, 10);
    const tomorrow = day !== todayIso;
    const time = e.all_day ? '' : d(e.start, { hour: '2-digit', minute: '2-digit' });
    const mins = e.all_day ? 0
      : Math.round((new Date(e.end) - new Date(e.start)) / 60000);
    // Durata solo se positiva: in questo calendario molti eventi hanno end ==
    // start (promemoria puntuali), e «0 min» sarebbe rumore.
    const dur = Number.isFinite(mins) && mins > 0
      ? (mins < 60 ? t('tab.oggi.dur_min', { count: mins })
                   : t('tab.oggi.dur_hour', { count: Math.round(mins / 60) }))
      : '';
    const sub = [tomorrow ? t('tab.oggi.tomorrow') : '', e.location].filter(Boolean).join(' · ');
    return `<div class="ev">
      <div class="ev-when">
        <span class="ev-h">${escHtml(e.all_day ? t('tab.oggi.all_day') : time)}</span>
        ${dur ? `<span class="ev-d">${escHtml(dur)}</span>` : ''}
      </div>
      <span class="ev-bar" data-tone="${escHtml(calTone(e.calendar))}" aria-hidden="true"></span>
      <div class="ev-body">
        <div class="ev-t">${escHtml(e.summary || t('tab.oggi.untitled'))}</div>
        ${sub ? `<div class="ev-m">${escHtml(sub)}</div>` : ''}
      </div>
      ${e.calendar ? `<span class="ev-cal">${escHtml(e.calendar)}</span>` : ''}
    </div>`;
  }).join('');
}

// ── Task ─────────────────────────────────────────────────────────────────────
function renderTasks(tk) {
  const el = body('task');
  if (!tk || tk.error) { el.innerHTML = empty(tk?.error || t('tab.oggi.unavailable')); return; }
  // `configured: false`: this person has no task store linked yet (SPEC
  // §36.11) — an invitation to link it, not «nothing due».
  if (tk.configured === false) { el.innerHTML = empty(t('tab.oggi.tasks_not_linked')); return; }
  setMeta('task', t('tab.oggi.task_open', { count: tk.open_count ?? 0 }));
  const row = (task, late) => `<div class="tk">
    <input class="tick" type="checkbox" data-action="done-task"
           data-id="${escHtml(String(task.id))}"
           aria-label="${escHtml(t('tab.oggi.task_complete', { title: task.title || '' }))}">
    <span class="tk-t">${escHtml(task.title || t('tab.oggi.untitled'))}</span>
    ${task.due_date ? `<span class="tk-m" data-late="${escHtml(String(!!late))}">${escHtml(
      t('tab.oggi.task_due', { date: d(task.due_date, { dateStyle: 'short' }) }))}</span>` : ''}
  </div>`;
  let html = (tk.overdue || []).map(x => row(x, true)).join('')
           + (tk.due_soon || []).map(x => row(x, false)).join('');
  // `top` è il ripiego dell'API quando non c'è niente in scadenza: mostra i
  // primi task aperti, che è meglio di una card vuota su un elenco non vuoto.
  if (!html) html = (tk.top || []).slice(0, 4).map(x => row(x, false)).join('');
  el.innerHTML = html || empty(t('tab.oggi.no_tasks'));
}

// ── Persone ──────────────────────────────────────────────────────────────────
/** Iniziali per l'avatar: due al massimo, dai primi due token del nome. */
function initials(name) {
  return String(name || '?').trim().split(/\s+/).slice(0, 2)
    .map(w => [...w][0] || '').join('').toUpperCase() || '?';
}

function renderPeople(birthdays, reminders) {
  const el = body('people');
  const bd = Array.isArray(birthdays) ? birthdays : [];
  const rm = Array.isArray(reminders) ? reminders : [];
  // Meta solo se c'è qualcosa: «0 da vedere» sopra un corpo che già dice «nessun
  // compleanno né promemoria» è la stessa frase due volte, con due parole diverse.
  const nPeople = bd.length + rm.length;
  if (nPeople) setMeta('people', t('tab.oggi.people_count', { count: nPeople }));
  const row = (name, sub, kind) => `<div class="pp">
    <span class="pp-av" aria-hidden="true">${escHtml(initials(name))}</span>
    <div class="pp-body">
      <div class="pp-n">${escHtml(name || t('tab.oggi.untitled'))}</div>
      ${sub ? `<div class="pp-m">${escHtml(sub)}</div>` : ''}
    </div>
    <span class="pp-tag" data-kind="${escHtml(kind)}">${escHtml(t(`tab.oggi.people_${kind}`))}</span>
  </div>`;
  const html = bd.map(b => row(b.name, b.age ? t('tab.oggi.age', { count: b.age }) : '', 'birthday')).join('')
             + rm.map(r => row(r.contact_name || r.title,
                 [r.title, r.next_expected_date ? d(r.next_expected_date, { dateStyle: 'short' }) : '']
                   .filter(Boolean).join(' · '), 'reminder')).join('');
  el.innerHTML = html || empty(t('tab.oggi.no_people'));
}

// ── Salute sistema ───────────────────────────────────────────────────────────
/** Pallino di stato. Nome corto: ui-lint lo riconosce come helper di markup. */
function dot(ok) { return `<span class="sv-dot" data-ok="${escHtml(String(!!ok))}" aria-hidden="true"></span>`; }

function renderHealth(h) {
  const el = body('health');
  const svc = Array.isArray(h.services) ? h.services : [];
  const total = h.total ?? svc.length;
  setMeta('health', t('tab.oggi.health_ok', { ok: n(h.ok_count ?? 0), count: total, value: n(total) }));
  if (!svc.length) { el.innerHTML = empty(t('tab.oggi.unavailable')); return; }
  el.innerHTML = `<div class="sv-grid">${svc.map(s => `<div class="sv">
      ${dot(s.ok)}
      <span class="sv-n" title="${escHtml(s.name)}">${escHtml(s.name)}</span>
      <span class="sv-v">${escHtml(s.ok ? t('tab.oggi.health_ms', { ms: n(s.ms ?? 0) }) : t('tab.oggi.health_down'))}</span>
    </div>`).join('')}</div>`;
}

// ── Ingest recente ───────────────────────────────────────────────────────────
function renderIngest(rows) {
  const el = body('ingest');
  const list = Array.isArray(rows) ? rows : [];
  if (!list.length) { el.innerHTML = empty(t('tab.oggi.no_ingest')); return; }
  el.innerHTML = list.map(r => {
    // Tre stati distinti, e la distinzione è il punto della card:
    //   delta > 0  → «+N», verde: ha aggiunto roba;
    //   delta === 0 → «0», grigio: è girato e non c'era niente di nuovo;
    //   delta null → «—»: la data del watermark è illeggibile, quindi non si sa
    //                se ha aggiunto qualcosa. Un 0 qui direbbe una cosa falsa.
    const known = typeof r.delta === 'number';
    const tone = !known ? 'unknown' : r.delta > 0 ? 'add' : 'none';
    const label = !known ? '—' : r.delta > 0 ? t('tab.oggi.ingest_added', { count: r.delta, value: n(r.delta) }) : n(0);
    const bad = r.status && r.status !== 'complete';
    return `<div class="ig">
      <span class="ig-n" data-bad="${escHtml(String(!!bad))}"
            title="${escHtml(r.error || r.status || '')}">${escHtml(r.source || '?')}</span>
      <span class="ig-d" data-tone="${escHtml(tone)}"
            title="${escHtml(known ? '' : t('tab.oggi.ingest_unknown'))}">${escHtml(label)}</span>
      <span class="ig-t">${escHtml(agoText(r.at))}</span>
    </div>`;
  }).join('');
}

// ── Journal di ieri ──────────────────────────────────────────────────────────
function renderJournal(j) {
  const el = body('journal');
  if (!j) { el.innerHTML = empty(t('tab.oggi.no_journal')); return; }
  if (j.error) { el.innerHTML = empty(j.error); return; }
  const date = j.metadata?.date || '';
  if (date) setMeta('journal', d(date, { dateStyle: 'medium' }));
  // Il prefisso «[2026-07-29] » è già nella data della testata: ripeterlo
  // nell'incipit del testo ruba una riga di corpo su quattro.
  const text = String(j.memory || '').replace(/^\[\d{4}-\d{2}-\d{2}\]\s*/, '');
  const tags = Array.isArray(j.metadata?.tags) ? j.metadata.tags : [];
  el.innerHTML = `<p class="jr-t">${escHtml(text.slice(0, 320))}${escHtml(text.length > 320 ? '…' : '')}</p>
    ${tags.length ? `<div class="jr-tags">${tags.map(x =>
      `<span class="jr-tag" data-tag="${escHtml(x)}">#${escHtml(x)}</span>`).join('')}</div>` : ''}`;
}

// ── Ask bar ──────────────────────────────────────────────────────────────────
/**
 * La domanda va al dock ERI, che è la superficie conversazionale della
 * specifica. Passa dal form del dock e non da una funzione esportata di
 * dock.js di proposito: `requestSubmit()` scatena lo stesso gestore che
 * scatenerebbe l'utente scrivendo lì, quindi non c'è un secondo percorso da
 * mantenere — e non serve toccare dock.js, che è di un'altra fase.
 *
 * Su mobile il dock è `display:none` (mobile.css): `askDock()` porta allora la
 * domanda nella scheda ERI, che lì ne prende il posto (handoff PWA). Il
 * ripiego su Cerca resta per un dock che non risponde affatto.
 */
async function ask(q) {
  const text = String(q || '').trim();
  if (!text) return;
  const input = root.querySelector('#oggi-ask-input');
  // `askDock()` e non `#dock-input`/`#dock-form`: era l'unico accoppiamento che
  // si sarebbe rotto in silenzio, perché un id rinominato nel dock avrebbe fatto
  // ripiegare la barra su Cerca senza che nessuno lo notasse. Ora un cambio là
  // diventa un errore di import. È anche il dock a decidere se è utilizzabile —
  // su mobile è display:none e lo sa lui, non noi.
  const dock = await import('../dock.js');
  if (dock.askDock(text)) {
    if (input) input.value = '';
    return;
  }
  await showTab('cerca');
  const box = document.getElementById('ask-input');
  if (!box) { toast(t('tab.oggi.ask_failed')); return; }
  box.value = text;
  (await import('./cerca.js')).refresh();
}

// ── Quick action ─────────────────────────────────────────────────────────────
function quickMemory() {
  const bk = modal(`
    <h2 id="qa-mem-title" class="modal-t">${escHtml(t('tab.oggi.new_memory'))}</h2>
    <textarea id="qa-mem-text" rows="4" placeholder="${escHtml(t('tab.oggi.memory_hint'))}"
              style="width:100%"></textarea>
    <div class="modal-foot">
      <button class="btn" data-action="qa-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="qa-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'qa-mem-title');
  setTimeout(() => bk.querySelector('#qa-mem-text').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'qa-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'qa-save') return;
    const content = bk.querySelector('#qa-mem-text').value.trim();
    if (!content) return;
    try {
      await api('/v1/memories/', { body: { messages: [{ role: 'user', content }],
        user_id: state.user, metadata: { source: 'manual', source_ui: 'dashboard-oggi' } } });
      bk.remove();
      toast(t('tab.oggi.memory_saved'));
      // Il KPI Memorie è appena cambiato: la cache di /v1/stats va invalidata,
      // altrimenti la home mostra il totale di prima e sembra che il salvataggio
      // non abbia funzionato.
      brainStats(true).then(renderKpi).catch(() => { /* il toast ha già parlato */ });
    } catch (err) { toast(t('tab.oggi.save_error', { message: err.message })); }
  });
}

async function quickTask() {
  // The lists of the person's own task store (CalDAV or their Vikunja, via
  // brain-assist). Best effort: without them the task goes to the default list.
  let lists = [];
  let defaultList = null;
  try {
    const r = await api(`/v1/tasks/lists?user_id=${encodeURIComponent(state.user)}`);
    lists = (r?.lists || []).filter(l => !l.readonly);
    defaultList = r?.default_list_id || null;
  } catch { /* select vuota: il titolo basta */ }
  const bk = modal(`
    <h2 id="qa-task-title" class="modal-t">${escHtml(t('tab.oggi.new_task'))}</h2>
    <div class="modal-body">
      <input id="qa-task-text" type="text" placeholder="${escHtml(t('tab.oggi.task_title'))}">
      <div class="modal-row">
        <select id="qa-task-proj" style="flex:1" aria-label="${escHtml(t('tab.oggi.task_project'))}">${
          lists.map(l => `<option value="${escHtml(String(l.id))}"${l.id === defaultList ? ' selected' : ''}>${escHtml(l.name)}</option>`).join('')}</select>
        <input id="qa-task-due" type="date" aria-label="${escHtml(t('tab.oggi.task_due_label'))}">
      </div>
      <div class="modal-foot">
        <button class="btn" data-action="qa-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="qa-save">${escHtml(t('tab.oggi.create'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'qa-task-title');
  setTimeout(() => bk.querySelector('#qa-task-text').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'qa-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'qa-save') return;
    const title = bk.querySelector('#qa-task-text').value.trim();
    if (!title) return;
    const payload = { title, user_id: state.user };
    const listId = bk.querySelector('#qa-task-proj').value;
    if (listId) payload.list_id = listId;
    // A due DAY (YYYY-MM-DD), not a fake noon UTC: the task store keeps
    // «all day» and «at a time» apart (SPEC §36.2).
    const due = bk.querySelector('#qa-task-due').value;
    if (due) payload.due = due;
    try {
      await api('/v1/tasks/', { body: payload });
      bk.remove();
      toast(t('tab.oggi.task_created'));
      brainStats(true).then(renderKpi).catch(() => {});
      await load(true);
    } catch (err) { toast(t('tab.oggi.save_error', { message: errMessage(err) })); }
  });
}

async function quickEvent() {
  const { openEventModal } = await import('./calendario.js');
  openEventModal(null, load);
}

// ── Delegazione dei click ────────────────────────────────────────────────────
async function handleClick(e) {
  const askBtn = e.target.closest('[data-ask]');
  if (askBtn) return ask(askBtn.dataset.ask);
  const act = e.target.closest('[data-action]')?.dataset.action;
  if (!act) return;
  if (act.startsWith('go-')) return showTab(act.slice(3));
  if (act === 'qa-voice') return showTab('voce');
  if (act === 'qa-note') {   // ERI's own notes (ERI Note's), not the wiki (SPEC §214)
    await showTab('note');
    return (await import('./note.js')).openComposer();
  }
  if (act === 'qa-mem') return quickMemory();
  if (act === 'qa-task') return quickTask();
  if (act === 'qa-event') return quickEvent();
  if (act === 'ins-evidence') return showEvidence(e.target.closest('[data-id]').dataset.id);
  if (act === 'ins-dismiss') {
    const id = e.target.closest('[data-id]').dataset.id;
    // La riga sparisce prima della risposta: «Ignora» deve sembrare immediato,
    // ed è l'unica azione della home che non cambia nulla di irreversibile —
    // se la chiamata fallisce, il ricaricamento la rimette dov'era.
    e.target.closest('.ins')?.remove();
    try {
      await api(`/v1/insights/${encodeURIComponent(id)}/dismiss`,
                { body: { user_id: state.user } });
    } catch (err) {
      toast(t('tab.oggi.save_error', { message: errMessage(err) }));
      await loadInsight();
    }
  }
  if (act === 'done-task') {
    const id = e.target.dataset.id;
    try {
      await api(`/v1/tasks/${encodeURIComponent(id)}`,
                { method: 'PATCH', body: { done: true, user_id: state.user } });
      toast(t('tab.oggi.task_done'));
      brainStats(true).then(renderKpi).catch(() => {});
      await load(true);
    } catch (err) {
      // La spunta è già disegnata dal browser: se la chiamata fallisce va
      // rimessa a posto, o la riga resta barrata mentre il task è ancora aperto.
      e.target.checked = false;
      toast(t('tab.oggi.save_error', { message: err.message }));
    }
  }
}
