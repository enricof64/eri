// SPDX-License-Identifier: MPL-2.0
/** Connector forms drawn from the catalog (single and multi-account), their save/test/unlink actions and the «on behalf of» audit log. */
import { api } from '../api.js';
import { escHtml, spinner, toast } from '../ui.js';
import { state } from '../app.js';
import { t } from '../i18n.js';
import { adminMailboxRows } from '../tabs/mail-connect-model.js';
import { integrationReason, integrationStateKey, integrationsById, sharedConfigured } from '../tabs/connectors-model.js';
import { S, cField, cText, connectorsByScope, fmtDt, getIntegrations } from './core.js';
import { CATEGORY_ORDER, groupByCategory, identityOf, statusOf, STATUS } from './conn-model.js';
import { connCardHtml, groupHtml, stateHtml } from './conn-ui.js';

// ── Connector forms, generated from the catalog ──────────────────────────────
// No field is written here: label, type, required flag and help texts come from
// packages/brain_core/connectors/. Adding a service to the project does not
// require touching this file.

function connectorCard(key, c, st, it, routingHtml = '') {
  const cfg = st?.config || {};
  const fromEnv = new Set(st?.from_env || []);
  const elsewhere = st?.elsewhere;
  // «Provided by the server»: the server's instance (e.g. media-agent) is already linked; the personal fields are only
  // an optional alternative, so we do not declare «Missing: API key» (the card used to say the opposite of itself).
  const serverProvided = !!(it && it.state === 'provided_by_server');
  const missing = serverProvided ? [] : (st?.missing || []);
  const ok = st?.configured && !missing.length;
  const integrationNoteHtml = it && (it.state === 'provided_by_server' || it.reason === 'reuses') ? `<div class="settings-note settings-tight">${escHtml(integrationReason(it, t))}</div>` : '';
  const unlocksHtml = !it && !st?.configured && !elsewhere && c.unlocks ? `<div class="settings-note settings-tight svc-unlocks">${escHtml(t('tab.sistema.svc.unlocks', { text: cText(key, 'unlocks', c.unlocks) }))}</div>` : '';
  const envWarningHtml = !it && elsewhere ? `<div class="settings-note settings-warn settings-tight">${escHtml(t('tab.sistema.svc.env_warning'))}</div>` : '';
  const docsHtml = c.docs ? ` <a href="${escHtml(c.docs)}" target="_blank" rel="noopener">${escHtml(t('tab.sistema.svc.docs'))} ↗</a>` : '';

  const inner = `
      <div class="settings-note settings-tight">
        ${escHtml(cText(key, 'summary', c.summary))}${docsHtml}
      </div>
      ${integrationNoteHtml}${unlocksHtml}${envWarningHtml}
      <div class="svc-fields">
        ${(c.fields || []).map(f => {
          const k = f.key;
          const cur = cfg[k];
          return `
          <div class="svc-field">
            <label for="svc-${escHtml(key)}-${escHtml(k)}">
              ${escHtml(cField(key, f, 'label'))}${f.required ? ' *' : ''}
              ${cur !== undefined
                ? `<span class="${escHtml(fromEnv.has(k) ? 'svc-env' : 'svc-set')}">— ${escHtml(
                     t(fromEnv.has(k) ? 'tab.sistema.svc.from_env' : 'tab.sistema.svc.current',
                       { value: String(cur) }))}</span>`
                : `<span class="svc-unset">— ${escHtml(t('tab.sistema.svc.empty'))}</span>`}
            </label>
            <input class="search-input" id="svc-${escHtml(key)}-${escHtml(k)}"
                   data-field="${escHtml(k)}"
                   type="${f.secret ? 'password' : f.type === 'int' ? 'number' : 'text'}"
                   autocomplete="off"
                   placeholder="${escHtml(cur !== undefined ? t('tab.sistema.svc.keep_current')
                                                            : (f.placeholder || f.default || ''))}">
            ${f.help ? `<div class="settings-note">${escHtml(cField(key, f, 'help'))}</div>` : ''}
          </div>`;
        }).join('')}
      </div>
      ${missing.length ? `<div class="settings-note settings-warn">
        ${escHtml(t('tab.sistema.svc.missing', { fields: missing.join(', ') }))}</div>` : ''}
      <div style="display:flex;gap:var(--s-2);margin-top:var(--s-3)">
        <button class="btn btn-primary btn-sm" data-action="save-service" data-svc="${escHtml(key)}">${escHtml(t('common.save'))}</button>
        ${c.testable && c.scope === 'per_user' && Object.keys(cfg).length ? `<button class="btn btn-sm" data-action="test-service"
           data-svc="${escHtml(key)}">${escHtml(t('tab.sistema.svc.test'))}</button>` : ''}
        ${Object.keys(cfg).length ? `<button class="btn btn-danger btn-sm" data-action="clear-service"
           data-svc="${escHtml(key)}" data-label="${escHtml(cText(key, 'label', c.label))}">${escHtml(t('tab.sistema.svc.unlink'))}</button>` : ''}
      </div>
    `;
  const label = cText(key, 'label', c.label);
  const status = statusOf({ it, configured: !!(st?.configured || elsewhere), missing });
  return connCardHtml({ key, label, summary: cText(key, 'summary', c.summary), status,
    identity: identityOf(c, cfg), inner: inner + routingHtml, category: c.category ? t(`tab.sistema.cat.kind.${c.category}`, null, c.category) : '',
    testable: !!(c.testable && c.scope === 'per_user' && Object.keys(cfg).length),
    canDisconnect: Object.keys(cfg).length > 0, integration: it });
}// ── Multi-account connectors (e.g. Email: N mailboxes per person) ───────────
// Each instance has an id chosen by the person (`personale`, `lavoro`) and lives
// in /v1/users/<u>/services/<key>/instances/<id>. Same fields as the catalog,
// same rule for secrets: the GET masks them, the PATCH writes only what is filled.
// One instance field: every value goes through escHtml() in here.
function instanceField(key, iid, cfg, f) {
  {
    const k = f.key;
    const cur = cfg[k];
    const id = `svc-${key}-${iid}-${k}`;
    if (f.type === 'bool') {
      const on = ['1', 'true', 'si', 'yes'].includes(String(cur ?? '').toLowerCase());
      return `<div class="svc-field"><label class="set-inline-label">
          <input type="checkbox" id="${escHtml(id)}" data-field="${escHtml(k)}" data-bool="1" ${on ? 'checked' : ''}>
          ${escHtml(cField(key, f, 'label'))}</label>
          ${f.help ? `<div class="settings-note">${escHtml(cField(key, f, 'help'))}</div>` : ''}</div>`;
    }
    return `<div class="svc-field">
        <label for="${escHtml(id)}">${escHtml(cField(key, f, 'label'))}${f.required ? ' *' : ''}
          ${cur !== undefined ? `<span class="svc-set">— ${escHtml(t('tab.sistema.svc.current', { value: String(cur) }))}</span>` : ''}
        </label>
        <input class="search-input" id="${escHtml(id)}" data-field="${escHtml(k)}"
               type="${f.secret ? 'password' : f.type === 'int' ? 'number' : 'text'}" autocomplete="off"
               placeholder="${escHtml(cur !== undefined ? t('tab.sistema.svc.keep_current') : (f.placeholder || f.default || ''))}">
        ${f.help ? `<div class="settings-note">${escHtml(cField(key, f, 'help'))}</div>` : ''}
      </div>`;
  }
}

function multiConnectorCard(key, c, st, it) {
  const inst = st?.instances || {};
  const ids = Object.keys(inst);
  const label = cText(key, 'label', c.label);
  const rowsHtml = ids.map(iid => {
    const cfg = inst[iid].config || {};
    const missing = inst[iid].missing || [];
    const fieldsHtml = (c.fields || []).map(f => instanceField(key, iid, cfg, f)).join('');
    const isDefault = ['1', 'true'].includes(String(cfg.default || '').toLowerCase());
    return `<details class="svc-inst" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">
      <summary><b>${escHtml(iid)}</b> · ${escHtml(String(cfg.address || ''))}
        ${isDefault ? ` · ${escHtml(t('tab.sistema.svc.multi_default'))}` : ''}
        ${missing.length ? ` · <span class="settings-warn">${escHtml(t('tab.sistema.svc.missing', { fields: missing.join(', ') }))}</span>` : ''}
      </summary>
      <div class="svc-fields">${fieldsHtml}</div>
      <div style="display:flex;gap:var(--s-2);margin-top:var(--s-3)">
        <button class="btn btn-primary btn-sm" data-action="save-instance" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">${escHtml(t('common.save'))}</button>
        <button class="btn btn-sm" data-action="test-instance" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">${escHtml(t('tab.sistema.svc.multi_test'))}</button>
        <button class="btn btn-danger btn-sm" data-action="delete-instance" data-svc="${escHtml(key)}" data-inst="${escHtml(iid)}">${escHtml(t('tab.sistema.svc.unlink'))}</button>
      </div>
    </details>`;
  }).join('');
  const room = ids.length < (c.max_instances || 10);
  const integrationNoteHtml = it && (it.state === 'provided_by_server' || it.reason === 'reuses') ? `<div class="settings-note settings-tight">${escHtml(integrationReason(it, t))}</div>` : '';
  const unlocksHtml = !it && !ids.length && c.unlocks ? `<div class="settings-note settings-tight svc-unlocks">${escHtml(t('tab.sistema.svc.unlocks', { text: cText(key, 'unlocks', c.unlocks) }))}</div>` : '';
  const docsHtml = c.docs ? ` <a href="${escHtml(c.docs)}" target="_blank" rel="noopener">${escHtml(t('tab.sistema.svc.docs'))} ↗</a>` : '';

  const inner = `
      <div class="settings-note settings-tight">
        ${escHtml(cText(key, 'summary', c.summary))}${docsHtml}
      </div>
      ${integrationNoteHtml}${unlocksHtml}
      ${rowsHtml}
      ${room ? `<details class="svc-inst" data-svc="${escHtml(key)}" data-inst="">
        <summary>＋ ${escHtml(t('tab.sistema.svc.multi_add', { service: label }))}</summary>
        <div class="svc-field">
          <label for="svc-${escHtml(key)}-new-id">${escHtml(t('tab.sistema.svc.multi_id'))} *</label>
          <input class="search-input" id="svc-${escHtml(key)}-new-id" data-new-id="1" type="text"
                 autocomplete="off" placeholder="personale" pattern="[a-z0-9][a-z0-9_-]{0,31}">
          <div class="settings-note">${escHtml(t('tab.sistema.svc.multi_id_help'))}</div>
        </div>
        <div class="svc-fields">${(c.fields || []).map(f => instanceField(key, '_new', {}, f)).join('')}</div>
        <button class="btn btn-primary btn-sm" data-action="save-instance" data-svc="${escHtml(key)}" data-inst="">${escHtml(t('common.save'))}</button>
      </details>` : ''}
    `;
  const anyMissing = ids.some(iid => (inst[iid].missing || []).length);
  const first = ids.length ? (inst[ids[0]].config || {}) : {};
  return connCardHtml({ key, label, summary: cText(key, 'summary', c.summary),
    status: statusOf({ it, instances: ids.length, missing: anyMissing ? ['x'] : [] }),
    identity: ids.length > 1 ? t('tab.sistema.svc.multi_count', { count: ids.length }) : identityOf(c, first),
    inner, multi: true, integration: it, category: c.category ? t(`tab.sistema.cat.kind.${c.category}`, null, c.category) : '' });
}

// An administrator looking at somebody ELSE's mailboxes (SPEC §311.1): read-only rows and «Remove» only.
// The server refuses add/edit/test (403 mail.owner_only), so the controls are not drawn at all.
function mailAdminCard(key, c, st) {
  const rows = adminMailboxRows(st?.instances).map(r => `<div class="settings-row" style="display:block" data-mbox="${escHtml(r.id)}">
      <div class="settings-strong">${escHtml(r.name)}${r.provider ? ` <span class="settings-dim">· ${escHtml(r.provider)}</span>` : ''}</div>
      <div class="settings-note" role="status">${escHtml(t(r.status.key))}</div>
      <div class="set-form-row"><button class="btn btn-sm btn-danger" data-action="admin-remove-mailbox"
        data-svc="${escHtml(key)}" data-inst="${escHtml(r.id)}" data-name="${escHtml(r.name)}">${escHtml(t('tab.sistema.mail.admin_remove'))}</button></div></div>`).join('');
  const inner = `<div class="settings-note settings-tight">${escHtml(t('tab.sistema.mail.admin_note'))}</div>
      ${rows || `<p class="settings-note">${escHtml(t('tab.sistema.mail.empty'))}</p>`}`;
  return connCardHtml({ key, label: t('tab.sistema.mail.title'), summary: t('tab.sistema.mail.admin_note'),
    status: rows ? STATUS.CONNECTED : STATUS.OFF, identity: '', inner, multi: true, category: '' });
}

export async function adminRemoveMailbox(key, iid, name) {
  if (!confirm(t('tab.sistema.mail.admin_confirm_remove', { name: name || iid }))) return;
  try {
    await api(instPath(key, iid), { method: 'DELETE' });
    toast(t('tab.sistema.svc.unlinked', { service: name || iid }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

const instPath = (key, iid) =>
  `/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}/instances/${encodeURIComponent(iid)}`;

export async function saveInstance(key, iid) {
  const box = S.root?.querySelector(`.svc-inst[data-svc="${CSS.escape(key)}"][data-inst="${CSS.escape(iid)}"]`);
  if (!box || !svcTargetUser) return;
  let id = iid;
  if (!id) {
    id = (box.querySelector('input[data-new-id]')?.value || '').trim().toLowerCase();
    if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(id)) { toast(t('tab.sistema.svc.multi_id_help')); return; }
  }
  const patch = {};
  box.querySelectorAll('input[data-field]').forEach(i => {
    if (i.dataset.bool) { patch[i.dataset.field] = i.checked ? 'true' : 'false'; return; }
    const v = i.value.trim();
    if (v) patch[i.dataset.field] = v;     // empty = leave alone (masked secrets)
  });
  if (!iid && !patch.label) patch.label = id;
  try {
    await api(instPath(key, id), { method: 'PATCH', body: { config: patch } });
    toast(t('tab.sistema.svc.saved', { service: `${cText(key, 'label', S.catalog?.[key]?.label) || key} · ${id}` }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

export async function testInstance(key, iid) {
  try {
    const d = await api(`${instPath(key, iid)}/test`, { method: 'POST', body: {} });
    const v = { service: iid, imap: d?.imap || '—', smtp: d?.smtp || '—' };
    toast(d?.ok ? t('tab.sistema.svc.multi_test_ok', v)
      : d?.reason === 'incomplete' ? t('tab.sistema.svc.multi_test_incomplete', v)
      : t('tab.sistema.svc.multi_test_failed', v));
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

export async function deleteInstance(key, iid) {
  if (!confirm(t('tab.sistema.svc.confirm_unlink', { service: iid }))) return;
  try {
    await api(instPath(key, iid), { method: 'DELETE' });
    toast(t('tab.sistema.svc.unlinked', { service: iid }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

// The user whose connections are being edited: oneself in the self-service
// section, anyone in the administrative one.
let svcTargetUser = '';

// «Stai configurando come: X» — whenever an administrator edits somebody
// else's connectors, wherever the form is. The server records every such
// read and change (GET /v1/users/<u>/audit), and the person sees it.
function actingAsBanner(uid) {
  if (!S.me || !uid || uid === S.me.user_id) return '';
  const u = (state.users || []).find(x => x.user_id === uid);
  const name = u?.display_name || uid;
  return `<div class="settings-note settings-warn" role="status" data-acting-as="${escHtml(uid)}">
    ⚠ ${escHtml(t('tab.gestisci.acting_as', { user: name, id: uid }))}
    <span class="settings-dim">— ${escHtml(t('tab.gestisci.acting_as_note'))}</span></div>`;
}

export async function renderConnectorForms(uid, container) {
  svcTargetUser = uid;
  container.innerHTML = spinner();
  let services = {}, intData = null;
  try {
    // getIntegrations never throws: without it the cards keep their old badges
    const [svcs, ints] = await Promise.all([api(`/v1/users/${encodeURIComponent(uid)}/services`),
                                            getIntegrations(uid)]);
    services = svcs.services || {};
    intData = ints;
  } catch (e) {
    container.innerHTML = stateHtml('error', t('tab.sistema.svc.unavailable', { message: e.message }), true);
    return;
  }
  const ints = integrationsById(intData);
  // her own page: the guided «Mail» card replaces the raw multi-account form (an administrator
  // looking at somebody else's modules keeps the generic one, with redacted addresses)
  const ownPage = container.id === 'my-connectors';
  const entries = connectorsByScope('per_user').filter(([key]) => !(ownPage && key === 'email'));
  const cards = entries.map(([key, c]) =>
    key === 'email' && !ownPage && uid !== S.me?.user_id ? mailAdminCard(key, c, services[key])
      : (c.multi ? multiConnectorCard : connectorCard)(key, c, services[key], ints[key]));
  const orphans = Object.entries(services).filter(([k, v]) => v.unknown)
    .map(([k, v]) => `<div class="settings-note settings-warn">
      ${escHtml(t('tab.sistema.svc.orphan', { key: k, config: JSON.stringify(v.config) }))}</div>`);
  container.innerHTML = actingAsBanner(uid) + groupedCards(entries, cards)
    + orphans.join('');
  restoreOpen(container);
}

/** Cards grouped by category, in the category order of the page. `cards[i]` belongs to `entries[i]`. */
function groupedCards(entries, cards) {
  const byKey = new Map(entries.map(([k], i) => [k, cards[i]]));
  if (!entries.length) return stateHtml('empty', t('tab.sistema.hub.empty'));
  return groupByCategory(entries, CATEGORY_ORDER).map(g =>
    groupHtml(g.category === 'other' ? t('tab.sistema.hub.group_rest') : t(`tab.sistema.cat.kind.${g.category}`, null, g.category),
      g.items.map(([k]) => byKey.get(k)))).join('');
}

// A save redraws the cards: the dialog the person was in is opened again, so the
// confirmation toast and the new status are seen where the work was done.
let openKey = '';
export function rememberOpen(key) { openKey = key || ''; }
function restoreOpen(container) {
  if (!openKey) return;
  const dlg = container.querySelector(`.conn-card[data-svc="${CSS.escape(openKey)}"] dialog.conn-dialog`);
  openKey = '';
  if (dlg && typeof dlg.showModal === 'function') dlg.showModal();
}

// ── «On behalf of» log ───────────────────────────────────────────────────────
const AUDIT_ACTIONS = ['view', 'service.update', 'service.replace', 'service.unlink', 'service.test',
  'instance.update', 'instance.delete', 'instance.test', 'user.create', 'user.update',
  'user.deactivate', 'grant.add', 'grant.revoke',
  'impersonation.start', 'impersonation.end', 'impersonation.action', 'impersonation.denied'];

function auditWhat(e) {
  const d = e.detail || {};
  const bits = [];
  if (d.what) bits.push(d.what);
  if (d.service) bits.push(d.instance ? `${d.service} · ${d.instance}` : d.service);
  if (d.keys?.length) bits.push(t('tab.gestisci.audit_keys', { keys: d.keys.join(', ') }));
  if (d.fields?.length) bits.push(t('tab.gestisci.audit_keys', { keys: d.fields.join(', ') }));
  if (d.object) bits.push(`${d.subject} → ${d.object} (${d.mode})`);
  if (d.method && d.path) bits.push(`${d.method} ${d.path}`);
  if (d.reason) bits.push(d.reason);
  if (d.ok !== undefined) bits.push(d.ok ? '✓' : '✗');
  return bits.join(' · ');
}

export async function renderAudit(container, uid) {
  if (!container) return;
  container.innerHTML = spinner();
  let events = [];
  try {
    events = (await api(`/v1/users/${encodeURIComponent(uid)}/audit?limit=100`)).events || [];
  } catch (e) {
    container.innerHTML = `<div class="settings-err">${escHtml(t('tab.sistema.error', { message: e.message }))}</div>`;
    return;
  }
  if (!events.length) {
    container.innerHTML = `<div class="settings-note">${escHtml(t('tab.gestisci.audit_empty'))}</div>`;
    return;
  }
  container.innerHTML = events.map(e => {
    const action = AUDIT_ACTIONS.includes(e.action) ? t(`tab.gestisci.action.${e.action.replace(/\./g, '_')}`) : e.action;
    return `<div class="settings-row">
      <span class="settings-key">${escHtml(fmtDt(e.at))}</span>
      <span class="settings-val"><b>${escHtml(e.actor)}</b> — ${escHtml(action)}
        <span class="settings-dim">${escHtml(auditWhat(e))}</span></span></div>`;
  }).join('');
}

export async function saveService(key) {
  const box = S.root?.querySelector(`.svc[data-svc="${CSS.escape(key)}"]`);
  if (!box || !svcTargetUser) return;
  const patch = {};
  box.querySelectorAll('input[data-field]').forEach(i => {
    const v = i.value.trim();
    if (v) patch[i.dataset.field] = v;   // empty = leave alone: the GET masks secrets
  });
  if (!Object.keys(patch).length) { toast(t('tab.sistema.svc.nothing_to_update')); return; }
  const shared = (S.catalog?.[key]?.scope === 'shared');
  const path = shared ? `/v1/services/${encodeURIComponent(key)}`
                      : `/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}`;
  try {
    await api(path, { method: 'PATCH', body: { config: patch } });
    toast(t('tab.sistema.svc.saved', { service: cText(key, 'label', S.catalog?.[key]?.label) || key }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

// «Test»: an authenticated request made by eri-brain-api with the SAVED
// configuration (first save, then test). It returns only outcome and HTTP code.
export async function testService(key) {
  if (!svcTargetUser) return;
  const label = cText(key, 'label', S.catalog?.[key]?.label) || key;
  try {
    const d = await api(`/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}/test`,
      { method: 'POST', body: {} });
    const v = { service: label, status: d?.status ?? '—' };
    toast(d?.ok ? t('tab.sistema.svc.test_ok', v)
      : d?.reason === 'rejected' ? t('tab.sistema.svc.test_rejected', v)
      : d?.reason === 'unreachable' ? t('tab.sistema.svc.test_unreachable', v)
      : d?.reason === 'incomplete' ? t('tab.sistema.svc.test_incomplete', v)
      : t('tab.sistema.svc.test_failed', v));
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

export async function clearService(key, label) {
  if (!confirm(t('tab.sistema.svc.confirm_unlink', { service: label }))) return;
  const shared = (S.catalog?.[key]?.scope === 'shared');
  try {
    if (shared) {
      const cur = await api(`/v1/services/${encodeURIComponent(key)}`);
      const wipe = {}; Object.keys(cur.config || {}).forEach(k => { wipe[k] = ''; });
      await api(`/v1/services/${encodeURIComponent(key)}`, { method: 'PATCH', body: { config: wipe } });
    } else {
      await api(`/v1/users/${encodeURIComponent(svcTargetUser)}/services/${encodeURIComponent(key)}`,
        { method: 'PUT', body: { config: {} } });
    }
    toast(t('tab.sistema.svc.unlinked', { service: label }));
    await reloadCurrentForms();
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

export async function reloadCurrentForms() {
  rememberOpen(S.root?.querySelector('dialog.conn-dialog[open]')?.closest('.conn-card')?.dataset.svc);
  const mg = S.root?.querySelector('#mg-connectors');
  if (mg) {
    await renderConnectorForms(svcTargetUser, mg);
    return renderAudit(S.root.querySelector('#mg-audit'), svcTargetUser);
  }
  const own = S.root?.querySelector('#my-connectors');
  if (own) return renderConnectorForms(svcTargetUser, own);
  const admin = S.root?.querySelector('#svc-list');
  if (admin) return renderConnectorForms(svcTargetUser, admin);
  const sh = S.root?.querySelector('#shared-list');
  // Redrawn with the SAME filter it was drawn with: reloading it without a
  // filter would make the two models show up at the bottom of «Connettori» after
  // the first save, and vanish again on changing section.
  if (sh) return renderSharedConnectors(sh, sharedFilter);
}

// `filter` chooses WHICH shared connectors to draw: the Modelli section wants
// the two of category `ai`, the Connettori section all the others. The default
// draws everything, so the function stays correct even if one day a third place
// wants them together.
let sharedFilter = () => true;

export async function renderSharedConnectors(container, filter = () => true) {
  if (!container) return;
  sharedFilter = filter;
  container.innerHTML = spinner();
  const out = [];
  for (const [key, c] of connectorsByScope('shared').filter(([, c2]) => filter(c2))) {
    let st = { config: {}, missing: [] };
    try { st = await api(`/v1/services/${encodeURIComponent(key)}`); } catch {}
    const routing = c.routing || {};
    const routingHtml = (routing.label ? `<div class="settings-note">
         <b>${escHtml(t('tab.sistema.conn.routing'))}</b> ${escHtml(t(`connector.${key}.routing.label`, null, routing.label))}${
           routing.help ? ' — ' + escHtml(t(`connector.${key}.routing.help`, null, routing.help)) : ''}
         ${routing.env ? `<br>${escHtml(t('tab.sistema.conn.routing_env', { env: routing.env }))}` : ''}
       </div>` : '');
    out.push(connectorCard(key, c, { ...st, configured: sharedConfigured(st.config) }, undefined, routingHtml));
  }
  const gridHtml = out.join('');
  container.innerHTML = out.length ? `<div class="conn-grid">${gridHtml}</div>` : '';
  restoreOpen(container);
}
