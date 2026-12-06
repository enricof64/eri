// SPDX-License-Identifier: AGPL-3.0-only
/** Settings → Mail profiles (SPEC §845): one card per assistant address, the lists, the spam thresholds, drafts waiting and the audit log.
 *  Everything is validated and decided on the server (brain-assist `/v1/mail/profiles`); this page only edits.
 *  `renderMailProfiles(host, { projectId })` can also be mounted on a project page: it then shows (and creates) only that project's addresses. */
import { errMessage } from '../api.js';
import { assist } from '../chat/client.js';
import { escHtml, spinner, toast } from '../ui.js';
import { t } from '../i18n.js';
import * as MP from './mail-profiles-model.js';

const tt = (k, p) => t(`tab.sistema.mailprof.${k}`, p);
const label = (cat, kind, id) => (cat[kind] && cat[kind][id]) || id;
const checks = (name, ids, on, text, disabled = false) => ids.map(id => {
  const isOn = on.has(id);
  return `<label class="set-check">
  <input type="checkbox" data-${escHtml(name)}="${escHtml(id)}"${isOn ? ' checked' : ''}${disabled ? ' disabled' : ''}> ${escHtml(text(id))}</label>`;
}).join('');

function cardHtml(p, doc) {
  const cat = doc.catalog, o = MP.offered(cat, p.preset);
  const presetOptsHtml = Object.keys(cat.presets).map(k => `<option value="${escHtml(k)}"${k === p.preset ? ' selected' : ''}>${escHtml(tt('preset.' + k))}</option>`).join('');
  const accOptsHtml = [''].concat(cat.accounts).map(a => `<option value="${escHtml(a)}"${a === p.account ? ' selected' : ''}>${escHtml(a || tt('account_none'))}</option>`).join('');
  const modeOptsHtml = MP.MODES.map(m => `<option value="${escHtml(m)}"${m === p.reply_mode ? ' selected' : ''}>${escHtml(tt('mode.' + m))}</option>`).join('');
  const limitsHtml = Object.keys(p.limits).map(k => `<label class="set-field">${escHtml(tt('limit.' + k))}
    <input type="number" min="0" max="${Number(cat.limitMax[k] || 0)}" data-limit="${escHtml(k)}" value="${Number(p.limits[k])}"></label>`).join('');
  const actionsHtml = checks('action', o.actions, new Set(Object.keys(p.triage).filter(k => p.triage[k])), id => label(cat, 'actions', id));
  return `<section class="pp-card set-card" data-profile="${escHtml(p.id)}">
    <h3>${escHtml(p.label || p.id)} <span class="set-chip ${p.enabled ? 'set-chip--ok' : 'set-chip--beta'}">${escHtml(tt(p.enabled ? 'on' : 'off'))}</span>
      ${p.project_id ? `<span class="set-chip">${escHtml(tt('project_chip', { id: p.project_id }))}</span>` : ''}</h3>
    <label class="set-check"><input type="checkbox" data-f="enabled"${p.enabled ? ' checked' : ''}> ${escHtml(tt('enabled'))}</label>
    <label class="set-field">${escHtml(tt('name'))} <input type="text" maxlength="60" data-f="label" value="${escHtml(p.label)}"></label>
    <label class="set-field">${escHtml(tt('preset'))} <select data-f="preset">${presetOptsHtml}</select></label>
    <label class="set-field">${escHtml(tt('address'))} <input type="email" data-f="address" placeholder="support@example.org" value="${escHtml(p.address)}"></label>
    <label class="set-field">${escHtml(tt('account'))} <select data-f="account">${accOptsHtml}</select></label>
    <div class="settings-note">${escHtml(tt('account_note'))}</div>
    <label class="set-field">${escHtml(tt('mode'))} <select data-f="reply_mode">${modeOptsHtml}</select></label>
    <label class="set-check"><input type="checkbox" checked disabled> ${escHtml(tt('signature_always'))}</label>
    <label class="set-field">${escHtml(tt('prompt'))}
      <textarea rows="5" maxlength="${Number(cat.maxPrompt)}" data-f="prompt">${escHtml(p.prompt)}</textarea></label>
    <div class="settings-note">${escHtml(tt('prompt_note'))}</div>
    <fieldset><legend>${escHtml(tt('tools'))}</legend>
      ${o.tools.length ? checks('tool', o.tools, new Set(p.tools), id => id + ' — ' + label(cat, 'tools', id)) : `<span class="settings-dim">${escHtml(tt('tools_none'))}</span>`}
      <div class="settings-note">${escHtml(tt('tools_note'))}</div></fieldset>
    <fieldset><legend>${escHtml(tt('actions'))}</legend>
      ${actionsHtml}
      <div class="settings-note">${escHtml(tt('actions_note'))}</div></fieldset>
    <label class="set-check"><input type="checkbox" data-f="use_allow_list"${p.use_allow_list ? ' checked' : ''}> ${escHtml(tt('use_allow_list'))}</label>
    <fieldset><legend>${escHtml(tt('limits'))}</legend>${limitsHtml}</fieldset>
    <fieldset><legend>${escHtml(tt('ticket'))}</legend>
      <label class="set-field">${escHtml(tt('ticket_space'))} <input type="text" data-ticket="space_id" value="${escHtml((p.ticket || {}).space_id || '')}"></label>
      <label class="set-field">${escHtml(tt('ticket_project'))} <input type="text" data-ticket="project_id" value="${escHtml((p.ticket || {}).project_id || '')}"></label></fieldset>
    <label class="set-field">${escHtml(tt('project'))}
      <input type="text" data-f="project_id" value="${escHtml(p.project_id || '')}" ${doc.projectLocked ? 'readonly' : ''}></label>
    <div class="settings-note">${escHtml(tt('project_note'))}</div>
    <div class="settings-inline"><button class="sb-btn" type="button" data-save>${escHtml(t('common.save'))}</button>
      <button class="sb-btn" type="button" data-delete>${escHtml(tt('delete'))}</button></div></section>`;
}

function read(card, base) {
  const p = JSON.parse(JSON.stringify(base));
  card.querySelectorAll('[data-f]').forEach(el => { p[el.dataset.f] = el.type === 'checkbox' ? el.checked : el.value; });
  p.project_id = p.project_id ? String(p.project_id).trim() : null;
  p.tools = [...card.querySelectorAll('[data-tool]')].filter(e => e.checked).map(e => e.dataset.tool);
  const on = new Set([...card.querySelectorAll('[data-action]')].filter(e => e.checked).map(e => e.dataset.action));
  p.triage = Object.fromEntries([...card.querySelectorAll('[data-action]')].map(e => [e.dataset.action, on.has(e.dataset.action)]));
  card.querySelectorAll('[data-limit]').forEach(e => { p.limits[e.dataset.limit] = Number(e.value); });
  p.ticket = { space_id: card.querySelector('[data-ticket="space_id"]').value.trim(), project_id: card.querySelector('[data-ticket="project_id"]').value.trim() };
  return p;
}

export async function renderMailProfiles(host, { projectId = '' } = {}) {
  if (!host) return;
  host.innerHTML = spinner();
  let doc;
  try {
    doc = MP.normalize(await assist('/v1/mail/profiles'));
  } catch (e) {
    const forbidden = e && e.status === 403;
    host.innerHTML = `<div class="settings-note" role="alert">${escHtml(forbidden ? tt('forbidden') : tt('error', { message: errMessage(e) }))}</div>`;
    return;
  }
  doc.projectLocked = !!projectId;
  const draw = () => {
  const shown = MP.visibleProfiles(doc, projectId);
  const presetOptsHtml = Object.keys(doc.catalog.presets).map(k => `<option value="${escHtml(k)}">${escHtml(tt('preset.' + k))}</option>`).join('');
  const L = doc.lists;
  const cardsHtml = shown.map(p => cardHtml(p, doc)).join('');
  host.innerHTML = `
    <div class="settings-note">${escHtml(tt(doc.live ? 'status_live' : 'status_dry'))} ${doc.legacy ? escHtml(tt('status_legacy')) : ''}</div>
    ${cardsHtml || `<div class="settings-note">${escHtml(tt('none'))}</div>`}
    <div class="settings-inline"><select data-new-preset aria-label="${escHtml(tt('preset'))}">${presetOptsHtml}</select>
      <button class="sb-btn" type="button" data-new>${escHtml(tt('add'))}</button></div>
    ${projectId ? '' : `
    <section class="pp-card set-card"><h3>${escHtml(tt('lists_title'))}</h3>
      <label class="set-field">${escHtml(tt('trusted'))}<textarea rows="3" data-list="trusted">${escHtml(MP.listText(L.trusted))}</textarea></label>
      <div class="settings-note set-note--warn" data-trusted-note>${escHtml(tt('trusted_note'))}</div>
      <label class="set-field">${escHtml(tt('blocked'))}<textarea rows="3" data-list="blocked">${escHtml(MP.listText(L.blocked))}</textarea></label>
      <div class="settings-note">${escHtml(tt('blocked_note'))}</div>
      <label class="set-field">${escHtml(tt('allowed'))}<textarea rows="3" data-list="allowed">${escHtml(MP.listText(L.allowed))}</textarea></label>
      <div class="settings-note">${escHtml(tt('lists_note'))}</div>
      <button class="sb-btn" type="button" data-save-lists>${escHtml(t('common.save'))}</button></section>
    <section class="pp-card set-card"><h3>${escHtml(tt('spam_title'))}</h3>
      <label class="set-field">${escHtml(tt('spam_score'))}<input type="number" step="0.5" min="0" max="50" data-spam="header_score_max" value="${Number(doc.spam.header_score_max)}"></label>
      <label class="set-field">${escHtml(tt('spam_links'))}<input type="number" min="0" max="100" data-spam="max_links" value="${Number(doc.spam.max_links)}"></label>
      <label class="set-check"><input type="checkbox" data-spam="llm_verdict"${doc.spam.llm_verdict ? ' checked' : ''}> ${escHtml(tt('spam_llm'))}</label>
      <div class="settings-note">${escHtml(tt('spam_note'))}</div>
      <button class="sb-btn" type="button" data-save-spam>${escHtml(t('common.save'))}</button></section>`}
    <section class="pp-card set-card"><h3>${escHtml(tt('drafts_title'))}</h3><div data-drafts>${spinner()}</div></section>
    <section class="pp-card set-card"><h3>${escHtml(tt('audit_title'))}</h3><div data-audit>${spinner()}</div></section>`;
  const again = () => renderMailProfiles(host, { projectId });
  const guard = async fn => { try { await fn(); toast(tt('saved')); await again(); } catch (e) { toast(errMessage(e)); } };

  host.querySelectorAll('[data-profile]').forEach(card => {
    const base = doc.profiles.find(p => p.id === card.dataset.profile);
    card.querySelector('[data-f="preset"]').addEventListener('change', ev => {
      const i = doc.profiles.indexOf(base);          // redraw with the new preset's tools and actions (unsaved edits elsewhere are dropped)
      doc.profiles[i] = MP.switchPreset(doc.catalog, read(card, base), ev.target.value);
      draw();
    });
    card.querySelector('[data-save]').addEventListener('click', () => guard(async () => {
      const p = read(card, base);
      if (projectId) p.project_id = projectId;
      const bad = MP.problem(p);
      if (bad) throw new Error(tt(bad));
      await assist(`/v1/mail/profiles/${encodeURIComponent(p.id)}`, { method: 'PUT', body: MP.putBody(p) });
    }));
    card.querySelector('[data-delete]').addEventListener('click', () => {
      if (window.confirm(tt('delete_confirm'))) guard(() => assist(`/v1/mail/profiles/${encodeURIComponent(base.id)}`, { method: 'DELETE' }));
    });
  });
  host.querySelector('[data-new]').addEventListener('click', () => guard(async () => {
    const preset = host.querySelector('[data-new-preset]').value;
    const id = MP.freeId(doc, doc.catalog.presets[preset].label || preset);
    await assist(`/v1/mail/profiles/${encodeURIComponent(id)}`, { method: 'PUT', body: MP.putBody(MP.newProfile(doc.catalog, id, preset, projectId)) });
  }));
  const lists = host.querySelector('[data-save-lists]');
  if (lists) lists.addEventListener('click', () => guard(() => assist('/v1/mail/profiles-lists', { method: 'PUT',
    body: Object.fromEntries(['trusted', 'blocked', 'allowed'].map(k => [k, MP.parseList(host.querySelector(`[data-list="${k}"]`).value)])) })));
  const spam = host.querySelector('[data-save-spam]');
  if (spam) spam.addEventListener('click', () => guard(() => assist('/v1/mail/profiles-spam', { method: 'PUT', body: {
    header_score_max: Number(host.querySelector('[data-spam="header_score_max"]').value),
    max_links: Number(host.querySelector('[data-spam="max_links"]').value),
    llm_verdict: host.querySelector('[data-spam="llm_verdict"]').checked } })));

  const drafts = host.querySelector('[data-drafts]'), audit = host.querySelector('[data-audit]');
  assist('/v1/mail/profiles-drafts').then(r => {
    const rows = (r.drafts || []).map(d => `<div class="pp-card"><strong>${escHtml(d.subject || '')}</strong>
      <small>${escHtml(d.profile)} → ${escHtml(d.to_domain)}</small><pre>${escHtml(d.reply || '')}</pre>
      <button class="sb-btn" type="button" data-approve="${escHtml(d.id)}">${escHtml(tt('approve'))}</button>
      <button class="sb-btn" type="button" data-reject="${escHtml(d.id)}">${escHtml(tt('reject'))}</button></div>`).join('');
    drafts.innerHTML = rows || `<span class="settings-dim">${escHtml(tt('drafts_none'))}</span>`;
    drafts.querySelectorAll('[data-approve]').forEach(b => b.addEventListener('click', () => guard(() => assist(`/v1/mail/profiles-drafts/${encodeURIComponent(b.dataset.approve)}/approve`, { method: 'POST' }))));
    drafts.querySelectorAll('[data-reject]').forEach(b => b.addEventListener('click', () => guard(() => assist(`/v1/mail/profiles-drafts/${encodeURIComponent(b.dataset.reject)}/reject`, { method: 'POST' }))));
  }).catch(() => { drafts.textContent = ''; });
  assist('/v1/mail/profiles-audit').then(r => {
    const rowsHtml = (r.rows || []).slice(0, 30).map(x =>
      `<tr><td class="mono">${escHtml(new Date((x.ts || 0) * 1000).toLocaleString())}</td><td>${escHtml(x.event || '')}</td>
       <td class="mono">${escHtml(x.profile || '')}</td><td>${escHtml(x.why || x.tool || '')}</td></tr>`).join('');
    audit.innerHTML = `<div class="set-scroll"><table class="set-table">${rowsHtml}</table></div>`;
  }).catch(() => { audit.textContent = ''; });
  };
  draw();
}
