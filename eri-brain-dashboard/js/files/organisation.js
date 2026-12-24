// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Organisation" section (SPEC §999.2): how ERI keeps a space tidy. The rules live in the space itself
 * (`.eri-filing.json`), so everybody who uses the space follows the same ones; only the space's owner changes them. This page
 * shows the folders with a line about what goes there, the rules in plain words and how ERI files here (ask, or by itself once
 * the evaluation gate opens). The server decides everything and validates again; this file asks and says why it failed.
 * Every interpolation goes through escHtml; labels through t(). Folder names are content: never t(), always escHtml.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as O from './organisation-model.js';

async function api(url, opts = {}) {
  try {
    const r = await fetch(url, { ...opts, headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}) } });
    const body = await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, body, code: body?.error?.code || '' };
  } catch { return { ok: false, status: 0, body: null, code: '' }; }
}

/** Whether the filing assistant is on here (its settings route answers 409 `filing.off` otherwise): the section is then not offered. */
export async function probe() { const r = await api(O.SETTINGS_URL); return r.ok; }

export function mountOrganisation(host, space) {
  const S = { dead: false, view: null, settings: null, gate: false };

  const fail = r => toast(t(O.errorKey(r.status, r.code)));

  async function load() {
    host.innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.loading'))}</div>`;
    const [p, s] = await Promise.all([api(O.policyUrl(space)), api(O.SETTINGS_URL)]);
    if (S.dead) return;
    if (!p.ok || !s.ok) { host.innerHTML = `<div class="ef-empty">${escHtml(t(O.errorKey(p.ok ? s.status : p.status, p.ok ? s.code : p.code)))}</div>`; return; }
    S.view = p.body; S.settings = s.body.settings; S.gate = !!s.body.gate?.passed;
    render();
  }

  async function savePolicy(next) {
    const r = await api(O.policyUrl(space), { method: 'PUT', body: JSON.stringify({ policy: next, etag: S.view.etag }) });
    if (S.dead) return;
    if (r.ok) { S.view = r.body; toast(t('tab.files.org_saved')); render(); return; }
    fail(r);
    if (r.code === 'filing.policy_conflict') load();
  }

  async function saveSettings(change) {
    const r = await api(O.SETTINGS_URL, { method: 'PUT', body: JSON.stringify(change) });
    if (S.dead) return;
    if (r.ok) { S.settings = r.body.settings; S.gate = !!r.body.gate?.passed; toast(t('tab.files.org_saved')); render(); return; }
    fail(r);
    render();
  }

  const btn = (act, label) => `<button type="button" data-act="${escHtml(act)}">${escHtml(t(label))}</button>`;

  function render() {
    const v = S.view, owner = !!v.space?.owner;
    const introHtml = `<p class="ef-note">${escHtml(t('tab.files.org_intro'))}</p>`;
    if (v.state === 'invalid') {
      const resetHtml = btn('reset', 'tab.files.org_reset');
      const actsHtml = owner ? `<div class="ef-acts">${resetHtml}</div>` : '';
      host.innerHTML = `${introHtml}<div class="ef-empty">${escHtml(t('tab.files.org_invalid', { where: v.error?.path || '' }))}</div>${actsHtml}`;
      host.onclick = e => { if (e.target.closest('[data-act="reset"]')) savePolicy(S.defaultPolicy || { schema: 1, roles: { inbox: { name: 'To sort' }, archive: { name: 'Archive' } } }); };
      return;
    }
    if (v.state === 'missing') {
      S.defaultPolicy = v.policy;
      const createHtml = btn('create', 'tab.files.org_create');
      const actsHtml = owner ? `<div class="ef-acts">${createHtml}</div>` : `<p class="ef-note">${escHtml(t('tab.files.org_owner_only'))}</p>`;
      host.innerHTML = `${introHtml}<div class="ef-empty">${escHtml(t('tab.files.org_missing'))}</div>${actsHtml}`;
      host.onclick = e => { if (e.target.closest('[data-act="create"]')) savePolicy(v.policy); };
      return;
    }
    const chip = (text, cls = '') => `<span class="ef-chip ${escHtml(cls)}">${escHtml(text)}</span>`;
    const rowsHtml = O.flatten(v.policy).map(f => {
      const plannedHtml = f.planned ? chip(t('tab.files.org_planned')) : '';
      const sensitiveHtml = f.sensitive ? chip(t('tab.files.org_sensitive', { kind: f.sensitive }), 'ef-warn') : '';
      const indentHtml = escHtml(String((f.depth - 1) * 16));
      return `<li class="ef-row" style="margin-left:${indentHtml}px"><div class="ef-row-main"><span class="ef-name">${escHtml(f.path[f.path.length - 1])}</span> ${plannedHtml} ${sensitiveHtml}</div>
        <input data-about="${escHtml(f.id)}" value="${escHtml(f.about)}" maxlength="${escHtml(String(O.ABOUT_MAX))}" placeholder="${escHtml(t('tab.files.org_about_ph'))}" aria-label="${escHtml(t('tab.files.org_about'))}"${owner ? '' : ' disabled'}></li>`;
    }).join('');
    const rulesHtml = (v.rules || []).map(r => {
      const removeHtml = owner ? `<button type="button" data-rule="${escHtml(r.id)}">${escHtml(t('tab.files.org_remove'))}</button>` : '';
      return `<li class="ef-row"><div class="ef-row-main"><span>${escHtml(r.when)}</span> <span aria-hidden="true">→</span> <span class="ef-name">${escHtml(r.then)}</span> ${removeHtml}</div></li>`;
    }).join('');
    const modesHtml = O.SOURCES.map(src => {
      const cur = O.modeOf(S.settings, space, src);
      const optsHtml = O.MODES.map(m => { const lockedHtml = O.modeLocked(m, S.gate) ? ' disabled' : ''; return `<option value="${escHtml(m)}"${m === cur ? ' selected' : ''}${lockedHtml}>${escHtml(t(`tab.files.org_mode_${m}`))}</option>`; }).join('');
      const label = t(`tab.files.org_source_${src}`);
      return `<li class="ef-row"><div class="ef-row-main"><span>${escHtml(label)}</span><select data-mode="${escHtml(src)}" aria-label="${escHtml(label)}">${optsHtml}</select></div></li>`;
    }).join('');
    const ownerNoteHtml = owner ? '' : `<p class="ef-note">${escHtml(t('tab.files.org_owner_only'))}</p>`;
    const driftHtml = v.drift?.length ? `<p class="ef-note ef-warn">${escHtml(t('tab.files.org_drift', { n: v.drift.length }))}</p>` : '';
    const emptyFoldersHtml = `<li class="ef-empty">${escHtml(t('tab.files.org_no_folders'))}</li>`;
    const emptyRulesHtml = `<li class="ef-empty">${escHtml(t('tab.files.org_no_rules'))}</li>`;
    host.innerHTML = `${introHtml}${ownerNoteHtml}${driftHtml}
      <h2>${escHtml(t('tab.files.org_folders'))}</h2>
      <p class="ef-note">${escHtml(t('tab.files.org_roles', { inbox: v.policy.roles.inbox.name, archive: v.policy.roles.archive.name }))}</p>
      <ul class="ef-list">${rowsHtml || emptyFoldersHtml}</ul>
      <h2>${escHtml(t('tab.files.org_rules'))}</h2>
      <ul class="ef-list">${rulesHtml || emptyRulesHtml}</ul>
      <h2>${escHtml(t('tab.files.org_modes'))}</h2>
      <label class="ef-acts"><input type="checkbox" data-allow${S.settings?.spaces?.[space]?.allow ? ' checked' : ''}> ${escHtml(t('tab.files.org_allow'))}</label>
      <ul class="ef-list">${modesHtml}</ul>
      <p class="ef-note">${escHtml(t(S.gate ? 'tab.files.org_gate_open' : 'tab.files.org_gate_closed'))}</p>
      <p class="ef-note">${escHtml(t('tab.files.org_legal_note'))}</p>`;
    host.onchange = e => {
      const a = e.target.closest('input[data-about]');
      if (a) { const next = O.setAbout(S.view.policy, a.dataset.about, a.value); if (next) savePolicy(next); else toast(t('tab.files.org_about_long')); return; }
      const m = e.target.closest('select[data-mode]');
      if (m) { saveSettings({ modes: O.withMode(S.settings, space, m.dataset.mode, m.value) }); return; }
      if (e.target.closest('input[data-allow]')) saveSettings({ spaces: O.withAllow(S.settings, space, e.target.checked) });
    };
    host.onclick = e => {
      const b = e.target.closest('button[data-rule]');
      if (!b) return;
      const next = O.removeRule(S.view.policy, b.dataset.rule);
      if (next) savePolicy(next);
    };
  }

  load();
  return { destroy() { S.dead = true; host.onclick = null; host.onchange = null; } };
}
