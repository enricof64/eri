// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Altro — Lavoro's administration and settings (approved Lavoro shell):
 *
 *   members      members and invitations, projects (Sistema → Spazi's rules)
 *   forges       GitHub e Forgejo: the space's connections, each project's
 *                tracker with its sync state and webhook (SPEC §68–§70)
 *   accounts     «Account collegati»: forge login → member (SPEC §68.3)
 *   folders      the projects' ERI Note and Nextcloud folders (SPEC §62)
 *   agents       the agents' policy and approvals (SPEC §66.3)
 *   settings     the person's work preferences
 *
 * The space is chosen HERE (SPEC §131: there is no active space): the one a
 * link names (a project page's «Gestisci»), else the one shown last, else the
 * first; with two or more work spaces a picker in the header.
 *
 * Owners and admins change things; members read. The server decides in any
 * case: a refused write shows its error.
 */
import { escHtml, icon, toast } from '../ui.js';
import { t } from '../i18n.js';
import { workSpaces, spaceById, setPageSpace } from '../space-state.js';
import { spaceName } from '../spaces.js';
import { state } from '../app.js';
import * as M from '../work/model.js';
import * as W from '../work/api.js';
import * as SM from '../shell-model.js';
import { card, empty, note, loading, failed, badge, dot, ago, errText } from '../work/ui.js';
import { renderSpaceAdmin } from './spazi.js';

let root = null;
let S = { sid: '', section: 'members', projects: [], members: [] };

const manager = () => { const ws = spaceById(S.sid); return !!ws && (ws.role === 'owner' || ws.role === 'admin'); };

export async function init(el) {
  root = el;
  const want = state.section;
  state.section = '';
  if (SM.WORK_MORE.some(x => x.section === want)) S.section = want;
  const asked = state.sectionSpace;
  state.sectionSpace = '';
  S.sid = spaceById(asked) ? asked : spaceById(S.sid) ? S.sid : ((workSpaces()[0] || {}).id || '');
  root.onclick = onClick;
  root.onchange = onChange;
  root.onsubmit = onSubmit;
  await refresh();
}

export async function refresh() {
  const ws = spaceById(S.sid);
  if (!root) return;
  if (!ws) { root.innerHTML = `<div class="wk-page">${empty(t('tab.altro.no_space'))}</div>`; return; }
  setPageSpace(S.sid);
  import('../dock.js').then(m => m.followSpace()).catch(() => {});
  const all = workSpaces();
  // §95.10: the space's name, and a picker, only with two or more work spaces
  const pickerHtml = all.length > 1 ? `<label class="wk-select"><span class="visually-hidden">${escHtml(t('app.space.label'))}</span>
      <select name="altro-space">${all.map(s => `<option value="${escHtml(s.id)}"${s.id === S.sid ? ' selected' : ''}>${escHtml(spaceName(s))}</option>`).join('')}</select></label>` : '';
  const kickerHtml = all.length > 1 ? '' : `<div class="wk-kicker">${escHtml(t('app.space.work'))}</div>`;
  root.innerHTML = `<div class="wk-page wk-altro">
    <header class="wk-hero wk-hero--row"><div>${kickerHtml}
      <h1 class="wk-hero-title">${escHtml(t('tab.altro.title'))}</h1></div>${pickerHtml}</header>
    <div class="wk-altro-grid">
      <nav class="wk-subnav" aria-label="${escHtml(t('tab.altro.title'))}">
        ${SM.WORK_MORE.map(x => `<button type="button" class="wk-subnav-item${x.section === S.section ? ' active' : ''}" data-section-go="${escHtml(x.section)}"
          ${x.section === S.section ? 'aria-current="page"' : ''}>${icon(x.icon, { size: 18 })}<span>${escHtml(t(`tab.altro.section.${x.section}`))}</span></button>`).join('')}
      </nav>
      <div class="wk-altro-body" data-body>${loading()}</div>
    </div></div>`;
  root.querySelector('.wk-subnav-item.active')?.scrollIntoView({ block: 'nearest', inline: 'center' });
  const [projects, members] = await Promise.all([W.projects(S.sid).catch(() => []), W.members(S.sid).catch(() => [])]);
  S.projects = projects; S.members = members;
  await section();
}

function body(html) {
  const el = root && root.querySelector('[data-body]');
  if (el) el.innerHTML = html;
  return el;
}

async function section() {
  const s = S.section;
  try {
    if (s === 'members') {
      const el = body('');
      await renderSpaceAdmin(el, S.sid, null);
      return;
    }
    const html = await ({ forges: forgesHtml, accounts: accountsHtml, folders: foldersHtml, agents: agentsHtml, settings: settingsHtml }[s])();
    if (S.section === s) body(html);
  } catch (e) { body(failed(e, t(`tab.altro.section.${s}`))); }
}

// ── GitHub e Forgejo ────────────────────────────────────────────────────────
async function forgesHtml() {
  let conns = null;
  try { conns = await W.spaceConnections(S.sid); } catch { /* not an ERI Code user here */ }
  const connRowsHtml = conns ? (conns.connections || []).map(c => `<div class="wk-row wk-row--static">${icon('code', { size: 18, cls: 'wk-row-icon' })}
      <span class="wk-row-main"><span class="wk-row-title">${escHtml(c.label || c.login || c.provider)}</span>
      <span class="wk-row-meta">${escHtml([t(`work.provider.${c.provider}`, null, c.provider), c.linked_from ? t('tab.altro.linked_from', { who: c.linked_from }) : ''].filter(Boolean).join(' · '))}</span></span></div>`).join('') : '';
  const connCard = card('link', t('tab.altro.connections'), conns ? String((conns.connections || []).length) : '',
    (conns ? (connRowsHtml ? `<div class="wk-list">${connRowsHtml}</div>` : empty(t('tab.altro.connections_none'))) : note(t('tab.altro.connections_unknown')))
    + note(t('tab.altro.connections_hint')));
  const withTracker = S.projects.filter(p => M.trackers(p).length);
  const trackers = await Promise.all(withTracker.map(async p => {
    let d = null, err = null;
    try { d = await W.tracker(S.sid, p.id); } catch (e) { err = e; }
    let hooks = [];
    if (d && d.can_manage) hooks = await Promise.all((d.trackers || []).map(tr => W.webhook(S.sid, p.id, tr.ref).catch(() => null)));
    return { p, d, err, hooks };
  }));
  const rowsHtml = trackers.map(({ p, d, err, hooks }) => {
    if (err) return `<div class="wk-tracker"><b>${escHtml(p.name)}</b>${failed(err, p.name)}</div>`;
    return (d.trackers || []).map((tr, i) => {
      const st = M.trackerState(tr, d.sync_enabled);
      const h = hooks[i];
      const hs = h ? M.webhookState(h) : null;
      const can = d.can_manage;
      const actionsHtml = can ? `<div class="wk-actions">
          ${!tr.imported && d.sync_enabled ? `<button type="button" class="wk-btn" data-act="import" data-p="${escHtml(p.id)}" data-ref="${escHtml(tr.ref)}">${escHtml(t('tab.altro.import'))}</button>` : ''}
          ${h && h.enabled !== false ? `<button type="button" class="wk-btn wk-btn--ghost" data-act="hook-create" data-p="${escHtml(p.id)}" data-ref="${escHtml(tr.ref)}">${escHtml(t(h.configured ? 'tab.altro.hook_recreate' : 'tab.altro.hook_create'))}</button>` : ''}
          ${h && h.configured ? `<button type="button" class="wk-btn wk-btn--ghost" data-act="hook-test" data-p="${escHtml(p.id)}" data-ref="${escHtml(tr.ref)}">${escHtml(t('tab.altro.hook_test'))}</button>
            <button type="button" class="wk-btn wk-btn--ghost" data-act="hook-delete" data-p="${escHtml(p.id)}" data-ref="${escHtml(tr.ref)}">${escHtml(t('tab.altro.hook_delete'))}</button>` : ''}
        </div>` : '';
      return `<div class="wk-tracker">
        <div class="wk-row wk-row--static">${dot(st.tone)}<span class="wk-row-main">
          <span class="wk-row-title">${escHtml(p.name)} · <span class="wk-mono">${escHtml(M.repoLabel(tr.ref))}</span></span>
          <span class="wk-row-meta">${escHtml([t(`work.tracker.${st.state}`), st.reason ? t(`work.tracker.reason.${st.reason}`, null, st.reason) : '',
            tr.last_run_at ? t('tab.altro.last_run', { ago: ago(tr.last_run_at) }) : '', t(`tab.altro.export.${tr.export}`, null, tr.export)].filter(Boolean).join(' · '))}</span></span>
          ${hs ? badge(t(`work.webhook.${hs.state}`), hs.tone) : ''}</div>
        ${h && h.configured ? `<div class="wk-row-meta wk-indent">${escHtml(t('tab.altro.hook_stats', { count: h.deliveries || 0, last: h.last_delivery ? ago(h.last_delivery) : '—' }))}</div>` : ''}
        ${actionsHtml}<div data-out="${escHtml(p.id)}"></div></div>`;
    }).join('');
  }).join('');
  const trackCard = card('sync', t('tab.altro.trackers'), String(withTracker.length),
    (rowsHtml || empty(t('tab.altro.trackers_none'))) + note(t('tab.altro.trackers_hint')));
  return connCard + trackCard;
}

// ── Account collegati ───────────────────────────────────────────────────────
async function accountsHtml() {
  let ids;
  try { ids = await W.identities(S.sid); } catch (e) {
    return card('link', t('tab.altro.section.accounts'), '', e.status === 404 ? note(t('tab.altro.sync_off')) : failed(e, t('tab.altro.section.accounts')));
  }
  const name = id => (S.members.find(m => m.user_id === id) || {}).display_name || id;
  const listHtml = ids.map(r => `<div class="wk-row wk-row--static">${icon('person', { size: 18, cls: 'wk-row-icon' })}
      <span class="wk-row-main"><span class="wk-row-title"><span class="wk-mono">${escHtml(r.login)}</span> → ${escHtml(name(r.user_id))}</span>
      <span class="wk-row-meta">${escHtml(t(`work.provider.${r.provider}`, null, r.provider))}</span></span>
      ${manager() ? `<button type="button" class="wk-btn wk-btn--ghost" data-act="id-delete" data-provider="${escHtml(r.provider)}" data-login="${escHtml(r.login)}"
        aria-label="${escHtml(t('tab.altro.id_delete', { login: r.login }))}">${icon('delete', { size: 16 })}</button>` : ''}</div>`).join('');
  const form = manager() ? `<form class="wk-inline-form" data-form="identity">
      <label class="wk-field"><span class="wk-field-label">${escHtml(t('tab.altro.id_provider'))}</span>
        <select name="provider"><option value="github">GitHub</option><option value="forgejo">Forgejo</option></select></label>
      <label class="wk-field"><span class="wk-field-label">${escHtml(t('tab.altro.id_login'))}</span><input name="login" required maxlength="80" autocomplete="off"></label>
      <label class="wk-field"><span class="wk-field-label">${escHtml(t('tab.altro.id_member'))}</span><select name="user">${S.members.map(m =>
        `<option value="${escHtml(m.user_id)}">${escHtml(m.display_name || m.user_id)}</option>`).join('')}</select></label>
      <button type="submit" class="wk-btn wk-btn--primary">${escHtml(t('tab.altro.id_add'))}</button></form>` : '';
  return card('link', t('tab.altro.section.accounts'), String(ids.length),
    (listHtml ? `<div class="wk-list">${listHtml}</div>` : empty(t('tab.altro.ids_none'))) + form + note(t('tab.altro.ids_hint')));
}

// ── linked folders ──────────────────────────────────────────────────────────
async function foldersHtml() {
  const items = [];
  for (const p of S.projects) {
    for (const kind of ['note_folder', 'nextcloud_folder']) {
      const l = M.linkOf(p, kind);
      if (l) items.push({ p, kind, l });
    }
  }
  const checks = await Promise.all(items.slice(0, 30).map(x => W.linkCheck(S.sid, x.p.id, x.kind, x.l.ref).catch(e => ({ error: e }))));
  const notConfigured = checks.some(c => c && c.reason === 'not_configured');
  const rowsHtml = items.slice(0, 30).map((x, i) => {
    const c = checks[i] || {};
    const tone = c.error ? 'rose' : c.reason === 'not_configured' ? 'amber' : c.ok ? 'aqua' : 'rose';
    const state = c.error ? errText(c.error) : c.reason ? t(`tab.progetti.folder.reason.${c.reason}`, null, c.reason)
      : x.kind === 'note_folder' ? (c.exists ? t('tab.progetti.folder.notes', { count: c.notes || 0 }) : t('tab.progetti.folder.notes_new')) : t('tab.altro.folder_ok');
    return `<div class="wk-row wk-row--static">${dot(tone)}<span class="wk-row-main">
      <span class="wk-row-title">${escHtml(x.p.name)} · <span class="wk-mono">${escHtml(x.l.ref)}</span></span>
      <span class="wk-row-meta">${escHtml([t(`tab.progetti.folder.${x.kind}.title`), state].join(' · '))}</span></span></div>`;
  }).join('');
  const nc = notConfigured ? `<div class="wk-callout"><b>${escHtml(t('tab.progetti.folder.connect'))}</b><br>${escHtml(t('tab.altro.nc_how'))}</div>` : '';
  return card('folder_shared', t('tab.altro.section.folders'), String(items.length),
    nc + (rowsHtml ? `<div class="wk-list">${rowsHtml}</div>` : empty(t('tab.altro.folders_none'))) + note(t('tab.altro.folders_hint')));
}

// ── agents and approvals ────────────────────────────────────────────────────
async function agentsHtml() {
  const d = await W.policy(S.sid);
  const pol = d.policy || {};
  const ro = !d.can_edit;
  const rowsHtml = M.POLICY_OPS.map(op => `<label class="wk-policy-row"><span class="wk-policy-op">${escHtml(t(`tab.altro.op.${op}`))}</span>
      <select name="${escHtml(op)}" ${ro ? 'disabled' : ''}>${M.policyChoices(op).map(v =>
        `<option value="${escHtml(v)}"${pol[op] === v ? ' selected' : ''}>${escHtml(t(`tab.altro.pol.${v}`))}</option>`).join('')}</select></label>`).join('');
  return card('smart_toy', t('tab.altro.section.agents'), '', `<form data-form="policy" class="wk-policy">
      ${note(t('tab.altro.policy_intro'))}${rowsHtml}
      <label class="wk-policy-row"><span class="wk-policy-op">${escHtml(t('tab.altro.max_writes'))}</span>
        <input type="number" name="max_writes_10m" min="0" max="1000" value="${escHtml(String(pol.max_writes_10m ?? 20))}" ${ro ? 'disabled' : ''}></label>
      ${ro ? note(t('tab.altro.policy_ro')) : `<div class="wk-actions"><button type="submit" class="wk-btn wk-btn--primary">${escHtml(t('work.save'))}</button></div>`}
    </form>` + note(t('tab.altro.policy_hint')));
}

// ── Lavoro settings ─────────────────────────────────────────────────────────
async function settingsHtml() {
  let prefs = null;
  try { prefs = await W.agendaPrefs(); } catch { /* no agenda */ }
  const ws = spaceById(S.sid);
  const brief = prefs ? `<label class="wk-switch"><input type="checkbox" data-pref="brief"${prefs.work_in_brief ? ' checked' : ''}>
      <span>${escHtml(t('tab.lavoro.in_morning_brief'))}</span></label>` + note(t('tab.altro.brief_hint')) : note(t('tab.altro.brief_unavailable'));
  return card('settings', t('tab.altro.section.settings'), workSpaces().length > 1 ? spaceName(ws) : '', brief
    + note(t('tab.altro.settings_where')));
}

// ── actionsHtml ─────────────────────────────────────────────────────────────────
async function onClick(e) {
  const go = e.target.closest('[data-section-go]');
  if (go) {
    S.section = go.dataset.sectionGo;
    root.querySelectorAll('[data-section-go]').forEach(b => {
      const on = b.dataset.sectionGo === S.section;
      b.classList.toggle('active', on);
      if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    });
    body(loading());
    return section();
  }
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const act = b.dataset.act;
  const pid = b.dataset.p, ref = b.dataset.ref;
  const out = pid && root.querySelector(`[data-out="${CSS.escape(pid)}"]`);
  b.disabled = true;
  try {
    if (act === 'import') {
      const pv = await W.trackerPreview(S.sid, pid, ref);
      const msg = t('tab.altro.import_confirm', { open: pv.open || 0, closed: pv.closed_recent || 0 });
      if (!confirm(msg)) return;
      await W.trackerImport(S.sid, pid, ref);
      toast(t('tab.altro.import_queued'));
    } else if (act === 'hook-create') {
      const r = await W.webhookCreate(S.sid, pid, ref);
      // A hook the token could not install: URL and secret, shown ONCE.
      if (r && r.manual && out) {
        out.innerHTML = `<div class="wk-callout">${escHtml(t('tab.altro.hook_manual'))}
          <div class="wk-mono wk-secret">${escHtml(r.url || '')}</div><div class="wk-mono wk-secret">${escHtml(r.secret || '')}</div></div>`;
        return;
      }
      toast(t('tab.altro.hook_created'));
    } else if (act === 'hook-test') {
      const r = await W.webhookTest(S.sid, pid, ref);
      if (out) out.innerHTML = `<div class="wk-callout">${escHtml(r.reachable ? t('tab.altro.hook_ok', { status: r.status || '' })
        : t('tab.altro.hook_ko', { status: r.status || '' }))}${r.hint ? `<br>${escHtml(t(`tab.altro.hook_hint.s${Number(r.status) || 0}`, null, r.hint))}` : ''}</div>`;
      return;
    } else if (act === 'hook-delete') {
      if (!confirm(t('tab.altro.hook_delete_confirm'))) return;
      await W.webhookDelete(S.sid, pid, ref);
      toast(t('tab.altro.hook_deleted'));
    } else if (act === 'id-delete') {
      await W.deleteIdentity(S.sid, b.dataset.provider, b.dataset.login);
      toast(t('work.saved'));
    } else return;
    await section();
  } catch (err) { toast(errText(err)); }
  finally { if (b.isConnected) b.disabled = false; }
}

async function onChange(e) {
  if (e.target.name === 'altro-space') {
    if (spaceById(e.target.value)) { S.sid = e.target.value; await refresh(); }
    return;
  }
  if (e.target.dataset.pref !== 'brief') return;
  try {
    await W.putAgendaPrefs({ work_in_brief: e.target.checked });
    toast(t('work.saved'));
  } catch (err) { e.target.checked = !e.target.checked; toast(errText(err)); }
}

async function onSubmit(e) {
  const f = e.target;
  if (f.dataset.form === 'policy') {
    e.preventDefault();
    const form = {};
    for (const op of M.POLICY_OPS) form[op] = f.elements[op] && f.elements[op].value;
    form.max_writes_10m = f.elements.max_writes_10m.value;
    try { await W.putPolicy(S.sid, M.policyBody(form)); toast(t('work.saved')); } catch (err) { toast(errText(err)); }
  } else if (f.dataset.form === 'identity') {
    e.preventDefault();
    const login = f.elements.login.value.trim();
    if (!login) return;
    try {
      await W.setIdentity(S.sid, f.elements.provider.value, login, f.elements.user.value);
      toast(t('work.saved'));
      await section();
    } catch (err) { toast(errText(err)); }
  }
}
