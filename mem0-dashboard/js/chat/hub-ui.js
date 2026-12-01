// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Hub — inside the Agent Studio's «Catalogo» (agents) and «Skill» (skills) tabs (docs/brain-assist/SPEC.md §42.12):
 * one catalogue of the agents and skills shipped with ERI and of the hubs the
 * administrator configured. «Vedi e installa» opens the consent screen: what
 * the item may do, recomputed by the server from the item's own files (reads,
 * writes, tool servers, phone actions, connections, network, memory), one
 * checkbox per tool, the full text, and — for an item that is not verified —
 * a second confirmation. Only the ticked tools are installed.
 *
 * Mounted inside studio-ui.js (it owns the root and the listeners and calls
 * the handlers here). Every server string is escaped. Pure part: hub.js.
 */
import { t, lang } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import { assist as rawAssist } from './client.js';
import * as HUB from './hub.js';

const enc = encodeURIComponent;
const H = { data: null, cur: null, ticked: [], confirm: false, busy: false };
let redraw = () => {};
// The Studio's transport: the chat's, so a work conversation's space goes along (SPEC §131).
let transport = rawAssist;
const assist = (path, opts) => transport(path, opts);
let errorText = e => String((e && e.message) || e);
let openAgent = () => {};
let reloadAgents = () => {};
let loading = false;

const badge = (text, tone) => `<span class="chat-auto-badge" data-tone="${escHtml(tone || 'idle')}">${escHtml(text)}</span>`;
const note = (text, tone) => `<p class="chat-auto-note" data-tone="${escHtml(tone || 'warn')}">${escHtml(text)}</p>`;
const fail = e => toast(errorText(e));
const tx = (k, vars) => t(`tab.chat.hub.${k}`, vars);

/** `c`: {render(), errorText(e), reloadAgents(), openAgent(id)} from the Studio. */
export function configure(c) {
  if (c.render) redraw = c.render;
  if (c.assist) transport = c.assist;
  if (c.errorText) errorText = c.errorText;
  if (c.openAgent) openAgent = c.openAgent;
  if (c.reloadAgents) reloadAgents = c.reloadAgents;
}

export function reset() { H.cur = null; H.ticked = []; H.confirm = false; }

export function data() { return H.data; }

export function hasCur() { return !!H.cur; }

export function consent() { return consentHtml(); }

export function ensure() {
  if (!H.data && !loading) {
    loading = true;
    load().finally(() => { loading = false; });
  }
}

export async function load() {
  try { H.data = await assist(`/v1/hub/catalog?lang=${enc(lang)}`); } catch (e) {
    fail(e);
    H.data = H.data || { hubs: [], items: [], unverified_writes_allowed: false };
  }
  redraw();
}

// ── rendering ───────────────────────────────────────────────────────────────

function itemBadges(it) {
  const bk = HUB.badgeKey(it);
  return badge(tx(`badge_${bk}`), bk === 'external' ? 'idle' : 'ok')
    + (it.verified ? '' : ' ' + badge(tx('unverified'), 'warn'));
}

function tile(it) {
  const missingHtml = (it.missing_servers || []).length
    ? `<small class="chat-auto-err">${escHtml(tx('missing_servers', { list: it.missing_servers.join(', ') }))}</small>` : '';
  let actHtml;
  if (it.installed_id && it.kind === 'agent') {
    actHtml = `<button type="button" class="btn" data-hub="open" data-id="${escHtml(it.installed_id)}">${escHtml(tx('open'))}</button>`;
  } else if (it.installed_id) {
    actHtml = badge(tx('installed_badge'), 'ok');
  } else {
    actHtml = `<button type="button" class="btn btn--primary" data-hub="review" data-key="${escHtml(it.key)}"${H.busy ? ' disabled' : ''}>${escHtml(tx('review'))}</button>`;
  }
  return `<li class="st-tile">
      <span class="chat-gal-av" aria-hidden="true">${escHtml(it.emoji || (it.kind === 'skill' ? '📄' : '✦'))}</span>
      <strong>${escHtml(it.name || it.id)}</strong><small>${escHtml(it.description || '')}</small>
      <span>` + itemBadges(it) + '</span>' + missingHtml + `
      <div class="chat-form-actions chat-auto-actions">` + actHtml + '</div></li>';
}

export function skillsHtml() {
  if (!H.data) {
    ensure();
    return '';
  }
  const items = (H.data.items || []).filter(it => it.kind === 'skill');
  if (!items.length) return '';
  return `<section class="chat-gal-sec"><h3>${escHtml(tx('skills_title'))}</h3><p class="chat-auto-dim">${escHtml(tx('lead'))}</p><ul class="st-tiles">` + items.map(tile).join('') + '</ul></section>';
}

export function hubErrors() {
  if (!H.data) return [];
  return (H.data.hubs || []).filter(h => h.error)
    .map(h => (h.name || h.url || h.id) + ': ' + tx('hub_error', { code: h.error }));
}

function entryRow(e) {
  const on = H.ticked.includes(e.tool);
  const bits = [];
  if (e.group === 'server') bits.push(tx(e.present ? 'present' : 'missing'));
  if (HUB.dropped(e)) bits.push(tx('unavailable'));
  if (e.needs_approval) bits.push(tx('approval'));
  if (e.trusted) bits.push(tx('trusted_note'));
  const shown = (e.matches || []).filter(m => m !== e.tool).slice(0, 8);
  return `<div class="st-tool"><label class="chat-check">
      <input type="checkbox" data-hub-c="tick" data-tool="${escHtml(e.tool)}"${on ? ' checked' : ''}>
      <code>${escHtml(e.tool)}</code>${bits.length ? ` <small>${escHtml(bits.join(' · '))}</small>` : ''}</label>`
    + (shown.length ? `<small>${escHtml(shown.join(', '))}</small>` : '') + '</div>';
}

function groupHtml(title, hint, list) {
  if (!list.length) return '';
  return `<section class="chat-gal-sec"><h3>${escHtml(title)}</h3>`
    + (hint ? `<p class="chat-auto-dim">${escHtml(hint)}</p>` : '')
    + '<div class="st-tools">' + list.map(entryRow).join('') + '</div></section>';
}

function consentHtml() {
  const cur = H.cur;
  const it = cur.item || {};
  const perms = cur.permissions || {};
  const st = HUB.installState(cur, H.ticked, H.confirm, !!(H.data && H.data.unverified_writes_allowed));
  const g = HUB.permGroups(perms);
  let out = `<div class="chat-auto-row"><button type="button" class="btn" data-hub="back">← ${escHtml(tx('back'))}</button></div>
    <section class="chat-gal-sec"><h3>${escHtml(it.emoji || '')} ${escHtml(it.name || it.id || '')}</h3>
      <p>` + itemBadges({ ...it, verified: cur.verified, badge: cur.badge }) + `</p>
      <p class="chat-auto-dim">${escHtml(it.description || '')}</p></section>`;
  if (!cur.verified) {
    out += note(tx('unverified_note'), 'warn')
      + `<label class="chat-check"><input type="checkbox" data-hub-c="confirm"${H.confirm ? ' checked' : ''}> ${escHtml(tx('confirm_unverified'))}</label>`;
  }
  out += groupHtml(tx('g_all'), '', g.all)
    + groupHtml(tx('g_read'), '', g.read)
    + groupHtml(tx('g_write'), tx('g_write_note'), g.write)
    + groupHtml(tx('g_server'), tx('g_server_note'), g.server)
    + groupHtml(tx('g_device'), '', g.device);
  const missing = (perms.tool_servers || []).filter(s => !s.present);
  if (missing.length) {
    out += `<section class="chat-gal-sec"><h3>${escHtml(tx('g_server'))}</h3><ul class="chat-auto-list">`
      + missing.map(s => `<li><code>${escHtml(s.slug)}</code> — ${escHtml(tx('missing'))}${s.note ? ` <small>${escHtml(s.note)}</small>` : ''}</li>`).join('')
      + `</ul><p class="chat-auto-dim">${escHtml(tx('register_source'))}</p>
      <button type="button" class="btn" data-st-sub="sources">${escHtml(t('tab.chat.studio.sub.sources'))}</button></section>`;
  }
  const facts = [];
  if ((perms.connectors || []).length) facts.push(tx('connectors_note', { list: perms.connectors.join(', ') }));
  for (const k of HUB.networkKeys(perms)) facts.push(tx(`net_${k}`));
  if (perms.memory_write) facts.push(tx('mem_write'));
  if ((perms.undeclared || []).length) facts.push(tx('undeclared', { list: perms.undeclared.join(', ') }));
  if (it.kind === 'skill') facts.push(tx('skill_text_only'));
  if (facts.length) out += `<ul class="chat-auto-list">${facts.map(f => `<li>${escHtml(f)}</li>`).join('')}</ul>`;
  const text = it.kind === 'skill' ? it.body : it.instructions;
  if (text) {
    out += `<details><summary>${escHtml(tx(it.kind === 'skill' ? 'body' : 'instructions'))}</summary>
      <pre class="st-skill-body">${escHtml(text)}</pre></details>`;
  }
  if (st.reason === 'writes') out += note(tx('blocked_writes'), 'warn');
  out += `<div class="chat-form-actions">
      <button type="button" class="btn" data-hub="back">${escHtml(tx('back'))}</button>
      <button type="button" class="btn btn--primary" data-hub="install"${st.ok && !H.busy ? '' : ' disabled'}>${escHtml(tx('install'))}</button>
    </div>`;
  return out;
}

// ── actions ─────────────────────────────────────────────────────────────────

export async function review(key) {
  const it = ((H.data && H.data.items) || []).find(x => x.key === key);
  if (!it || H.busy) return;
  H.busy = true;
  redraw();
  try {
    H.cur = await assist(`/v1/hub/items/${enc(it.hub)}/${enc(it.kind)}/${enc(it.id)}/permissions?lang=${enc(lang)}`);
    H.ticked = HUB.defaultTicked(H.cur.permissions);
    H.confirm = false;
  } catch (e) { fail(e); H.cur = null; } finally { H.busy = false; redraw(); }
}

async function install() {
  if (!H.cur || H.busy) return;
  const kind = H.cur.item && H.cur.item.kind;
  H.busy = true;
  redraw();
  try {
    await assist('/v1/hub/install', { body: HUB.installBody(H.cur, H.ticked, H.confirm, lang) });
    toast(tx('done'));
    reset();
    if (kind === 'agent') reloadAgents();
    await load();
  } catch (e) { fail(e); } finally { H.busy = false; redraw(); }
}

/** Click inside the tab; true when handled. */
export function onClick(e) {
  const b = e.target.closest('[data-hub]');
  if (!b) return false;
  switch (b.dataset.hub) {
    case 'review': review(b.dataset.key); break;
    case 'back': reset(); redraw(); break;
    case 'install': install(); break;
    case 'open': openAgent(b.dataset.id); break;
    default: return false;
  }
  return true;
}

/** Change of a checkbox or select; true when handled. */
export function onChange(e) {
  const c = e.target.closest('[data-hub-c]');
  if (!c) return false;
  if (c.dataset.hubC === 'confirm') H.confirm = c.checked;
  else if (c.dataset.hubC === 'tick') {
    const set = new Set(H.ticked);
    if (c.checked) set.add(c.dataset.tool); else set.delete(c.dataset.tool);
    H.ticked = HUB.defaultTicked(H.cur && H.cur.permissions).filter(x => set.has(x));
  } else return false;
  redraw();
  return true;
}
