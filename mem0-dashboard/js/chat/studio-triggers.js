// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Agent Studio, «Triggers» panel (SPEC §426/§428): what wakes an agent besides its alarm clock. For one agent the
 * person sees its triggers (webhook, event, e-mail), makes one, sees its secret ONCE with a Copy button, rotates it
 * (the old one keeps working for 10 minutes), switches a trigger on or off, deletes it, and sees when it last fired,
 * how often the server refused something, and whether the install is in SHADOW (recorded, nothing runs) or live.
 *
 * The tab exists only when the catalogue says `autonomy.triggers` (shadow | on); with the flag off the Studio is
 * exactly as before and no route is called. The secret lives in memory for this screen only: never in storage,
 * never in a URL, gone when the panel is left or dismissed. Every server string is escaped. A hook is created
 * DISABLED: the person turns it on. Pure part: studio-triggers-model.js (tests/studio-triggers.test.mjs).
 *
 * Mounted through js/chat/studio-panels.js (`registerPanel`).
 */
import { t, d as fmtIn } from '../i18n.js';
import { assist as rawAssist } from './client.js';
import { escHtml, toast } from '../ui.js';
import * as M from './studio-triggers-model.js';

const enc = encodeURIComponent;
const S = { mode: '', mail: false, agents: null, open: null, view: null, secret: null, busy: false };
let transport = rawAssist;
let redraw = () => {};
let errText = e => String((e && e.message) || e);
const assist = (path, opts) => transport(path, opts);

function configure(c) {
  if (c.assist) transport = c.assist;
  if (c.render) redraw = c.render;
  if (c.errorText) errText = c.errorText;
}

/** The flag is the server's (catalogue `autonomy.triggers`); a panel never probes its own route. */
async function setCaps(caps) { S.mode = M.modeOf(caps); S.mail = M.mailOf(caps); }
const visible = () => S.mode !== '';
function reset() { S.agents = null; S.open = null; S.view = null; S.secret = null; }

/** A refusal in the person's words when the server's code is one we know, else the server's own text. */
function say(err) {
  const k = M.errorKey(err);
  return k ? t(`tab.chat.triggers.err.${k}`) : errText(err);
}

async function load() {
  if (!S.mode) { S.agents = []; redraw(); return; }
  try { S.agents = M.editableAgents((await assist('/v1/agents')).results); } catch (e) { S.agents = []; toast(errText(e)); }
  redraw();
}

async function loadHooks() {
  S.view = null;
  try { S.view = M.panelState(await assist(`/v1/agents/${enc(S.open)}/hooks`)); } catch (e) {
    S.view = { available: false, hooks: [], counters: [], error: say(e) };
  }
  redraw();
}

const when = v => { try { return fmtIn(new Date(v * 1000), { dateStyle: 'short', timeStyle: 'short' }); } catch { return ''; } };

function hookHtml(h) {
  const mode = S.view && S.view.mode;
  const lines = [
    h.lastFired ? t('tab.chat.triggers.last_fired', { when: when(h.lastFired) }) : t('tab.chat.triggers.never_fired'),
    t('tab.chat.triggers.rate', { n: String(h.rate) }),
    h.fields.length ? t('tab.chat.triggers.fields_line', { list: h.fields.join(', ') }) : '',
    h.allow.length ? t(h.kind === 'mail' ? 'tab.chat.triggers.allow_mail' : 'tab.chat.triggers.allow_event', { list: h.allow.join(', ') }) : '',
  ].filter(Boolean);
  const whereHtml = h.kind === 'webhook' && h.path
    ? `<p class="chat-auto-dim">${escHtml(t('tab.chat.triggers.url'))} <code>${escHtml(h.path)}</code><br>
        <small>${escHtml(t('tab.chat.triggers.url_hint'))}</small></p>`
    : h.kind === 'mail' && h.address ? `<p class="chat-auto-dim">${escHtml(t('tab.chat.triggers.address'))} <code>${escHtml(h.address)}</code></p>` : '';
  const rotatingHtml = h.rotating ? `<p class="chat-auto-note" data-tone="warn">${escHtml(t('tab.chat.triggers.rotating', { min: String(M.GRACE_FALLBACK_S / 60) }))}</p>` : '';
  const linesHtml = lines.map(l => `<small class="rs-line">${escHtml(l)}</small>`).join('');
  const state = h.enabled ? (mode === 'on' ? 'live' : 'shadow') : 'off';
  return `<section class="st-card tg-hook" data-focus="${escHtml(h.id)}">
      <div class="rs-head"><strong>${escHtml(h.name || t(`tab.chat.triggers.kind.${h.kind}`))}</strong>
        <span class="chat-auto-badge" data-tone="${escHtml(state === 'live' ? 'ok' : state === 'shadow' ? 'warn' : 'idle')}">${escHtml(t(`tab.chat.triggers.state.${state}`))}</span>
        <small class="chat-auto-dim">${escHtml(t(`tab.chat.triggers.kind.${h.kind}`))}</small></div>
      ${whereHtml}${rotatingHtml}
      ${linesHtml}
      <div class="st-row st-row--wrap">
        <button type="button" class="btn" data-tg="toggle" data-id="${escHtml(h.id)}" data-on="${escHtml(h.enabled ? '0' : '1')}">${escHtml(t(h.enabled ? 'tab.chat.triggers.disable' : 'tab.chat.triggers.enable'))}</button>
        ${h.kind === 'webhook' ? `<button type="button" class="btn" data-tg="rotate" data-id="${escHtml(h.id)}">${escHtml(t('tab.chat.triggers.rotate'))}</button>` : ''}
        <button type="button" class="btn" data-tg="delete" data-id="${escHtml(h.id)}">${escHtml(t('tab.chat.triggers.delete'))}</button>
      </div></section>`;
}

function secretHtml() {
  const s = S.secret;
  if (!s) return '';
  return `<section class="st-card tg-secret" role="alert">
      <p><strong>${escHtml(t(s.rotated ? 'tab.chat.triggers.secret_new' : 'tab.chat.triggers.secret_title'))}</strong></p>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.triggers.secret_once'))}</p>
      <p><code data-tg-secret>${escHtml(s.secret)}</code></p>
      ${s.rotated ? `<p class="chat-auto-note" data-tone="warn">${escHtml(t('tab.chat.triggers.secret_grace', { min: String(s.graceMinutes) }))}</p>` : ''}
      <div class="st-row"><button type="button" class="btn btn--primary" data-tg="copy">${escHtml(t('common.copy'))}</button>
        <button type="button" class="btn" data-tg="dismiss">${escHtml(t('tab.chat.triggers.secret_done'))}</button></div></section>`;
}

function formHtml(v) {
  const opt = k => `<option value="${escHtml(k)}">${escHtml(t(`tab.chat.triggers.kind.${k}`))}</option>`;
  const optsHtml = M.KINDS.filter(k => k !== 'mail' || v.mail).map(opt).join('');
  return `<fieldset class="st-card" data-tg-form><legend>${escHtml(t('tab.chat.triggers.new'))}</legend>
      <label class="chat-field"><span>${escHtml(t('tab.chat.triggers.f_kind'))}</span>
        <select data-tg-f="kind">${optsHtml}</select></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.triggers.f_name'))}</span><input data-tg-f="name" maxlength="80"></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.triggers.f_fields'))}</span><input data-tg-f="fields" maxlength="400" placeholder="title, url">
        <small class="chat-auto-dim">${escHtml(t('tab.chat.triggers.f_fields_hint'))}</small></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.triggers.f_allow'))}</span><input data-tg-f="allow" maxlength="400">
        <small class="chat-auto-dim">${escHtml(t('tab.chat.triggers.f_allow_hint'))}</small></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.triggers.f_rate'))}</span><input data-tg-f="rate" inputmode="numeric" maxlength="2" value="6"></label>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.triggers.created_off'))}</p>
      <div class="st-row"><button type="button" class="btn btn--primary" data-tg="create">${escHtml(t('tab.chat.triggers.create'))}</button></div></fieldset>`;
}

function agentHtml() {
  const v = S.view;
  if (v === null) { loadHooks(); return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; }
  if (!v.available) return `<p class="chat-auto-empty">${escHtml(v.error || t('tab.chat.triggers.off'))}</p>`;
  const countersHtml = v.counters.length
    ? `<details><summary>${escHtml(t('tab.chat.triggers.counters', { n: String(v.counters.reduce((a, c) => a + c.n, 0)) }))}</summary><ul>`
      + v.counters.map(c => `<li>${escHtml(t(`tab.chat.triggers.reason.${c.reason}`, null, c.reason))}: ${escHtml(String(c.n))}</li>`).join('') + '</ul></details>' : '';
  const hooksHtml = v.hooks.length ? v.hooks.map(hookHtml).join('')
    : `<p class="chat-auto-empty">${escHtml(t('tab.chat.triggers.none'))}</p>`;
  return `<p class="chat-auto-note" data-tone="${escHtml(v.mode === 'on' ? 'ok' : 'warn')}" role="status">${escHtml(t(`tab.chat.triggers.mode.${v.mode}`))}</p>
    ${secretHtml()}
    ${hooksHtml}
    ${countersHtml}${formHtml(v)}`;
}

function html() {
  if (S.agents === null) { load(); return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; }
  if (!S.agents.length) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.triggers.no_agents'))}</p>`;
  const picksHtml = S.agents.map(a => `<button type="button" class="btn${String(S.open === a.id ? ' btn--primary' : '')}" data-tg="open" data-id="${escHtml(a.id)}">${escHtml(`${a.emoji || ''} ${a.name}`.trim())}</button>`).join(' ');
  return `<p class="chat-auto-dim st-lead">${escHtml(t('tab.chat.triggers.lead'))}</p>
    <div class="st-row st-row--wrap">${picksHtml}</div>${S.open ? `<div data-tg-box>${agentHtml()}</div>` : ''}`;
}

const field = k => (typeof document !== 'undefined' && document.querySelector(`[data-tg-f="${k}"]`)) || { value: '' };

async function act(fn, okKey) {
  if (S.busy) return;
  S.busy = true;
  try { await fn(); if (okKey) toast(t(okKey)); } catch (e) { toast(say(e)); } finally { S.busy = false; }
  await loadHooks();
}

async function copySecret() {
  if (!S.secret) return;
  try { await navigator.clipboard.writeText(S.secret.secret); toast(t('common.copied')); } catch { toast(t('tab.chat.triggers.copy_failed')); }
}

function onClick(e) {
  const b = e.target.closest && e.target.closest('[data-tg]');
  if (!b) return false;
  const id = b.dataset.id;
  const open = enc(S.open || '');
  switch (b.dataset.tg) {
    case 'open': S.open = id; S.view = null; S.secret = null; redraw(); break;
    case 'copy': copySecret(); break;
    case 'dismiss': S.secret = null; redraw(); break;
    case 'toggle': act(() => assist(`/v1/agents/${open}/hooks/${enc(id)}`, { method: 'PATCH', body: { enabled: b.dataset.on === '1' } }),
      b.dataset.on === '1' ? 'tab.chat.triggers.enabled' : 'tab.chat.triggers.disabled'); break;
    case 'rotate':
      if (typeof confirm === 'function' && !confirm(t('tab.chat.triggers.rotate_confirm'))) break;
      act(async () => { S.secret = M.secretNotice(await assist(`/v1/agents/${open}/hooks/${enc(id)}/rotate`, { method: 'POST' }), true); }); break;
    case 'delete':
      if (typeof confirm === 'function' && !confirm(t('tab.chat.triggers.delete_confirm'))) break;
      act(() => assist(`/v1/agents/${open}/hooks/${enc(id)}`, { method: 'DELETE' }), 'tab.chat.triggers.deleted'); break;
    case 'create': {
      const r = M.createBody({ kind: field('kind').value, name: field('name').value, fields: field('fields').value,
        allow: field('allow').value, rate: field('rate').value }, { mail: S.mail });
      if (r.error) { toast(t(`tab.chat.triggers.invalid.${r.error}`)); break; }
      act(async () => { S.secret = M.secretNotice(await assist(`/v1/agents/${open}/hooks`, { body: r.body }), false); }); break;
    }
    default: return false;
  }
  return true;
}

export const panel = { id: 'triggers', labelKey: 'tab.chat.triggers.tab', visible, configure, setCaps, load, reset, html, onClick };
