/**
 * Tab Sessioni — il diario di bordo degli agenti di codice: una card per
 * sessione, con sommario, decisioni prese, file toccati e prossimi passi.
 * Endpoint: GET /v1/projects/, GET /v1/sessions/?user_id=&project=&limit=,
 *           PATCH /v1/sessions/{id} (retag).
 *
 * Restyling + i18n nello stesso passaggio (UI refactor plan §3.3).
 */
import { api } from '../api.js';
import { escHtml, toast, spinner, empty, modal, icon } from '../ui.js';
import { state } from '../app.js';
import { t, d, n } from '../i18n.js';

let root;
let projects = [];
let currentProject = null;   // slug, oppure null = tutti i progetti
let sessions = [];

// ── Module entry points ───────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  // Nessun titolo di sezione qui: «CODING SESSIONS» duplicava quello che la
  // topbar dello shell già scrive (topbar.sessioni.*).
  el.innerHTML = `
    <section class="ss-col" aria-label="${escHtml(t('tab.sessioni.region'))}">
      <div class="ss-bar">
        <div id="sess-projects" class="ss-projects" role="group"
             aria-label="${escHtml(t('tab.sessioni.projects_label'))}">${spinner()}</div>
        <button type="button" class="icon-btn ss-refresh" id="sess-refresh"
          title="${escHtml(t('tab.sessioni.refresh'))}"
          aria-label="${escHtml(t('tab.sessioni.refresh'))}">${icon('refresh', { size: 18 })}</button>
      </div>
      <div id="sess-list">${spinner()}</div>
    </section>`;

  root.addEventListener('click', handleClick);
  // I due carichi in parallelo e non in sequenza: la lista non dipende
  // dall'elenco dei progetti, che serve solo a risolvere lo slug in un nome.
  await Promise.all([loadProjects(), loadSessions(null)]);
}

export async function refresh() { if (root) await loadSessions(currentProject); }

// ── Projects ──────────────────────────────────────────────────────────────────
/* La specifica non prevede il selettore di progetto: mostra una colonna di card,
 * e basta. Resta perché l'API accetta `project=` e con 75 sessioni su una decina
 * di repo il filtro è l'unico modo di rileggere quello che si è fatto su uno solo
 * di essi. La differenza rispetto a prima è che ora esiste un "tutti" ed è il
 * default: la sezione si apriva su «Seleziona un progetto», cioè su niente. */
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

/** Slug → nome leggibile. Ripiego sullo slug: una sessione può citare un progetto
 *  che non è (più) nell'elenco, e in quel caso lo slug è comunque l'informazione. */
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

/* Il testo della sessione è un documento a sezioni, scritto dall'hook SessionEnd
 * di Claude Code: sommario libero, poi `Decisions:`, `Files:`, `Next steps:`.
 * Non è JSON e non lo sarà: è la stessa stringa che finisce nell'embedding, e
 * darle una struttura significherebbe indicizzare le etichette insieme al
 * contenuto. Da cui questo parser di righe.
 *
 * Le etichette sono in inglese perché le scrive l'hook, non l'interfaccia:
 * tradurle qui vorrebbe dire non riconoscere più i testi già salvati. */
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

/** Righe di un blocco: il produttore separa con `;` le decisioni e i passi, con
 *  `,` i percorsi. Una lista di una riga sola non è una lista. */
const splitOn = (lines, sep) =>
  lines.flatMap(l => l.split(sep)).map(x => x.trim()).filter(Boolean);

function renderSession(s) {
  const meta = s.metadata || {};
  const p = parseSession(s.memory);
  // Il prefisso «[Coding session — slug]» è il progetto, che sta già nella
  // testata: ripeterlo come prima riga del sommario è rumore.
  const summary = p.summary.join(' ').replace(/^\[[^\]]*\]\s*/, '');
  const decisions = splitOn(p.decisions, ';');
  const files = splitOn(p.files, ',');
  const next = splitOn(p.next, ';');
  const tags = meta.tags || [];

  /* La testata della specifica è «chip agente · progetto · data+durata». La
   * durata NON c'è: la risposta porta solo `created_at`, e nessun campo dice
   * quanto è durata la sessione (l'hook SessionEnd non lo registra). Mostrare un
   * numero calcolato dal nulla sarebbe peggio che non mostrarlo, quindi la
   * testata si ferma alla data. */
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
        // Solo il nome del file: il percorso intero è largo quanto la colonna e
        // il pezzo che identifica il file è l'ultimo. Il percorso completo resta
        // nel title, per chi deve andarci.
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

/* Un blocco vuoto non si disegna: la griglia è `auto-fit`, quindi due blocchi su
 * tre riempiono la riga da soli invece di lasciare un buco etichettato. */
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
        // Cache locale aggiornata invece di un ricarico: la PATCH ha già
        // confermato, e ricaricare 50 sessioni per un tag è sproporzionato.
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

  const proj = e.target.closest('[data-action="sel-project"]');
  if (proj) { loadSessions(proj.dataset.slug || null); return; }

  const retag = e.target.closest('[data-action="retag-session"]');
  if (retag) { openRetagModal(retag.dataset.id); return; }
}
