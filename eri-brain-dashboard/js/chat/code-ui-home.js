// SPDX-License-Identifier: MPL-2.0
/**
 * Code page: session list (home), status chips and the maintenance panel.
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import * as CLI from './code-cli.js';
import { queriSvg } from './queri.js';
import * as C from './code.js';
import { M, alive, cfg, codeErr, escHtml, host, inWork, lang, t } from './code-ui-state.js';
import { render } from './code-ui.js';

const STATUS_KEYS = {
  running: 'tab.chat.code.status.running', starting: 'tab.chat.code.status.running',
  queued: 'tab.chat.code.status.queued',
  waiting_approval: 'tab.chat.code.status.waiting', pending_approval: 'tab.chat.code.status.waiting',
  idle: 'tab.chat.code.status.idle', finished: 'tab.chat.code.status.done',
  discarded: 'tab.chat.code.status.discarded', denied: 'tab.chat.code.status.denied',
  error: 'tab.chat.code.status.error',
};
const STATUS_TONE = {
  running: 'run', starting: 'run', queued: 'run', waiting_approval: 'wait', pending_approval: 'wait',
  idle: 'idle', finished: 'done', discarded: 'done', denied: 'bad', error: 'bad',
};

export function statusChip(st) {
  const key = STATUS_KEYS[st] || 'tab.chat.code.status.idle';
  return `<span class="code-chip code-chip--${escHtml(STATUS_TONE[st] || 'idle')}">${escHtml(t(key))}</span>`;
}

function agoText(sec) {
  if (sec < 60) return t('tab.chat.code.ago.now');
  if (sec < 3600) return t('tab.chat.code.ago.min', { n: Math.floor(sec / 60) });
  if (sec < 86400) return t('tab.chat.code.ago.h', { n: Math.floor(sec / 3600) });
  return t('tab.chat.code.ago.d', { n: Math.floor(sec / 86400) });
}

export function renderHome() {
  const now = Date.now();
  const head = cfg.pageHead(t('tab.chat.nav.code'),
    `<button type="button" class="btn chat-page-btn" data-code-act="refresh">${escHtml(t('tab.chat.code.refresh'))}</button>`
    // maintenance is the personal Code's (SPEC §55.1: code.personal_only)
    + (inWork() ? '' : `<button type="button" class="btn chat-page-btn" data-code-act="maint" aria-expanded="${M.maint ? 'true' : 'false'}">${escHtml(t('tab.chat.code.maint.button'))}</button>`)
    // «Nuovo progetto» (SPEC §112) is the owner's, from the personal context
    + (inWork() ? '' : `<button type="button" class="btn chat-page-btn" data-code-act="new-project">` + cfg.icons.plus
    + `<span>${escHtml(t('tab.chat.code.newproj.title'))}</span></button>`)
    + `<button type="button" class="btn btn--primary chat-page-btn" data-code-act="new">` + cfg.icons.plus
    + `<span>${escHtml(t('tab.chat.code.new'))}</span></button>`);
  let body;
  if (!M.sessions.length && M.loading) body = `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  else if (!M.sessions.length && M.error) body = `<p class="code-err">${escHtml(M.error)}</p>`;
  else if (!M.sessions.length) body = `<div class="chat-soon"><div class="chat-soon-ico" aria-hidden="true">` + cfg.icons.code
    + `</div><p>${escHtml(t('tab.chat.code.empty'))}</p></div>`;
  else {
    body = '<div class="code-list">' + M.sessions.map(s => {
      if (CLI.isCli(s)) {
        // SPEC §253: a terminal session, mirrored read-only: its own card, never a Code session's actions
        return `<button type="button" class="chat-card code-card" data-code-cli-open="${escHtml(s.id)}">
        <span class="chat-card-top">` + CLI.cliBadge(s, t, escHtml, queriSvg())
          + `<strong>${escHtml(s.title || s.path || s.id.slice(0, 8))}</strong>`
          + `<span class="code-chip">${escHtml(t('tab.chat.code.cli.terminal'))}</span></span>
        <span class="chat-card-meta code-mono">${escHtml(CLI.cliMeta(s, t, agoText(C.ago(s.updated, now))))}</span></button>`;
      }
      const q = C.queueView(s, null);
      const meta = [s.path, s.branch, agoText(C.ago(s.updated, now)), C.costText(s, lang()),
        q ? queueText(q) : '', s.parked ? t('tab.chat.code.parked_short') : ''].filter(Boolean).join(' · ');
      return `<button type="button" class="chat-card code-card" data-code-open="${escHtml(s.id)}">
        <span class="chat-card-top"><strong>${escHtml(s.title || s.path || s.id.slice(0, 8))}</strong>`
        + (s.paid ? paidChip() : '') + modeChip(s.session_mode, true)
        + (s.plan_state ? planChip(s.plan_state) : '') + workChips(s) + statusChip(s.status) + `</span>
        <span class="chat-card-meta code-mono">${escHtml(meta)}</span>`
        + (s.error && s.error.code ? `<span class="code-err code-card-err">${escHtml(errorText(s.error))}</span>` : '')
        + '</button>';
    }).join('') + '</div>';
  }
  host.innerHTML = head + maintHtml() + stripHtml(now) + body;
}

/** «Agents at work»: who runs, queues or waits for you, one tile each (hidden when nothing is active). */
function stripHtml(now) {
  const v = C.stripView(M.sessions, now);
  if (!v) return '';
  const counts = [v.running && t('tab.chat.code.strip.running', { n: v.running }), v.waiting && t('tab.chat.code.strip.waiting', { n: v.waiting }),
    v.queued && t('tab.chat.code.strip.queued', { n: v.queued })].filter(Boolean).join(' · ');
  const title = escHtml(t('tab.chat.code.strip.title'));
  const tile = x => `<button type="button" class="chat-card code-strip-tile" data-code-open="${escHtml(x.id)}">
      <span class="chat-card-top"><strong>${escHtml(x.title)}</strong>` + statusChip(x.status) + `</span>
      <span class="chat-card-meta code-mono">${escHtml([x.branch, agoText(x.ago)].filter(Boolean).join(' · '))}</span></button>`;
  const more = v.more ? '<div class="code-muted">' + escHtml(t('tab.chat.code.strip.more', { n: v.more })) + '</div>' : '';
  return '<div class="code-strip" role="region" aria-label="' + title + '"><div class="code-strip-head"><strong>' + title
    + '</strong><span class="code-muted">' + escHtml(counts) + '</span></div><div class="code-strip-tiles">'
    + v.tiles.map(tile).join('') + '</div>' + more + '</div>';
}

/** A work session's project and «private» (SPEC §55.3); nothing on a personal one. */
export function workChips(s) {
  if (!s || !s.space_id) return '';
  const p = projectName(s);
  return (s.space && s.space.name ? `<span class="space-tag space-tag--work">${escHtml(s.space.name)}</span>` : '')
    + (p ? `<span class="space-tag">${escHtml(p)}</span>` : '')
    + (s.visibility === 'private' ? `<span class="space-tag">${escHtml(t('tab.chat.space.private'))}</span>` : '');
}

/** The project's name: a work session carries only `project_id`. */
function projectName(s) {
  if (s.project && s.project.name) return s.project.name;
  return (M.workNames && M.workNames[s.project_id]) || '';
}

/** project_id → name, from the work catalog's folders (SPEC §55.2). */
export async function loadWorkNames() {
  M.workNames = {};
  try {
    const d = await cfg.assist('/v1/code/projects?details=true');
    for (const r of d.results || []) if (r.project_id && r.project) M.workNames[r.project_id] = r.project.name || '';
  } catch { /* names are a nicety */ }
  if (alive() && M.page === 'home') render();
}

/** The session-mode badge (§25.16); `quiet`: nothing for classic (the list). */
export function modeChip(mode, quiet) {
  if (quiet && mode === 'classic') return '';
  return `<span class="code-chip code-chip--mode code-chip--mode-${escHtml(mode)}" title="${escHtml(t('tab.chat.code.modechip.label'))}">${escHtml(
    t(CODE_MODE_TITLE[mode]))}</span>`;
}

export function planChip(state) {
  return `<span class="code-chip code-chip--${escHtml(C.planStateTone(state))}">${escHtml(t(C.planStateKey(state)))}</span>`;
}

export function prChipHtml(chip) {
  if (!chip) return '';
  const labels = Array.isArray(chip.label) ? chip.label.map(k => t(k)) : [chip.label];
  const url = /^https:\/\//.test(chip.url || '') ? chip.url : '#';
  return `<a href="${escHtml(url)}" target="_blank" rel="noopener noreferrer" class="code-chip code-chip--${escHtml(chip.tone)}" title="PR #${escHtml(String(chip.number))}">${escHtml(
    labels.join(' · '))}</a>`;
}

export const CODE_MODE_TITLE = { classic: 'tab.chat.code.mode.classic', plan: 'tab.chat.code.mode.plan',
  semi_auto: 'tab.chat.code.mode.semi_auto', full_auto: 'tab.chat.code.mode.full_auto' };
export const CODE_MODE_HELP = { classic: 'tab.chat.code.mode.classic_help', plan: 'tab.chat.code.mode.plan_help',
  semi_auto: 'tab.chat.code.mode.semi_auto_help', full_auto: 'tab.chat.code.mode.full_auto_help' };

export const paidChip = () => `<span class="code-chip code-chip--paid">${escHtml(t('tab.chat.code.paid'))}</span>`;

export function queueText(q) {
  return q.length ? t('tab.chat.code.queued_of', { n: q.position, total: q.length }) : t('tab.chat.code.queued_at', { n: q.position });
}

/** `{code, message}` (session.error / done.error_code) → text. */
export function errorText(err) {
  const k = C.errorKey(err && err.code);
  return k ? t(k) : (err && (err.message || err.code)) || '';
}

// ── maintenance (owner only, P3 §3) ─────────────────────────────────────────
export async function loadMaint() {
  M.maint = { loading: true, data: null, view: null, error: '', selected: new Set(), running: false, result: null };
  render();
  try {
    const d = await cfg.assist('/v1/code/maintenance');
    if (!M.maint) return;
    M.maint.data = d; M.maint.view = C.maintenanceView(d);
  } catch (e) {
    if (!M.maint) return;
    M.maint.error = e && e.status === 403 ? t('tab.chat.code.maint.forbidden') : codeErr(e);
  }
  M.maint.loading = false;
  if (alive() && M.page === 'home') render();
}

export async function runGc() {
  const m = M.maint;
  if (!m || !m.view || m.running) return;
  const body = C.gcBody(m.view, [...m.selected]);
  if (body.delete_branches && !window.confirm(t('tab.chat.code.maint.delete_confirm', { n: body.delete_branches.length }))) return;
  m.running = true; m.result = null; render();
  try {
    const r = C.gcResult(await cfg.assist('/v1/code/maintenance/gc', { body }));
    if (M.maint !== m) return;
    m.result = r.pending ? t('tab.chat.code.maint.approval_pending')
      : t('tab.chat.code.maint.done', { parked: r.parked, deleted: r.deleted, skipped: r.skipped });
    m.selected = new Set();
    const d = await cfg.assist('/v1/code/maintenance').catch(() => null);
    if (d && M.maint === m) { m.data = d; m.view = C.maintenanceView(d); }
  } catch (e) {
    if (M.maint === m) m.result = codeErr(e);
  }
  if (M.maint === m) m.running = false;
  if (alive() && M.page === 'home') render();
}

function maintHtml() {
  const m = M.maint;
  if (!m) return '';
  let html = `<section class="code-maint" aria-label="${escHtml(t('tab.chat.code.maint.title'))}"><h3>${escHtml(t('tab.chat.code.maint.title'))}</h3>`;
  if (m.loading) return html + `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p></section>`;
  if (m.error) return html + `<p class="code-err">${escHtml(m.error)}</p></section>`;
  const v = m.view;
  if (v.disk) {
    html += `<p class="${v.disk.ok ? 'code-muted' : 'code-err'}">${escHtml(t(v.disk.ok ? 'tab.chat.code.maint.disk' : 'tab.chat.code.maint.disk_low',
      { free: v.disk.free, total: v.disk.total, min: v.disk.min }))}</p>`;
    if (v.disk.pct !== null) {
      html += `<div class="code-bar${v.disk.ok ? '' : ' code-bar--over'}" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${escHtml(String(v.disk.pct))}"
        aria-label="${escHtml(t('tab.chat.code.maint.disk_used'))}"><span style="width:${escHtml(String(v.disk.pct))}%"></span></div>`;
    }
  }
  html += `<p class="code-muted">${escHtml(v.gc.enabled ? t('tab.chat.code.maint.gc_auto', { days: v.gc.days }) : t('tab.chat.code.maint.gc_off'))}`
    + (v.gc.lastRun ? ` · ${escHtml(t('tab.chat.code.maint.last_run', { when: agoText(C.ago(v.gc.lastRun, Date.now())) }))}` : '') + '</p>';
  if (!v.stale.length) html += `<p class="code-muted">${escHtml(t('tab.chat.code.maint.none'))}</p>`;
  else {
    html += '<ul class="code-maint-list">' + v.stale.map(x => {
      const detail = [x.branch, t('tab.chat.code.maint.age', { n: x.age }), x.unpushed ? t('tab.chat.code.maint.unpushed', { n: x.unpushed }) : '',
        x.dirty ? t('tab.chat.code.maint.dirty') : ''].filter(Boolean).join(' · ');
      const box = x.selectable ? `<label class="code-maint-del"><input type="checkbox" data-maint-del="${escHtml(x.id)}"${escHtml(m.selected.has(x.id) ? ' checked' : '')}>
        ${escHtml(t('tab.chat.code.maint.also_delete'))}</label>` : '';
      return `<li><strong>${escHtml(x.title)}</strong> <span class="code-chip code-chip--${escHtml(x.action === 'skip_dirty' || x.action === 'needs_approval' ? 'wait' : 'idle')}">${escHtml(t(x.key))}</span>
        <small class="code-mono code-muted">${escHtml(detail)}</small>` + box + '</li>';
    }).join('') + '</ul>';
  }
  html += `<div class="code-actions"><button type="button" class="btn btn--primary" data-code-act="gc"${m.running ? ' disabled' : ''}>${escHtml(
    t(m.running ? 'tab.chat.loading' : 'tab.chat.code.maint.run'))}</button></div>`;
  if (m.selected.size) html += `<p class="code-warn">${escHtml(t('tab.chat.code.maint.needs_phone'))}</p>`;
  if (m.result) html += `<p class="code-muted" role="status">${escHtml(m.result)}</p>`;
  return html + '</section>';
}
