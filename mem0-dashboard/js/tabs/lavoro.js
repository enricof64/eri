// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Oggi Lavoro — the first page of a work space (approved Lavoro shell).
 *
 * - The work brief: what GET /v1/me/work counts for this space (SPEC §59.2),
 *   written as one sentence, with «Chiedi a ERI» and the person's switch for
 *   the morning brief (`work_in_brief`, SPEC §56.6/§71, off by default).
 * - «Assegnati a me» with due dates.
 * - Code: pull requests waiting for review and CI, from each project's
 *   «Codice» section (SPEC §63, the space's forge connection, cached and
 *   rate-limit safe server side).
 * - Agent comments held before they go to the tracker (SPEC §69.1), to
 *   publish.
 *
 * Every number comes from those answers; a part that fails says so alone.
 *
 * Across every work space of the person (SPEC §131: no active space): each
 * part reads each space and merges; with one work space it is just that one.
 * Every row keeps its space, and acting on it names that space.
 */
import { escHtml, icon, orb, toast } from '../ui.js';
import { t, d as fmtDate } from '../i18n.js';
import { workSpaces, setPageSpace } from '../space-state.js';
import { state, showTab } from '../app.js';
import * as M from '../work/model.js';
import * as W from '../work/api.js';
import { card, empty, note, loading, failed, ticketRow, badge, dot, ago, errText } from '../work/ui.js';
import { openTicket } from '../work/ticket-ui.js';
import { loadChips, chipHtml, chipTarget, openBoard } from '../work/handoff-chip.js';

let root = null;
// Per space: its projects and members (`bySid`), for the rows that open a ticket.
let ctx = { bySid: {}, chips: {} };
const of = sid => ctx.bySid[sid] || { projects: [], members: [] };

export async function init(el) {
  root = el;
  await refresh();
}

export async function refresh() {
  const all = workSpaces();
  if (!root || !all.length) return;
  // Oggi Lavoro is a work page: «Chiedi a ERI» asks in the first (or only)
  // work space, lens or not (SPEC §131).
  setPageSpace(all[0].id);
  ctx = { bySid: {}, chips: {} };
  const dateLine = fmtDate(new Date(), { weekday: 'long', day: 'numeric', month: 'long' });
  root.innerHTML = `<div class="wk-page">
    <header class="wk-hero">
      <div class="wk-kicker">${escHtml(dateLine)}</div>
      <h1 class="wk-hero-title">${escHtml(t('tab.lavoro.title'))}</h1>
    </header>
    <div class="wk-grid">
      <div class="wk-col">
        <div data-part="brief">${loading()}</div>
        <div data-part="mine"></div>
      </div>
      <div class="wk-col">
        <div data-part="code"></div>
        <div data-part="held"></div>
      </div>
    </div></div>`;
  root.onclick = onClick;
  root.onkeydown = e => { const k = chipTarget(e); if (k) { e.preventDefault(); openBoard(k); } };
  root.onchange = onChange;

  const [work, per, prefs, chips] = await Promise.all([
    W.meWork().catch(e => ({ error: e })),
    Promise.all(all.map(s => Promise.all([W.projects(s.id).catch(() => []), W.members(s.id).catch(() => [])])
      .then(([projects, members]) => ({ sid: s.id, projects, members })))),
    W.agendaPrefs().catch(() => null),
    loadChips(all.map(s => s.id)).catch(() => ({})),      // SPEC §434: {} unless the hand-off record is on
  ]);
  if (!root.isConnected) return;
  ctx.chips = chips;
  for (const x of per) ctx.bySid[x.sid] = { projects: x.projects, members: x.members };
  const mine = work.error ? null : mergeWork(all.map(s => [s.id, M.workOf(work, s.id)]));
  part('brief', briefHtml(work.error, mine, prefs));
  part('mine', mineHtml(work.error, mine));
  renderHeld(all.map(s => s.id));
  const projects = per.flatMap(x => x.projects.map(p => ({ ...p, _sid: x.sid })));
  renderCode(projects, work.error ? state.primary : (work.user_id || state.primary));
}

/**
 * «My work» of several spaces as one: the counts added up, the rows of each
 * space tagged with it (`_sid`). null when no space has anything to say.
 */
function mergeWork(pairs) {
  const got = pairs.filter(([, w]) => w);
  if (!got.length) return null;
  const counts = {};
  const tag = (sid, list) => (list || []).map(tk => ({ ...tk, _sid: sid }));
  const out = { counts, assigned: [], due_soon: [] };
  for (const [sid, w] of got) {
    for (const [k, v] of Object.entries(w.counts || {})) counts[k] = (counts[k] || 0) + (Number(v) || 0);
    out.assigned.push(...tag(sid, w.assigned));
    out.due_soon.push(...tag(sid, w.due_soon));
  }
  return out;
}

function part(name, html) {
  const el = root && root.querySelector(`[data-part="${name}"]`);
  if (el) el.innerHTML = html;
}

// ── the brief ───────────────────────────────────────────────────────────────
function briefHtml(err, mine, prefs) {
  let text;
  if (err) text = t('tab.lavoro.brief_error', { message: errText(err) });
  else if (!mine) text = t('tab.lavoro.brief_none');
  else {
    const c = mine.counts || {};
    const parts = [t('tab.lavoro.brief_assigned', { count: c.assigned || 0 })];
    if (c.urgent) parts.push(t('tab.lavoro.brief_urgent', { count: c.urgent }));
    if (c.due_soon) parts.push(t('tab.lavoro.brief_due', { count: c.due_soon }));
    if (c.in_review) parts.push(t('tab.lavoro.brief_review', { count: c.in_review }));
    text = parts.join(' · ');
  }
  const prompts = ['decided_week', 'coding_sessions', 'next_steps'].map(k => t(`dock.starter.${k}`));
  const sw = prefs ? `<label class="wk-switch"><input type="checkbox" data-pref="brief"${prefs.work_in_brief ? ' checked' : ''}>
      <span>${escHtml(t('tab.lavoro.in_morning_brief'))}</span></label>` : '';
  return `<section class="wk-card wk-brief">
    <span class="wk-brief-orb">${orb(40, { nohalo: true })}</span>
    <div class="wk-brief-main">
      <div class="wk-brief-head"><h2 class="wk-card-title">${escHtml(t('tab.lavoro.brief_title'))}</h2></div>
      <p class="wk-brief-text">${escHtml(text)}</p>
      <div class="wk-chips">${prompts.map(p => `<button type="button" class="wk-chip" data-ask="${escHtml(p)}">${escHtml(p)}</button>`).join('')}</div>
      ${sw}
    </div></section>`;
}

// ── assigned to me ──────────────────────────────────────────────────────────
function mineHtml(err, mine) {
  const action = `<button type="button" class="wk-btn wk-btn--ghost" data-go="ticket">${escHtml(t('tab.lavoro.all_tickets'))}</button>`;
  if (err) return card('task_alt', t('tab.lavoro.assigned'), '', failed(err, t('tab.lavoro.assigned')), { action });
  const rows = M.myRows(mine);
  const pname = (sid, id) => (of(sid).projects.find(p => p.id === id) || {}).name || '';
  const body = rows.length
    ? '<div class="wk-list">' + rows.map(tk => ticketRow(tk, { project: pname(tk._sid, tk.project && tk.project.id), showProject: true, sid: tk._sid, chipHtml: chipHtml(ctx.chips, tk._sid, tk.id) })).join('') + '</div>'
    : empty(t('tab.lavoro.assigned_none'));
  return card('task_alt', t('tab.lavoro.assigned'), rows.length ? String(rows.length) : '', body, { action });
}

// ── code: PRs to review and CI ──────────────────────────────────────────────
async function renderCode(projects, me) {
  const withRepo = projects.filter(p => p.status === 'active' && M.repos(p).primary)
    .sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || ''))).slice(0, 8);
  if (!withRepo.length) {
    part('code', card('code', t('tab.lavoro.code'), '', empty(t('tab.lavoro.code_none'))));
    return;
  }
  part('code', card('code', t('tab.lavoro.code'), '', loading()));
  // «Da rivedere» leaves out the person's own PRs: their forge logins come
  // from «Account collegati» (SPEC §68.3). Without a mapping every PR shows.
  let logins = [];
  for (const sid of [...new Set(withRepo.map(p => p._sid))]) {
    try { logins.push(...M.loginsOf(await W.identities(sid), me)); } catch { /* no mapping */ }
  }
  logins = [...new Set(logins)];
  const results = [];
  // Three at a time: the forge answers are cached server side, but 14
  // projects at once would still be 14 parallel requests.
  for (let i = 0; i < withRepo.length; i += 3) {
    const chunk = withRepo.slice(i, i + 3);
    results.push(...await Promise.all(chunk.map(p => W.code(p._sid, p.id).then(c => ({ p, c })).catch(e => ({ p, e })))));
  }
  if (!root || !root.isConnected) return;
  const prs = [], ci = [], down = [];
  for (const r of results) {
    if (r.e || !r.c || !r.c.forge || !r.c.forge.available) { down.push(r); continue; }
    for (const pr of M.prsToReview(r.c.forge, logins)) prs.push({ p: r.p, pr });
    const st = M.ciState(r.c.forge);
    if (st) ci.push({ p: r.p, st });
  }
  ci.sort((a, b) => (a.st.state === 'failed' ? -1 : 0) - (b.st.state === 'failed' ? -1 : 0));
  const prRowsHtml = prs.slice(0, 8).map(({ p, pr }) => `<a class="wk-row" href="${escHtml(safeUrl(pr.url))}" target="_blank" rel="noopener noreferrer">
      ${icon('call_split', { size: 18, cls: 'wk-row-icon' })}
      <span class="wk-row-main"><span class="wk-row-title">#${escHtml(String(pr.number))} ${escHtml(pr.title || '')}</span>
      <span class="wk-row-meta">${escHtml([p.name, pr.author].filter(Boolean).join(' · '))}</span></span>
      ${pr.ci && pr.ci.conclusion === 'success' ? `<span class="code-chip code-chip--ok">${escHtml(t('tab.lavoro.pr_ci_green'))}</span>`
        : pr.ci && (pr.ci.conclusion === 'failure' || pr.ci.conclusion === 'cancelled') ? `<span class="code-chip code-chip--err">${escHtml(t('tab.lavoro.pr_ci_red'))}</span>`
        : pr.ci && pr.ci.status !== 'completed' ? `<span class="code-chip code-chip--warn">${escHtml(t('tab.lavoro.pr_ci_running'))}</span>`
        : ''}
      <span class="wk-meta">${escHtml(ago(pr.updated_at))}</span></a>`).join('');
  const ciRowsHtml = ci.slice(0, 8).map(({ p, st }) => `<a class="wk-row" href="${escHtml(safeUrl(st.run.url))}" target="_blank" rel="noopener noreferrer">
      ${dot(st.tone)}
      <span class="wk-row-main"><span class="wk-row-title">${escHtml(p.name)}</span>
      <span class="wk-row-meta">${escHtml([st.run.branch, st.run.name].filter(Boolean).join(' · '))}</span></span>
      ${badge(t(`work.ci.${st.state}`), st.tone)}</a>`).join('');
  const body = `<h3 class="wk-sub-title">${escHtml(t('tab.lavoro.prs'))}</h3>`
    + (prRowsHtml ? `<div class="wk-list">${prRowsHtml}</div>` : empty(t('tab.lavoro.prs_none')))
    + `<h3 class="wk-sub-title">${escHtml(t('tab.lavoro.ci'))}</h3>`
    + (ciRowsHtml ? `<div class="wk-list">${ciRowsHtml}</div>` : empty(t('tab.lavoro.ci_none')))
    + (down.length ? note(t('tab.lavoro.code_partial', { count: down.length })) : '');
  part('code', card('code', t('tab.lavoro.code'), t('tab.lavoro.code_meta', { count: withRepo.length }), body));
}

/** Only https links from the forge are rendered as links. */
const safeUrl = u => (/^https:\/\//.test(String(u || '')) ? String(u) : '#');

// ── held agent comments ─────────────────────────────────────────────────────
async function renderHeld(sids) {
  const got = await Promise.all(sids.map(sid => W.held(sid)
    .then(list => ({ rows: (list || []).map(h => ({ ...h, _sid: sid })) })).catch(e => ({ e }))));
  // Tracker sync off on this server: nothing is ever held, say nothing.
  const err = got.find(g => g.e && g.e.status !== 404);
  if (got.every(g => g.e)) {
    part('held', err ? card('smart_toy', t('tab.lavoro.held'), '', failed(err.e, t('tab.lavoro.held'))) : '');
    return;
  }
  const rows = got.flatMap(g => g.rows || []);
  if (!root || !root.isConnected) return;
  const body = rows.length ? '<div class="wk-list">' + rows.map(h => `<div class="wk-row wk-row--static">
      ${icon('smart_toy', { size: 18, cls: 'wk-row-icon' })}
      <span class="wk-row-main"><button type="button" class="wk-linkbtn" data-ticket="${escHtml(h.ticket_id)}" data-sid="${escHtml(h._sid)}">${escHtml(h.key)}</button>
        <span class="wk-row-meta">${escHtml([h.author, ago(h.created_at)].filter(Boolean).join(' · '))}</span></span>
      <button type="button" class="wk-btn wk-btn--ghost" data-publish="${escHtml(h.comment_id)}" data-sid="${escHtml(h._sid)}">${escHtml(t('tab.lavoro.publish'))}</button>
    </div>`).join('') + '</div>' + note(t('tab.lavoro.held_hint'))
    : empty(t('tab.lavoro.held_none'));
  part('held', card('smart_toy', t('tab.lavoro.held'), rows.length ? String(rows.length) : '', body));
}

// ── actions ─────────────────────────────────────────────────────────────────
async function onClick(e) {
  const bk = chipTarget(e);
  if (bk) return openBoard(bk);
  const ask = e.target.closest('[data-ask]');
  if (ask) return import('../dock.js').then(m => m.askDock(ask.dataset.ask));
  const go = e.target.closest('[data-go]');
  if (go) return showTab(go.dataset.go);
  const tk = e.target.closest('[data-ticket]');
  if (tk) {
    const sid = tk.dataset.sid || '';
    if (!sid) return;
    return openTicket({ sid, ref: tk.dataset.ticket, members: of(sid).members, projects: of(sid).projects, onChange: refresh });
  }
  const pub = e.target.closest('[data-publish]');
  if (pub) {
    pub.disabled = true;
    try {
      await W.publish(pub.dataset.sid, pub.dataset.publish);
      toast(t('tab.lavoro.published'));
      renderHeld(workSpaces().map(s => s.id));
    } catch (err) { toast(errText(err)); pub.disabled = false; }
  }
}

async function onChange(e) {
  if (e.target.dataset.pref !== 'brief') return;
  try {
    await W.putAgendaPrefs({ work_in_brief: e.target.checked });
    toast(t('work.saved'));
  } catch (err) { e.target.checked = !e.target.checked; toast(errText(err)); }
}
