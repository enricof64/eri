/**
 * AgentMem tab — agentmemory sessions, observations and smart-search.
 * All routes go through the DOUBLE prefix (nginx rewrites /api/agentmemory/):
 *   GET  /api/agentmemory/agentmemory/health
 *   GET  /api/agentmemory/agentmemory/sessions
 *   GET  /api/agentmemory/agentmemory/observations?sessionId=&limit=
 *   POST /api/agentmemory/agentmemory/smart-search
 * Link to the brain: GET /api/v1/sessions/?limit=200 (the viewer's sessions)
 *
 * Restyling + i18n in the same pass (UI refactor plan §3.3).
 *
 * THE SPEC'S «AGENT CARD GRID» HAS NO ENTITY BEHIND IT.
 * README §AgentMem asks for cards with a status dot, agent name, harness,
 * role, observations and last activity. Measured on the real responses:
 *   /sessions → { cwd, endedAt, firstPrompt, id, observationCount, project,
 *                 startedAt, status, updatedAt }
 * over 196 sessions, and nothing else: no agent name, no harness, no
 * role. There is not even a /agents route (tried: empty response).
 * agentmemory records *sessions*, not a fleet of agents with a registry.
 *
 * The grid stays, with the same visual grammar, applied to the only entity
 * that this data really aggregates: the PROJECT. Dot = has an open
 * session; mono name = the project; on the right the number of sessions in place of
 * the harness; below the working path in place of the role; in the footer
 * observations and last activity, which are the two spec fields that
 * really exist. Inventing a plausible agent name and harness
 * would mean writing on screen something that no row of data supports.
 *
 * Also «confidence / origin» in the row footer is only half true, and
 * in different ways on the two paths:
 *   · session detail → the observation has `confidence` and `type`;
 *   · smart-search → response in `compact` mode, which returns only
 *     obsId/score/sessionId/timestamp/title/type. No `confidence` and no
 *     `narrative`; passing `mode: "full"` doesn't change the response (tried).
 * So the search rows show the score, which is the datum that is there.
 */
import { escHtml, spinner, empty, icon, orb } from '../ui.js';
import { t, n, d } from '../i18n.js';

let root;
let amSessions = [];
let amBrainLinks = {};       // session UUID → coding session record in the brain
let projectFilter = null;    // project selected in the grid, or null = all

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

// ── module entry ──────────────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  projectFilter = null;
  // No <h1>: title and subtitle are set by the topbar (topbar.agentmem.*).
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

  // The three calls fail in isolation, on purpose: agentmemory being down must not
  // hide the brain's coding sessions, and vice versa.
  try {
    const r = await fetch(`${AMEM}/health`);
    health = (await r.json()).health || {};
  } catch {}

  try {
    const r = await fetch(`${AMEM}/sessions`);
    amSessions = ((await r.json()).sessions || [])
      // Sessions without an `id` really exist in the response (four out of 196,
      // with only endedAt): they are truncated rows for which no observation
      // can be requested, and in the list they would be entries that don't open.
      .filter(s => s.id)
      .sort((a, b) => (b.startedAt || '').localeCompare(a.startedAt || ''));
  } catch { amSessions = []; }

  try {
    // No user_id: the server answers for the viewer (their own coding
    // sessions). There used to be a hardcoded name here, which showed that person's sessions
    // to anyone opening the tab (audit 2026-10-11 #1/#10).
    // The agentmemory sessions above go through the gateway: everyone sees
    // those of their own agents, the administrator all of them.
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
    // Bytes → MB with the unit formatted by Intl, not concatenated by hand: it is
    // the same discipline as dates, and the unit abbreviation is CLDR data.
    amKpi(t('tab.agentmem.kpi_rss'),
      rss ? n(rss / 1048576, { style: 'unit', unit: 'megabyte', unitDisplay: 'short',
                               maximumFractionDigits: 0 }) : '—',
      t('tab.agentmem.kpi_rss_sub')),
  ].join('');

  // `alerts` and `notes` are the two channels through which agentmemory says it is about to
  // get sick (the heap at 85% was there and was visible nowhere).
  const warns = [...(health?.alerts || []), ...(health?.notes || [])];
  root.querySelector('#am-alerts').innerHTML = warns.length
    ? `<div class="am-alert" role="status">${warns.map(w =>
        `<span class="am-alert-item">${escHtml(String(w))}</span>`).join('')}</div>`
    : '';
}

/** A KPI cell. Short name because ui-lint knows it as a markup helper. */
function amKpi(label, value, sub, tone) {
  return `<div class="am-kpi">
    <div class="am-kpi-l">${escHtml(label)}</div>
    <div class="am-kpi-v"${tone ? ` data-tone="${escHtml(tone)}"` : ''}>${escHtml(value)}</div>
    <div class="am-kpi-s">${escHtml(sub)}</div>
  </div>`;
}

// ── project grid ──────────────────────────────────────────────────────────────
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
    // `updatedAt` is missing on a third of the sessions; `startedAt` is always there.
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

// ── session list ──────────────────────────────────────────────────────────────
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
    // The prompt is cut at 110 characters as before; the cut lives in CSS
    // only for the ellipsis, because a 4 kB prompt line in the DOM is paid for
    // anyway even if it isn't seen.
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

// ── session detail ────────────────────────────────────────────────────────────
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

    // The brain's coding session at the top: it is the same session seen from the other
    // side of the bridge, and it is the only block with a summary written in Italian.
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
    // Field cleared = back to the initial state, not an empty search
    // that the API would accept, returning whatever comes first.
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
      // The chip takes the result back to the project it came from: the response gives
      // only `sessionId`, and without this resolution a «Bash · score
      // 0,016» row doesn't say where it comes from.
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
/* The observation type arrives from the API as an identifier: it is interface
 * vocabulary and gets translated, on a derived key and with fallback to the raw
 * value, so a new server-side type appears instead of vanishing.
 *
 * The key is DOTTED (`type.other`) and not with an underscore (`type_other`): the
 * `_other` suffix is a CLDR plural category, and i18n-lint would read the
 * `type` family as a plural missing `one` and `many`. These are twelve
 * types seen in the real responses: conversation, command_run, subagent,
 * file_read/write/edit, search, web_fetch, notification, decision, error, other. */

/** Class modifier for the observation type. The two that deserve a
 *  color are the decision (`--amber`, as in the spec) and the error, which
 *  used to get lost among three hundred identical `command_run`s. */
function obsMod(type) {
  if (type === 'decision') return ' am-obs--decision';
  if (type === 'error') return ' am-obs--error';
  return '';
}

/**
 * Human-readable text of an observation.
 *
 * For `command_run` — which make up 85% of the store — `narrative` is not prose but
 * two JSON objects glued with " | ": the tool invocation and its
 * full result, stdout included. Dumped on screen as it was before, an
 * observation panel is a wall of escaped quotes.
 *
 * We try to read the first of the two and keep its `description` and `command`,
 * which are the only two things a human wants to see. Everything is inside a
 * try: a different format, or a day when agentmemory stops gluing
 * JSON, falls back to the raw text instead of emptying the row.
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
 * Uptime seconds → «3 gg 4 h».
 * The units come from Intl and not from translation keys: «gg»/«h»/«min» and
 * their position relative to the number are CLDR data, already correct in every language,
 * and writing them by hand means getting them wrong by the third (same choice as agoText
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

// ── event delegation ──────────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('[data-action="am-refresh"]')) { loadAgentMem(); return; }
  if (e.target.closest('[data-action="am-search"]')) { doSearch(); return; }

  const proj = e.target.closest('[data-action="am-project"]');
  if (proj) {
    // Second click on the same project = filter removed. A button that turns
    // on and doesn't turn off forces reloading the tab to see everything.
    projectFilter = projectFilter === proj.dataset.project ? null : proj.dataset.project;
    renderProjects();
    renderSessions();
    return;
  }

  const sess = e.target.closest('[data-action="am-session"]');
  if (sess) selectSession(sess.dataset.id);
}
