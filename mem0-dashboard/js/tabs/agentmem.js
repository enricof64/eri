/**
 * Tab AgentMem — sessioni, osservazioni e smart-search di agentmemory.
 * Tutte le rotte passano dal DOPPIO prefisso (nginx riscrive /api/agentmemory/):
 *   GET  /api/agentmemory/agentmemory/health
 *   GET  /api/agentmemory/agentmemory/sessions
 *   GET  /api/agentmemory/agentmemory/observations?sessionId=&limit=
 *   POST /api/agentmemory/agentmemory/smart-search
 * Legame col brain: GET /api/v1/sessions/?limit=200 (le sessioni di chi guarda)
 *
 * Restyling + i18n nello stesso passaggio (UI refactor plan §3.3).
 *
 * LA «GRIGLIA CARD AGENTE» DELLA SPECIFICA NON HA UN'ENTITÀ DIETRO.
 * README §AgentMem chiede card con pallino di stato, nome dell'agente, harness,
 * ruolo, osservazioni e ultima attività. Misurato sulle risposte vere:
 *   /sessions → { cwd, endedAt, firstPrompt, id, observationCount, project,
 *                 startedAt, status, updatedAt }
 * su 196 sessioni, e nient'altro: nessun nome di agente, nessun harness, nessun
 * ruolo. Non esiste nemmeno una rotta /agents (provata: risposta vuota).
 * agentmemory registra *sessioni*, non una flotta di agenti con un'anagrafica.
 *
 * La griglia resta, con la stessa grammatica visiva, applicata all'unica entità
 * che quei dati aggregano davvero: il PROGETTO. Pallino = ha una sessione
 * aperta; nome mono = il progetto; a destra il numero di sessioni al posto
 * dell'harness; sotto il percorso di lavoro al posto del ruolo; nel piede
 * osservazioni e ultima attività, che sono i due campi della specifica che
 * esistono per davvero. Inventare un nome di agente e un harness plausibili
 * significherebbe scrivere a schermo qualcosa che nessuna riga di dati sostiene.
 *
 * Anche «confidenza / origine» nel piede delle righe è vero solo a metà, e in
 * modo diverso nei due percorsi:
 *   · dettaglio di sessione → l'osservazione ha `confidence` e `type`;
 *   · smart-search → risposta in modalità `compact`, che restituisce solo
 *     obsId/score/sessionId/timestamp/title/type. Niente `confidence` e niente
 *     `narrative`; passare `mode: "full"` non cambia la risposta (provato).
 * Quindi le righe di ricerca mostrano lo score, che è il dato che c'è.
 */
import { escHtml, spinner, empty, icon, orb } from '../ui.js';
import { t, n, d } from '../i18n.js';

let root;
let amSessions = [];
let amBrainLinks = {};       // UUID di sessione → record di coding session nel brain
let projectFilter = null;    // progetto selezionato nella griglia, o null = tutti

const AMEM = '/api/agentmemory/agentmemory';
const SESSION_LIMIT = 40;

/* A stable tone per project: the same project, the same dot everywhere (the
 * project row, the session row, the observation). Tone names, not colours:
 * the dot classes map them to tokens, so both themes follow. */
const PROJECT_TONES = ['aqua', 'lilac', 'amber', 'rose', 'ink'];   // .tdot / .am-obs data-tone
function projectTone(name) {
  let h = 0;
  for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return PROJECT_TONES[h % PROJECT_TONES.length];
}

// ── ingresso del modulo ──────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  projectFilter = null;
  // Nessun <h1>: titolo e sottotitolo li mette la topbar (topbar.agentmem.*).
  el.innerHTML = `
    <section class="am" aria-label="${escHtml(t('tab.agentmem.region'))}">
      <div id="am-stats" class="am-kpis">${spinner()}</div>
      <div id="am-alerts"></div>

      <div class="am-cols">
        <div class="am-side">
          <div class="am-card">
            <div class="am-card-head">
              <span class="am-card-icon" aria-hidden="true">${icon('folder', { size: 19 })}</span>
              <span class="am-card-title">${escHtml(t('tab.agentmem.projects_title'))}</span>
            </div>
            <div id="am-projects" class="am-projects"></div>
          </div>
          <div class="am-card">
            <div class="am-card-head">
              <span class="am-card-icon" aria-hidden="true">${icon('history', { size: 19 })}</span>
              <span class="am-card-title">${escHtml(t('tab.agentmem.sessions_title'))}</span>
              <span id="am-sessions-note" class="am-card-note"></span>
            </div>
            <div id="am-sessions-list">${spinner()}</div>
          </div>
        </div>

        <div class="am-card am-card--obs">
          <div class="am-card-head">
            <span class="am-card-icon" aria-hidden="true">${icon('memory', { size: 19 })}</span>
            <span class="am-card-title">${escHtml(t('tab.agentmem.obs_title'))}</span>
            <span id="am-detail-note" class="am-card-note"></span>
          <button type="button" class="icon-btn am-icon-btn" data-action="am-refresh"
                  aria-label="${escHtml(t('tab.agentmem.refresh'))}"
                  title="${escHtml(t('tab.agentmem.refresh'))}">${icon('refresh', { size: 17 })}</button>
          </div>
          <!-- Smart search as an ask bar (DESIGN.md §2): orb, field, primary pill. -->
          <div class="am-search">
            <span class="am-search-orb" aria-hidden="true">${orb(22, { nohalo: true })}</span>
            <input id="am-search" type="search" autocomplete="off"
                   placeholder="${escHtml(t('tab.agentmem.search_placeholder'))}"
                   aria-label="${escHtml(t('tab.agentmem.search_label'))}">
            <button type="button" class="am-search-go" data-action="am-search">${escHtml(t('tab.agentmem.search_go'))}</button>
          </div>
          <div id="am-detail">
            <p class="am-placeholder">${escHtml(t('tab.agentmem.obs_placeholder'))}</p>
          </div>
        </div>
      </div>
    </section>`;

  root.addEventListener('click', handleClick);
  root.querySelector('#am-search').addEventListener('keydown', e => {
    if (e.key === 'Enter') doSearch();
  });

  await loadAgentMem();
}

export async function refresh() { if (root) await loadAgentMem(); }

// ── caricamento principale ───────────────────────────────────────────────────
async function loadAgentMem() {
  const stats = root.querySelector('#am-stats');
  if (!stats) return;
  stats.innerHTML = spinner();

  let health = null;

  // Le tre chiamate falliscono in isolamento, di proposito: agentmemory giù non
  // deve nascondere le coding session del brain, e viceversa.
  try {
    const r = await fetch(`${AMEM}/health`);
    health = (await r.json()).health || {};
  } catch {}

  try {
    const r = await fetch(`${AMEM}/sessions`);
    amSessions = ((await r.json()).sessions || [])
      // Le sessioni senza `id` esistono davvero nella risposta (quattro su 196,
      // con il solo endedAt): sono righe monche di cui non si può chiedere
      // un'osservazione, e in elenco sarebbero voci che non si aprono.
      .filter(s => s.id)
      .sort((a, b) => (b.startedAt || '').localeCompare(a.startedAt || ''));
  } catch { amSessions = []; }

  try {
    // Nessun user_id: il server risponde per chi guarda (le proprie sessioni
    // di coding). Prima qui c'era un nome cablato, che mostrava le sessioni di
    // quella persona a chiunque aprisse la scheda (audit 2026-10-11 #1/#10).
    // Le sessioni di agentmemory qui sopra passano dal gateway: ognuno vede
    // quelle dei propri agenti, l'amministratore tutte.
    const r = await fetch('/api/v1/sessions/?limit=200');
    amBrainLinks = {};
    for (const rec of ((await r.json()).results || []))
      if (rec.metadata?.session_id) amBrainLinks[rec.metadata.session_id] = rec;
  } catch { amBrainLinks = {}; }

  renderStats(health);
  renderProjects();
  renderSessions();
}

// ── KPI ──────────────────────────────────────────────────────────────────────
function renderStats(health) {
  const up = !!health && health.status === 'healthy';
  const obsTotal = amSessions.reduce((acc, s) => acc + (s.observationCount || 0), 0);
  const rss = health?.memory?.rss;

  root.querySelector('#am-stats').innerHTML = [
    amKpi(t('tab.agentmem.kpi_status'),
      t(up ? 'tab.agentmem.online' : 'tab.agentmem.offline'),
      t('tab.agentmem.uptime', { value: fmtUptime(health?.uptimeSeconds) }),
      up ? 'ok' : 'ko'),
    amKpi(t('tab.agentmem.kpi_sessions'), n(amSessions.length), t('tab.agentmem.kpi_sessions_sub')),
    amKpi(t('tab.agentmem.kpi_observations'), n(obsTotal), t('tab.agentmem.kpi_observations_sub')),
    // Byte → MB con l'unità formattata da Intl, non concatenata a mano: è la
    // stessa disciplina delle date, e l'abbreviazione dell'unità è dato CLDR.
    amKpi(t('tab.agentmem.kpi_rss'),
      rss ? n(rss / 1048576, { style: 'unit', unit: 'megabyte', unitDisplay: 'short',
                               maximumFractionDigits: 0 }) : '—',
      t('tab.agentmem.kpi_rss_sub')),
  ].join('');

  // `alerts` e `notes` sono i due canali con cui agentmemory dice che sta per
  // stare male (l'heap all'85% era lì e non si vedeva da nessuna parte).
  const warns = [...(health?.alerts || []), ...(health?.notes || [])];
  root.querySelector('#am-alerts').innerHTML = warns.length
    ? `<div class="am-alert" role="status">${warns.map(w =>
        `<span class="am-alert-item">${escHtml(String(w))}</span>`).join('')}</div>`
    : '';
}

/** Una cella KPI. Nome corto perché ui-lint la conosce come helper di markup. */
function amKpi(label, value, sub, tone) {
  return `<div class="am-kpi">
    <div class="am-kpi-l">${escHtml(label)}</div>
    <div class="am-kpi-v"${tone ? ` data-tone="${escHtml(tone)}"` : ''}>${escHtml(value)}</div>
    <div class="am-kpi-s">${escHtml(sub)}</div>
  </div>`;
}

// ── griglia dei progetti ─────────────────────────────────────────────────────
function renderProjects() {
  const box = root.querySelector('#am-projects');
  if (!box) return;

  const byProject = new Map();
  for (const s of amSessions) {
    const key = s.project || t('tab.agentmem.no_project');
    const p = byProject.get(key) || { name: key, sessions: 0, obs: 0, active: 0, last: '', cwd: '' };
    p.sessions++;
    p.obs += s.observationCount || 0;
    if (s.status === 'active') p.active++;
    // `updatedAt` manca su un terzo delle sessioni; `startedAt` c'è sempre.
    const at = s.updatedAt || s.endedAt || s.startedAt || '';
    if (at > p.last) { p.last = at; p.cwd = s.cwd || ''; }
    byProject.set(key, p);
  }
  if (!byProject.size) { box.innerHTML = empty(t('tab.agentmem.projects_empty')); return; }

  const projects = [...byProject.values()].sort((a, b) => b.last.localeCompare(a.last));
  // A list (DESIGN.md §4), names ellipsised; the full name and path stay in
  // the title. A project with an active session says so with a badge.
  box.innerHTML = projects.map(p => `
    <button type="button" class="am-project${p.name === projectFilter ? ' active' : ''}"
            data-action="am-project" data-project="${escHtml(p.name)}"
            aria-pressed="${escHtml(String(p.name === projectFilter))}"
            title="${escHtml(p.cwd ? `${p.name} — ${p.cwd}` : p.name)}">
      <span class="tdot" data-tone="${escHtml(projectTone(p.name))}" aria-hidden="true"></span>
      <span class="am-project-name">${escHtml(p.name)}</span>
      ${p.active > 0 ? `<span class="sbadge" data-tone="aqua">${escHtml(t('tab.agentmem.status_active', null, 'active').toUpperCase())}</span>` : ''}
      <span class="am-project-count">${escHtml(t('tab.agentmem.sessions_count', { count: p.sessions, n: n(p.sessions) }))}</span>
    </button>`).join('');
}

// ── elenco delle sessioni ────────────────────────────────────────────────────
function renderSessions() {
  const list = root.querySelector('#am-sessions-list');
  const note = root.querySelector('#am-sessions-note');
  if (!list) return;

  const rows = projectFilter
    ? amSessions.filter(s => (s.project || t('tab.agentmem.no_project')) === projectFilter)
    : amSessions;

  if (!rows.length) {
    list.innerHTML = empty(t(projectFilter ? 'tab.agentmem.sessions_empty_project'
                                           : 'tab.agentmem.sessions_empty'));
    if (note) note.textContent = '';
    return;
  }

  const shown = Math.min(rows.length, SESSION_LIMIT);
  if (note) note.textContent = t('tab.agentmem.sessions_shown',
    { shown: n(shown), total: n(rows.length) });

  list.innerHTML = rows.slice(0, SESSION_LIMIT).map(s => {
    // Il prompt è tagliato a 110 caratteri come prima; il taglio sta nel CSS
    // solo per l'ellissi, perché una riga da 4 kB di prompt nel DOM la si paga
    // comunque anche se non si vede.
    const prompt = s.firstPrompt || t('tab.agentmem.no_prompt');
    const tone = { completed: 'ink', active: 'aqua', abandoned: 'amber' }[s.status] || 'amber';
    return `<button type="button" class="am-session" data-action="am-session" data-id="${escHtml(s.id)}">
      <span class="tdot" data-tone="${escHtml(projectTone(s.project || t('tab.agentmem.no_project')))}" aria-hidden="true"></span>
      <span class="am-session-main">
      <span class="am-session-prompt">${escHtml(prompt.slice(0, 110))}</span>
      <span class="am-session-meta">
        <span class="sbadge" data-tone="${escHtml(tone)}">${escHtml(t(`tab.agentmem.status_${s.status}`, null, s.status || '').toUpperCase())}</span>
        <span>${escHtml(d(s.startedAt, { dateStyle: 'short', timeStyle: 'short' }))}</span>
        <span>${escHtml(s.project || t('tab.agentmem.no_project'))}</span>
        <span>${escHtml(t('tab.agentmem.obs_count', { count: s.observationCount || 0, n: n(s.observationCount || 0) }))}</span>
        ${amBrainLinks[s.id] ? `<span class="sbadge" data-tone="lilac" title="${escHtml(t('tab.agentmem.brain_linked'))}">${escHtml(t('tab.agentmem.brain'))}</span>` : ''}
      </span>
      </span>
    </button>`;
  }).join('');
}

// ── dettaglio di una sessione ────────────────────────────────────────────────
async function selectSession(id) {
  const s = amSessions.find(x => x.id === id);
  if (!s) return;

  for (const el of root.querySelectorAll('.am-session'))
    el.classList.toggle('active', el.dataset.id === id);

  const det = root.querySelector('#am-detail');
  const note = root.querySelector('#am-detail-note');
  if (note) note.textContent = (s.firstPrompt || s.id).slice(0, 60);
  det.innerHTML = spinner();

  try {
    const r = await fetch(`${AMEM}/observations?sessionId=${encodeURIComponent(s.id)}&limit=100`);
    const obs = (await r.json()).observations || [];
    const brain = amBrainLinks[s.id];
    const tone = projectTone(s.project || t('tab.agentmem.no_project'));

    // La coding session del brain in testa: è la stessa sessione vista dall'altro
    // lato del ponte, ed è l'unico blocco con un riassunto scritto in italiano.
    const brainBlock = brain ? `
      <article class="am-obs am-obs--brain">
        <div class="am-obs-head">
          <span class="am-obs-tag">${escHtml(t('tab.agentmem.brain'))}</span>
          <span class="am-obs-title">${escHtml(t('tab.agentmem.brain_session'))}</span>
          <span class="am-obs-meta">${escHtml(d(brain.created_at, { dateStyle: 'medium' }))}</span>
        </div>
        <div class="am-obs-text">${escHtml((brain.memory || '').slice(0, 1200))}</div>
      </article>` : '';

    if (!obs.length && !brainBlock) { det.innerHTML = empty(t('tab.agentmem.obs_empty')); return; }

    det.innerHTML = brainBlock + obs.map(o => `
      <article class="am-obs${escHtml(obsMod(o.type))}" data-tone="${escHtml(tone)}">
        <div class="am-obs-head">
          <span class="am-obs-tag">${escHtml(t(`tab.agentmem.type.${o.type}`, null, o.type || ''))}</span>
          <span class="am-obs-title">${escHtml(o.title || '')}</span>
          <span class="am-obs-meta">${escHtml(d(o.timestamp, { timeStyle: 'short' }))}</span>
        </div>
        <div class="am-obs-text">${escHtml(obsText(o).slice(0, 1500))}</div>
        ${typeof o.confidence === 'number'
          ? `<div class="am-obs-foot">${escHtml(t('tab.agentmem.confidence',
               { value: n(o.confidence, { style: 'percent', maximumFractionDigits: 0 }) }))}</div>`
          : ''}
      </article>`).join('');
  } catch (e) {
    det.innerHTML = empty(t('tab.agentmem.error', { message: e.message }));
  }
}

// ── smart-search ─────────────────────────────────────────────────────────────
async function doSearch() {
  const q = root.querySelector('#am-search')?.value.trim();
  const det = root.querySelector('#am-detail');
  const note = root.querySelector('#am-detail-note');
  if (!q) {
    // Campo svuotato = si torna allo stato di partenza, non una ricerca vuota
    // che l'API accetterebbe restituendo il primo che capita.
    if (note) note.textContent = '';
    det.innerHTML = `<p class="am-placeholder">${escHtml(t('tab.agentmem.obs_placeholder'))}</p>`;
    for (const el of root.querySelectorAll('.am-session')) el.classList.remove('active');
    return;
  }

  if (note) note.textContent = t('tab.agentmem.search_note', { query: q });
  det.innerHTML = spinner();

  try {
    const r = await fetch(`${AMEM}/smart-search`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: q, limit: 15 }),
    });
    const results = (await r.json()).results || [];
    if (!results.length) { det.innerHTML = empty(t('tab.agentmem.search_empty')); return; }

    det.innerHTML = results.map(o => {
      // Il chip riporta il risultato al progetto da cui viene: la risposta dà
      // solo `sessionId`, e senza questa risoluzione una riga «Bash · score
      // 0,016» non dice da dove arriva.
      const s = amSessions.find(x => x.id === o.sessionId);
      const project = s?.project || t('tab.agentmem.no_project');
      return `<article class="am-obs${escHtml(obsMod(o.type))}" data-tone="${escHtml(projectTone(project))}">
        <div class="am-obs-head">
          <span class="am-obs-tag">${escHtml(t(`tab.agentmem.type.${o.type}`, null, o.type || ''))}</span>
          <span class="am-obs-title">${escHtml(o.title || '')}</span>
          <span class="am-obs-meta">${escHtml(d(o.timestamp, { dateStyle: 'short' }))}</span>
        </div>
        ${o.narrative ? `<div class="am-obs-text">${escHtml(obsText(o).slice(0, 400))}</div>` : ''}
        <div class="am-obs-foot">
          <span class="am-chip">${escHtml(project)}</span>
          <span>${escHtml(t('tab.agentmem.score', { value: n(o.score || 0, { maximumFractionDigits: 3 }) }))}</span>
        </div>
      </article>`;
    }).join('');
  } catch (e) {
    det.innerHTML = empty(t('tab.agentmem.error', { message: e.message }));
  }
}

// ── helper ───────────────────────────────────────────────────────────────────
/* Il tipo dell'osservazione arriva dall'API come identificatore: è vocabolario
 * dell'interfaccia e si traduce, su chiave derivata e con ripiego sul valore
 * grezzo, così un tipo nuovo lato server compare invece di sparire.
 *
 * La chiave è PUNTATA (`type.other`) e non con underscore (`type_other`): il
 * suffisso `_other` è una categoria di plurale CLDR, e i18n-lint leggerebbe la
 * famiglia `type` come un plurale a cui mancano `one` e `many`. Sono dodici
 * tipi visti sulle risposte vere: conversation, command_run, subagent,
 * file_read/write/edit, search, web_fetch, notification, decision, error, other. */

/** Modificatore di classe per il tipo di osservazione. I due che meritano un
 *  colore sono la decisione (`--amber`, come nella specifica) e l'errore, che
 *  prima si perdeva in mezzo a trecento `command_run` identici. */
function obsMod(type) {
  if (type === 'decision') return ' am-obs--decision';
  if (type === 'error') return ' am-obs--error';
  return '';
}

/**
 * Testo leggibile di un'osservazione.
 *
 * Per i `command_run` — che sono l'85% dello store — `narrative` non è prosa ma
 * due oggetti JSON incollati con " | ": l'invocazione dello strumento e il suo
 * risultato completo, stdout compreso. Riversato a schermo com'era prima, un
 * pannello di osservazioni è un muro di virgolette escapate.
 *
 * Si prova a leggere il primo dei due e a tenerne `description` e `command`,
 * che sono le uniche due cose che un umano vuole vedere. Tutto è dentro un
 * try: un formato diverso, o un giorno in cui agentmemory smette di incollare
 * JSON, ricade sul testo grezzo invece di svuotare la riga.
 */
function obsText(o) {
  const raw = o.narrative || '';
  if (!raw.startsWith('{')) return raw;
  try {
    const head = JSON.parse(raw.split(' | ')[0]);
    const parts = [head.description, head.command].filter(v => typeof v === 'string' && v.trim());
    if (parts.length) return parts.join('\n');
  } catch {}
  return raw;
}

/**
 * Secondi di uptime → «3 gg 4 h».
 * Le unità arrivano da Intl e non da chiavi di traduzione: «gg»/«h»/«min» e la
 * loro posizione rispetto al numero sono dati CLDR, già corretti in ogni lingua,
 * e scriverli a mano vuol dire sbagliarli alla terza (stessa scelta di agoText
 * in ui.js).
 */
function fmtUptime(sec) {
  if (sec == null) return '—';
  const u = (v, unit) => n(v, { style: 'unit', unit, unitDisplay: 'short', maximumFractionDigits: 0 });
  const days = Math.floor(sec / 86400);
  const hours = Math.floor(sec % 86400 / 3600);
  const mins = Math.floor(sec % 3600 / 60);
  if (days) return `${u(days, 'day')} ${u(hours, 'hour')}`;
  if (hours) return `${u(hours, 'hour')} ${u(mins, 'minute')}`;
  return u(mins, 'minute');
}

// ── delega degli eventi ──────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('[data-action="am-refresh"]')) { loadAgentMem(); return; }
  if (e.target.closest('[data-action="am-search"]')) { doSearch(); return; }

  const proj = e.target.closest('[data-action="am-project"]');
  if (proj) {
    // Secondo clic sullo stesso progetto = filtro tolto. Un pulsante che si
    // accende e non si spegne costringe a ricaricare la scheda per vedere tutto.
    projectFilter = projectFilter === proj.dataset.project ? null : proj.dataset.project;
    renderProjects();
    renderSessions();
    return;
  }

  const sess = e.target.closest('[data-action="am-session"]');
  if (sess) selectSession(sess.dataset.id);
}
