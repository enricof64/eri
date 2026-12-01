// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tab «Accessi alle memorie» — who may read whose memories.
 *
 * One page over `GET /api/v1/memory-access` (mem0-api/memory_access.py):
 *   · administrator: every scope — personal, shared groups, AGENT scopes with
 *     their owner — and every grant, with add / revoke; the owner of an agent
 *     scope can be changed;
 *   · everybody else: read-only — their own data (themselves + the agent
 *     scopes they own) and who can read it, plus what they can read.
 * Both: «Collega un agente», which mints a token bound to ONE agent scope of
 * its owner (created on first use, `<owner>-agents`), never `all`.
 *
 * The rules are the server's (brain_core/scopes/ownership.py): the owner reads
 * and writes their agents; a `reader` grant reads and never writes. This page
 * only shows them and calls the API; after every change it re-reads.
 *
 * Markup is built by concatenation and every interpolation goes through
 * escHtml(): see scripts/ui-lint.mjs (unescaped-markup ratchet).
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, spinner } from '../ui.js';
import { t } from '../i18n.js';

let root;
let data = null;
const CLIENTS = ['claude-code', 'pi', 'hermes', 'agentmemory', 'other'];
const KIND_ICON = { human: '', shared: '', agent: '' };

const sect = (title, body) =>
  `<div class="settings-section"><div class="settings-title">${escHtml(title)}</div>` + body + '</div>';
const rowHtml = (k, v) =>
  `<div class="settings-row"><span class="settings-key">${escHtml(k)}</span><span class="settings-val">` + v + '</span></div>';
const note = s => `<div class="settings-note">${escHtml(s)}</div>`;
const dim = s => `<span class="settings-dim">${escHtml(s)}</span>`;

export async function init(el) {
  root = el;
  root.innerHTML = spinner();
  root.addEventListener('click', onClick);
  await render();
}

export function refresh() { return render(); }

async function render() {
  try {
    data = await api('/v1/memory-access');
  } catch (e) {
    root.innerHTML = `<div class="empty">${escHtml(t('tab.accessi.load_failed', { message: errMessage(e) }))}</div>`;
    return;
  }
  root.innerHTML = (data.is_admin ? adminView(data) : memberView(data)) + connectAgent(data);
}

// ── labels ───────────────────────────────────────────────────────────────────
function kindLabel(kind) {
  if (kind === 'agent') return t('tab.accessi.kind_agent');
  if (kind === 'shared') return t('tab.accessi.kind_shared');
  return t('tab.accessi.kind_person');
}

function viaLabel(via) {
  if (via === 'owner') return t('tab.accessi.via_owner');
  if (via === 'member') return t('tab.accessi.via_member');
  if (via === 'reader') return t('tab.accessi.via_reader');
  if (via === 'self') return t('tab.accessi.via_self');
  return via || '';
}

function scopeName(s) {
  return (KIND_ICON[s.kind] || '') + s.id;
}

// ── administrator ────────────────────────────────────────────────────────────
function adminView(d) {
  const people = (d.users || []).filter(u => u.active);
  const scopes = (d.scopes || []).filter(s => s.active);
  const table = '<div class="set-scroll"><table class="set-table">'
    + `<tr><th>${escHtml(t('tab.accessi.col_scope'))}</th><th>${escHtml(t('tab.accessi.col_kind'))}</th>`
    + `<th>${escHtml(t('tab.accessi.col_owner'))}</th><th>${escHtml(t('tab.accessi.col_readers'))}</th>`
    + `<th>${escHtml(t('tab.accessi.col_add'))}</th></tr>`
    + scopes.map(s => scopeRow(s, people)).join('')
    + '</table></div>';
  return sect(t('tab.accessi.scopes_title'), note(t('tab.accessi.admin_intro')) + table)
    + sect(t('tab.accessi.agents_title'), agentOwners(scopes, people))
    + sect(t('tab.accessi.grants_title'), grantList(d.grants || []));
}

function scopeRow(s, people) {
  const readers = (s.readers || []).map(r => readerChip(s, r)).join('') || dim(t('tab.accessi.nobody'));
  const taken = new Set((s.readers || []).map(r => r.user_id));
  const options = people.filter(p => p.user_id !== s.id && !taken.has(p.user_id));
  const mode = s.kind === 'shared' ? 'member' : 'reader';
  const adder = options.length
    ? `<select class="search-input" data-grant-subject="${escHtml(s.id)}" aria-label="${escHtml(t('tab.accessi.add_reader'))}">`
      + options.map(p => `<option value="${escHtml(p.user_id)}">${escHtml(p.display_name || p.user_id)}</option>`).join('')
      + '</select>'
      + `<button class="btn btn-primary btn-sm" data-action="am-grant" data-object="${escHtml(s.id)}" data-mode="${escHtml(mode)}">`
      + escHtml(t(mode === 'member' ? 'tab.accessi.add_member' : 'tab.accessi.add_reader')) + '</button>'
    : dim('—');
  return `<tr><td><b>${escHtml(scopeName(s))}</b></td><td>${escHtml(kindLabel(s.kind))}</td>`
    + `<td>${escHtml(s.kind === 'shared' ? '—' : (s.owner || t('tab.accessi.no_owner')))}</td>`
    + '<td>' + readers + '</td><td><div class="vis-add">' + adder + '</div></td></tr>';
}

function readerChip(s, r) {
  const label = `${r.user_id} · ${viaLabel(r.via)}`;
  if (r.via === 'owner') return `<div class="vis-grant"><span class="vis-obj">${escHtml(label)}</span></div>`;
  return `<div class="vis-grant"><span class="vis-obj">${escHtml(label)}</span>`
    + `<button class="btn btn-danger btn-sm" data-action="am-revoke" data-subject="${escHtml(r.user_id)}"`
    + ` data-object="${escHtml(s.id)}" data-mode="${escHtml(r.via)}">${escHtml(t('tab.accessi.revoke'))}</button></div>`;
}

function agentOwners(scopes, people) {
  const agents = scopes.filter(s => s.kind === 'agent');
  if (!agents.length) return note(t('tab.accessi.no_agents'));
  return note(t('tab.accessi.agents_intro')) + agents.map(a =>
    rowHtml(scopeName(a),
      `<select class="search-input" data-owner-of="${escHtml(a.id)}" aria-label="${escHtml(t('tab.accessi.col_owner'))}">`
      + (a.owner ? '' : `<option value="">${escHtml(t('tab.accessi.no_owner'))}</option>`)
      + people.map(p => `<option value="${escHtml(p.user_id)}"${p.user_id === a.owner ? ' selected' : ''}>`
        + escHtml(p.display_name || p.user_id) + '</option>').join('')
      + '</select>'
      + `<button class="btn btn-sm" data-action="am-owner" data-scope="${escHtml(a.id)}">${escHtml(t('tab.accessi.set_owner'))}</button>`)
  ).join('');
}

function grantList(grants) {
  if (!grants.length) return note(t('tab.accessi.no_grants'));
  return grants.map(g =>
    `<div class="vis-grant"><span class="vis-obj">${escHtml(g.subject + ' → ' + g.object)}</span>`
    + `<span class="vis-origin">${escHtml(viaLabel(g.mode) + (g.granted_by ? ' · ' + g.granted_by : ''))}</span>`
    + `<button class="btn btn-danger btn-sm" data-action="am-revoke" data-subject="${escHtml(g.subject)}"`
    + ` data-object="${escHtml(g.object)}" data-mode="${escHtml(g.mode)}">${escHtml(t('tab.accessi.revoke'))}</button></div>`
  ).join('');
}

// ── everybody else: read-only ────────────────────────────────────────────────
function memberView(d) {
  const mine = (d.scopes || []).map(s =>
    rowHtml(scopeName(s), ((s.readers || []).map(r =>
      `<div class="vis-grant"><span class="vis-obj">${escHtml(r.user_id)}</span>`
      + `<span class="vis-origin">${escHtml(viaLabel(r.via))}</span></div>`).join('')
      || dim(t('tab.accessi.only_you'))))
  ).join('');
  const readable = (d.can_read || []).map(c =>
    rowHtml((KIND_ICON[c.kind] || '') + c.id,
      `<span class="vis-origin">${escHtml(viaLabel(c.via))}</span> `
      + dim(t(c.writable ? 'tab.accessi.read_write' : 'tab.accessi.read_only')))).join('');
  return sect(t('tab.accessi.my_data_title'), note(t('tab.accessi.member_intro')) + mine
      + note(t('tab.accessi.admins_note')))
    + sect(t('tab.accessi.can_read_title'), readable || note(t('tab.accessi.nobody')));
}

// ── «Connect an agent» ───────────────────────────────────────────────────
function connectAgent(d) {
  const me = d.user_id;
  const mine = (d.is_admin ? (d.scopes || []).filter(s => s.kind === 'agent' && s.owner === me)
                           : (d.scopes || []).filter(s => s.kind === 'agent')).map(s => s.id);
  const def = `${me}-agents`;
  const scopeOpts = [...new Set([def, ...mine])];
  const owners = d.is_admin ? (d.users || []).filter(u => u.active) : [];
  const form = rowHtml(t('tab.accessi.client'),
      '<select class="search-input" id="am-client">'
      + CLIENTS.map(c => `<option value="${escHtml(c)}">${escHtml(c)}</option>`).join('') + '</select>')
    + rowHtml(t('tab.accessi.device'),
      `<input class="search-input" id="am-device" maxlength="24" placeholder="${escHtml(t('tab.accessi.device_ph'))}">`)
    + rowHtml(t('tab.accessi.agent_scope'),
      `<input class="search-input" id="am-scope" list="am-scope-list" value="${escHtml(def)}">`
      + '<datalist id="am-scope-list">'
      + scopeOpts.map(s => `<option value="${escHtml(s)}"></option>`).join('') + '</datalist>')
    + (owners.length ? rowHtml(t('tab.accessi.col_owner'),
      '<select class="search-input" id="am-owner">'
      + owners.map(u => `<option value="${escHtml(u.user_id)}"${u.user_id === me ? ' selected' : ''}>`
        + escHtml(u.display_name || u.user_id) + '</option>').join('') + '</select>') : '')
    + `<div class="vis-add"><button class="btn btn-primary btn-sm" data-action="am-connect">${escHtml(t('tab.accessi.connect'))}</button></div>`
    + '<div id="am-result"></div>';
  return sect(t('tab.accessi.connect_title'), note(t('tab.accessi.connect_intro')) + form);
}

function slug(s) {
  return String(s || '').toLowerCase().replace(/[^a-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '');
}

function connectResult(tok) {
  const gw = `${location.protocol}//${location.hostname}:3110`;
  const lines = [
    `AGENTMEMORY_URL=${gw}`,
    `AGENTMEMORY_SECRET=${tok.token}`,
  ].join('\n');
  return sect(t('tab.accessi.token_title', { scope: tok.user_scope }),
    note(t('tab.accessi.token_once'))
    + rowHtml(t('tab.accessi.token'), `<code class="copyable">${escHtml(tok.token)}</code>`)
    + rowHtml(t('tab.accessi.env_agentmemory'), `<pre class="copyable">${escHtml(lines)}</pre>`)
    + note(t('tab.accessi.token_where', { scope: tok.user_scope })));
}

// ── actions ──────────────────────────────────────────────────────────────────
async function onClick(e) {
  const b = e.target.closest('[data-action]');
  if (!b || !root.contains(b)) return;
  const a = b.dataset.action;
  try {
    if (a === 'am-grant') {
      const sel = root.querySelector(`[data-grant-subject="${CSS.escape(b.dataset.object)}"]`);
      if (!sel?.value) return;
      await api('/v1/memory-access/grants',
        { body: { subject: sel.value, object: b.dataset.object, mode: b.dataset.mode } });
      toast(t('tab.accessi.granted', { subject: sel.value, object: b.dataset.object }));
      await render();
    } else if (a === 'am-revoke') {
      const { subject, object, mode } = b.dataset;
      if (!confirm(t('tab.accessi.confirm_revoke', { subject, object }))) return;
      await api(`/v1/memory-access/grants?subject=${encodeURIComponent(subject)}`
        + `&object=${encodeURIComponent(object)}&mode=${encodeURIComponent(mode)}`, { method: 'DELETE' });
      toast(t('tab.accessi.revoked', { subject, object }));
      await render();
    } else if (a === 'am-owner') {
      const sel = root.querySelector(`[data-owner-of="${CSS.escape(b.dataset.scope)}"]`);
      if (!sel?.value) return;
      await api(`/v1/memory-access/agent-scopes/${encodeURIComponent(b.dataset.scope)}`,
        { method: 'PATCH', body: { owner_id: sel.value } });
      toast(t('tab.accessi.owner_set', { scope: b.dataset.scope, owner: sel.value }));
      await render();
    } else if (a === 'am-connect') {
      const client = root.querySelector('#am-client')?.value || 'other';
      const owner = root.querySelector('#am-owner')?.value || data.user_id;
      const device = slug(root.querySelector('#am-device')?.value) || 'agent';
      const scope = slug(root.querySelector('#am-scope')?.value);
      const name = slug(`${owner}-${client}-${device}`).slice(0, 64);
      const tok = await api('/v1/mcp-tokens/', { body: {
        name, agent: client, agent_scope: scope || null,
        owner: owner !== data.user_id ? owner : null, expires_days: 365 } });
      await render();
      const out = root.querySelector('#am-result');
      if (out) out.innerHTML = connectResult(tok);
    }
  } catch (err) {
    toast(t('tab.accessi.error', { message: errMessage(err) }));
  }
}
