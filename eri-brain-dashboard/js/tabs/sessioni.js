// SPDX-License-Identifier: MPL-2.0
/**
 * Sessions tab — the logbook of the coding agents: one card per
 * session, with summary, decisions made, files touched and next steps.
 * Endpoints: GET /v1/projects/, GET /v1/sessions/?user_id=&project=&limit=,
 *           PATCH /v1/sessions/{id} (retag).
 *
 * Restyling + i18n in the same pass (UI refactor plan §3.3).
 */
import { api } from '../api.js';
import { escHtml, toast, spinner, empty, modal, icon } from '../ui.js';
import { state } from '../app.js';
import { t, d, n } from '../i18n.js';

let root;
let projects = [];
let currentProject = null;   // slug, or null = all projects
let sessions = [];

// ── Module entry points ───────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  // No section title here: «CODING SESSIONS» duplicated what the shell's
  // topbar already writes (topbar.sessioni.*).
  el.innerHTML = `
    <section class="ss-col" aria-label="${escHtml(t('tab.sessioni.region'))}">
      <div class="ss-bar">
        <div id="sess-projects" class="ss-projects" role="group"
             aria-label="${escHtml(t('tab.sessioni.projects_label'))}">${spinner()}</div>
        <button type="button" class="icon-btn ss-refresh" id="sess-refresh"
          title="${escHtml(t('tab.sessioni.refresh'))}"
          aria-label="${escHtml(t('tab.sessioni.refresh'))}">${icon('refresh', { size: 18 })}</button>
      </div>
      <div id="sess-views" class="ss-projects" role="group" hidden></div>
      <div id="sess-list">${spinner()}</div>
      <div id="sess-ledger" hidden></div>
    </section>`;

  root.addEventListener('click', handleClick);
  // The two loads in parallel and not in sequence: the list doesn't depend
  // on the project list, which is only needed to resolve the slug into a name.
  await Promise.all([loadProjects(), loadSessions(null)]);
  probeLedger();
}

// ── Agent ledger: what agents tried (a second view of the same project filter) ─────────────────────
let view = 'sessions';
let ledgerOn = false;

async function probeLedger() {
  try {
    ledgerOn = await (await import('./ledger-view.js')).available();
  } catch { ledgerOn = false; }
  const bar = root && root.querySelector('#sess-views');
  if (!bar || !ledgerOn) return;
  bar.hidden = false;
  bar.innerHTML = ['sessions', 'ledger'].map(v => `<button type="button" class="ss-project-pill${v === view ? ' active' : ''}"
    data-action="sel-view" data-view="${escHtml(v)}" aria-pressed="${v === view}">${escHtml(t(`tab.sessioni.ledger.toggle_${v}`))}</button>`).join('');
}

async function showView(v) {
  view = v;
  const list = root.querySelector('#sess-list');
  const led = root.querySelector('#sess-ledger');
  list.hidden = v !== 'sessions';
  led.hidden = v !== 'ledger';
  for (const b of root.querySelectorAll('[data-action="sel-view"]')) {
    b.classList.toggle('active', b.dataset.view === v);
    b.setAttribute('aria-pressed', String(b.dataset.view === v));
  }
  if (v === 'ledger') await (await import('./ledger-view.js')).show(led, currentProject);
}

export async function refresh() {
  if (!root) return;
  await loadSessions(currentProject);
  if (view === 'ledger') await showView('ledger');
}

// ── Projects ──────────────────────────────────────────────────────────────────
/* The spec doesn't provide a project selector: it shows a column of cards,
 * and that's it. It stays because the API accepts `project=` and with 75 sessions across about ten
 * repos the filter is the only way to reread what was done on just one
 * of them. The difference from before is that there is now an "all" and it is the
 * default: the section used to open on «Seleziona un progetto», i.e. on nothing. */
async function loadProjects() {
  const projEl = root.querySelector('#sess-projects');
  if (!projEl) return;
  try {
    const data = await api('/v1/projects/', { archive: state.user });
    projects = data.results || [];
    projEl.innerHTML = [
      `<button type="button" class="ss-project-pill" data-action="sel-project" data-slug="">${
        escHtml(t('tab.sessioni.all_projects'))}</button>`,
      ...projects.map(p => `<button type="button" class="ss-project-pill" data-action="sel-project"
        data-slug="${escHtml(p.slug)}">${escHtml(p.name || p.slug)}</button>`),
    ].join('');
    syncProjectPills();
  } catch (e) {
    projEl.innerHTML = empty(t('tab.sessioni.error', { message: e.message }));
  }
}

function syncProjectPills() {
  for (const b of root.querySelectorAll('.ss-project-pill')) {
    const active = (b.dataset.slug || null) === currentProject;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', String(active));
  }
}

/** Slug → readable name. Fall back to the slug: a session may cite a project
 *  that is not (or no longer) in the list, and in that case the slug is the information anyway. */
const projectName = slug => projects.find(p => p.slug === slug)?.name || slug || '';

// ── Sessions ──────────────────────────────────────────────────────────────────
async function loadSessions(slug) {
  currentProject = slug || null;
  syncProjectPills();
  const list = root.querySelector('#sess-list');
  list.innerHTML = spinner();
  let path = `/v1/sessions/?user_id=${encodeURIComponent(state.user)}&limit=50`;
  if (currentProject) path += `&project=${encodeURIComponent(currentProject)}`;
  try {
    const data = await api(path);
    sessions = data.results || [];
    renderSessions();
  } catch (e) {
    list.innerHTML = empty(t('tab.sessioni.error', { message: e.message }));
  }
}

function renderSessions() {
  const list = root.querySelector('#sess-list');
  if (!list) return;
  if (!sessions.length) {
    list.innerHTML = empty(t(currentProject ? 'tab.sessioni.empty_project' : 'tab.sessioni.empty'));
    return;
  }
  list.innerHTML = sessions.map(renderSession).join('');
}

/* The session text is a document with sections, written by Claude Code's SessionEnd
 * hook: free-form summary, then `Decisions:`, `Files:`, `Next steps:`.
 * It is not JSON and never will be: it is the same string that ends up in the embedding, and
 * giving it a structure would mean indexing the labels together with the
 * content. Hence this line parser.
 *
 * The labels are in English because the hook writes them, not the interface:
 * translating them here would mean no longer recognizing the already-saved texts. */
function parseSession(memory) {
  const out = { summary: [], decisions: [], files: [], next: [] };
  let section = 'summary';
  const MARKS = [
    ['Decisions:', 'decisions'],
    ['Files:', 'files'],
    ['Next steps:', 'next'],
  ];
  for (const raw of String(memory || '').split('\n')) {
    const line = raw.trim();
    if (!line) continue;
    const mark = MARKS.find(([prefix]) => line.startsWith(prefix));
    if (mark) {
      section = mark[1];
      const rest = line.slice(mark[0].length).trim();
      if (rest) out[section].push(rest);
      continue;
    }
    out[section].push(line);
  }
  return out;
}

/** Lines of a block: the producer separates decisions and steps with `;`, and
 *  paths with `,`. A list of a single row is not a list. */
const splitOn = (lines, sep) =>
  lines.flatMap(l => l.split(sep)).map(x => x.trim()).filter(Boolean);

function renderSession(s) {
  const meta = s.metadata || {};
  const p = parseSession(s.memory);
  // The «[Coding session — slug]» prefix is the project, which is already in the
  // header: repeating it as the first line of the summary is noise.
  const summary = p.summary.join(' ').replace(/^\[[^\]]*\]\s*/, '');
  const decisions = splitOn(p.decisions, ';');
  const files = splitOn(p.files, ',');
  const next = splitOn(p.next, ';');
  const tags = meta.tags || [];

  /* The spec's header is «agent chip · project · date+duration». The
   * duration is NOT there: the response carries only `created_at`, and no field says
   * how long the session lasted (the SessionEnd hook doesn't record it). Showing a
   * number computed out of nothing would be worse than not showing it, so the
   * header stops at the date. */
  const agent = meta.source_ui || '';
  // The three blocks fold under one disclosure (DESIGN.md §4: «an expandable
  // 3-column section»); its summary line says what is inside.
  const detailsSum = t('tab.sessioni.details_sum', { d: n(decisions.length), f: n(files.length), n: n(next.length) });
  return `<article class="ss-card">
    <header class="ss-head">
      ${agent ? `<span class="sbadge" data-tone="lilac">${escHtml(agent)}</span>` : ''}
      <span class="ss-project">${icon('folder', { size: 16 })}${escHtml(projectName(meta.project))}</span>
      <span class="ss-when">${escHtml(d(s.created_at, { dateStyle: 'medium', timeStyle: 'short' }))}</span>
    </header>
    ${summary ? `<p class="ss-summary">${escHtml(summary)}</p>` : ''}
    ${decisions.length || files.length || next.length ? `<details class="ss-more"><summary>${icon('expand_more', { size: 18 })}${escHtml(detailsSum)}</summary><div class="ss-blocks">
      ${block('decisions', t('tab.sessioni.decisions'), decisions.map(x =>
        `<li class="ss-line">${escHtml(x)}</li>`).join(''))}
      ${block('files', t('tab.sessioni.files_count', { count: files.length }), files.slice(0, 20).map(f =>
        // Only the file name: the full path is as wide as the column and
        // the part that identifies the file is the last one. The full path stays
        // in the title, for whoever needs to go there.
        `<li class="ss-file" title="${escHtml(f)}">${escHtml(f.split('/').pop() || f)}</li>`).join('')
        + (files.length > 20
          ? `<li class="ss-file ss-file--more">${escHtml(t('tab.sessioni.more_files', { count: files.length - 20 }))}</li>`
          : ''))}
      ${block('next', t('tab.sessioni.next_steps'), next.map(x =>
        `<li class="ss-line">${escHtml(x)}</li>`).join(''))}
    </div></details>` : ''}
    <footer class="ss-foot">
      ${tags.map(x => `<span class="ss-tag">#${escHtml(x)}</span>`).join('')}
      <button type="button" class="ss-retag" data-action="retag-session" data-id="${escHtml(s.id)}"
        >${icon('label', { size: 16 })}${escHtml(t('tab.sessioni.retag'))}</button>
    </footer>
  </article>`;
}

/* An empty block is not drawn: the grid is `auto-fit`, so two blocks out of
 * three fill the row by themselves instead of leaving a labeled hole. */
function block(kind, label, inner) {
  if (!inner) return '';
  return `<div class="ss-block ss-block--${escHtml(kind)}">
    <div class="ss-label">${escHtml(label)}</div>
    <ul class="ss-list">${inner}</ul>
  </div>`;
}

// ── Actions ───────────────────────────────────────────────────────────────────
function openRetagModal(id) {
  const s = sessions.find(x => x.id === id);
  if (!s) return;
  const currentTags = (s.metadata?.tags || []).join(', ');
  const bk = modal(`
    <h2 id="retag-title" class="ss-modal-title">${escHtml(t('tab.sessioni.retag_title'))}</h2>
    <p class="ss-modal-hint">${escHtml((s.memory || '').replace(/^\[[^\]]*\]\s*/, '').slice(0, 120))}</p>
    <input id="retag-input" type="text" class="ss-modal-input" value="${escHtml(currentTags)}"
           placeholder="${escHtml(t('tab.sessioni.retag_placeholder'))}"
           aria-label="${escHtml(t('tab.sessioni.retag_label'))}">
    <div class="ss-modal-actions">
      <button type="button" class="btn" data-action="retag-cancel">${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-action="retag-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'retag-title');
  setTimeout(() => bk.querySelector('#retag-input').focus(), 50);
  bk.addEventListener('click', async e2 => {
    if (e2.target.dataset.action === 'retag-cancel') { bk.remove(); return; }
    if (e2.target.dataset.action === 'retag-save') {
      const tags = bk.querySelector('#retag-input').value
        .split(',').map(x => x.trim()).filter(Boolean);
      try {
        await api(`/v1/sessions/${id}`, { method: 'PATCH', body: { tags }, archive: state.user });
        bk.remove();
        toast(t('tab.sessioni.retag_saved'));
        // Local cache updated instead of a reload: the PATCH has already
        // confirmed, and reloading 50 sessions for a tag is disproportionate.
        const idx = sessions.findIndex(x => x.id === id);
        if (idx >= 0) sessions[idx] = { ...sessions[idx], metadata: { ...sessions[idx].metadata, tags } };
        renderSessions();
      } catch (err) { toast(t('tab.sessioni.error', { message: err.message })); }
    }
  });
}

// ── Event delegation ──────────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('#sess-refresh')) { loadSessions(currentProject); return; }

  const sv = e.target.closest('[data-action="sel-view"]');
  if (sv) { showView(sv.dataset.view); return; }

  if (view === 'ledger' && ledgerOn && e.target.closest('[data-ledger]')) {
    import('./ledger-view.js').then(m => m.onClick(e));
    return;
  }

  const proj = e.target.closest('[data-action="sel-project"]');
  if (proj) {
    loadSessions(proj.dataset.slug || null);
    if (view === 'ledger') showView('ledger');
    return;
  }

  const retag = e.target.closest('[data-action="retag-session"]');
  if (retag) { openRetagModal(retag.dataset.id); return; }
}
