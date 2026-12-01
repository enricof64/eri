// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Home, alarm clock and limits — a section INSIDE an agent's edit screen (docs/brain-assist/SPEC.md §425):
 *
 *   Home         «Open home»: the agent's own chat, where its unattended work and what waits for you land;
 *   Alarm clock  the agent's schedules (`/v1/schedules` with `agent_id`) in plain words: next three dates, pause,
 *                add, delete, and W4's «checked 14:02, nothing new» line when the schedule has checks;
 *   Limits       runs per day, tokens per month, money per month + the usage meter. They only stop work the agent
 *                starts on its own: a person's message always runs, a turn is never cut (server-side rule).
 *
 * Registered through js/chat/studio-panels.js (`registerSection`). Which blocks show comes from the catalogue
 * flags (`home_channel`, `roster`, `caps`), never from probing a route. No input here has a `name`, so the agent
 * form never picks them up, and Enter inside them never saves the agent. Every server string is escaped.
 * Pure part: roster.js.
 */
import { t, d as fmtIn } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import { assist as rawAssist } from './client.js';
import * as RX from './roster.js';

const enc = encodeURIComponent;
const F = { home: false, alarm: false, limits: false, enforced: false, any: false };
let transport = rawAssist;
let errorText = e => String((e && e.message) || e);
let open = () => {};
const assist = (path, opts) => transport(path, opts);

function configure(c) {
  if (c.assist) transport = c.assist;
  if (c.errorText) errorText = c.errorText;
  if (c.openConversation) open = c.openConversation;
}

function setCaps(caps) { Object.assign(F, RX.sectionFlags(caps)); }
const visible = () => F.any;

const day = v => { try { return fmtIn(new Date(v * 1000), { dateStyle: 'short', timeStyle: 'short' }); } catch { return ''; } };
const clock = v => { try { return fmtIn(new Date(v * 1000), { timeStyle: 'short' }); } catch { return ''; } };

function html(agent, editable) {
  let out = `<fieldset class="st-card st-home"${editable ? '' : ' disabled'}><legend>${escHtml(t('tab.chat.alarm.title'))}</legend>`;
  if (F.home) {
    out += `<h4>${escHtml(t('tab.chat.alarm.home.title'))}</h4>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.alarm.home.hint'))}</p>
      <div class="st-row"><button type="button" class="btn" data-al="home">${escHtml(t('tab.chat.alarm.home.open'))}</button></div>`;
  }
  if (F.alarm) out += `<h4>${escHtml(t('tab.chat.alarm.clock.title'))}</h4><p class="chat-auto-dim">${escHtml(t('tab.chat.alarm.clock.hint'))}</p>
      <div data-al-clock><p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p></div>`;
  if (F.limits) out += limitsHtml(agent);
  return out + '</fieldset>';
}

function limitsHtml(agent) {
  const v = RX.capsForm(agent);
  const num = (key, mode) => `<label class="chat-field"><span>${escHtml(t(`tab.chat.alarm.caps.${key}`))}</span>
      <input data-al-cap="${escHtml(key)}" inputmode="${escHtml(mode)}" maxlength="12" value="${escHtml(String(v[key]))}"></label>`;
  return `<h4>${escHtml(t('tab.chat.alarm.caps.title'))}</h4>
    <p class="chat-auto-dim">${escHtml(t('tab.chat.alarm.caps.hint'))}</p>
    ` + (F.enforced ? '' : `<p class="chat-auto-note" data-tone="warn">${escHtml(t('tab.chat.alarm.caps.not_enforced'))}</p>`) + `
    <div class="st-row st-row--wrap">${String(num('daily_runs', 'numeric'))}${String(num('monthly_tokens', 'numeric'))}</div>
    <small class="chat-auto-dim">${escHtml(t('tab.chat.alarm.caps.empty_hint'))}</small>
    ` + (RX.moneyCap(agent) !== null ? `<small class="chat-auto-dim" data-al-money>${escHtml(t('tab.chat.alarm.caps.money_note', { amount: String(RX.moneyCap(agent)) }))}</small>` : '') + `
    <div data-al-usage></div>
    <div class="st-row"><button type="button" class="btn" data-al="save-caps">${escHtml(t('tab.chat.alarm.caps.save'))}</button></div>`;
}

function usageHtml(u) {
  const rows = RX.meters(u).filter(m => m.cap || m.used > 0);
  if (!rows.length) return '';
  return rows.map(m => {
    const used = m.kind === 'tokens' ? RX.compact(m.used) : String(m.used);
    const text = m.cap ? t(`tab.chat.roster.usage.${m.kind}`, { used, cap: m.kind === 'tokens' ? RX.compact(m.cap) : String(m.cap) })
      : t(`tab.chat.roster.usage.${m.kind}_nocap`, { used });
    const bar = m.pct === null ? '' : `<span class="rs-meter" data-tone="${escHtml(RX.meterTone(u))}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Number(m.pct)}"><span style="width:${Number(m.pct)}%"></span></span>`;
    return `<div class="rs-use"><small class="chat-auto-dim">${escHtml(text)}</small>${bar ? bar : ''}</div>`;
  }).join('') + (u && u.blocked ? `<p class="chat-auto-note" data-tone="err">${escHtml(t('tab.chat.roster.usage.blocked'))}</p>` : '');
}

function scheduleHtml(s, nexts) {
  const p = RX.presetOf(s.schedule);
  const label = t(`tab.chat.alarm.clock.presets.${p.id}`) + (p.time ? ` · ${p.time}` : '');
  const checked = RX.checkedLine(s);
  const next = !s.enabled ? t('tab.chat.alarm.clock.paused') : nexts && nexts.length
    ? t('tab.chat.alarm.clock.next_three', { when: nexts.map(day).join(' · ') }) : s.next_run ? t('tab.chat.alarm.clock.next', { when: day(s.next_run) }) : t('tab.chat.alarm.clock.none_next');
  return `<div class="st-prop al-sched" data-sid="${escHtml(s.id)}">
      <div><strong>${escHtml(s.name)}</strong> <small class="chat-auto-dim">${escHtml(label)}</small></div>
      <small class="chat-auto-dim">${escHtml(next)}</small>
      ` + (checked ? `<small class="chat-auto-dim">${escHtml(t(checked.key, { time: clock(checked.at) }))}</small>` : '') + `
      <div class="st-row">
        <button type="button" class="btn" data-al="toggle" data-sid="${escHtml(s.id)}" data-on="${s.enabled ? '0' : '1'}">${escHtml(t(s.enabled ? 'tab.chat.alarm.clock.pause' : 'tab.chat.alarm.clock.resume'))}</button>
        <button type="button" class="btn btn--danger" data-al="delete" data-sid="${escHtml(s.id)}">${escHtml(t('tab.chat.alarm.clock.delete'))}</button>
      </div></div>`;
}

function addFormHtml(agent) {
  const opts = RX.PRESETS.map(id => `<option value="${escHtml(id)}">${escHtml(t(`tab.chat.alarm.clock.presets.${id}`))}</option>`).join('');
  return `<details class="al-add"><summary>${escHtml(t('tab.chat.alarm.clock.add'))}</summary>
      <label class="chat-field"><span>${escHtml(t('tab.chat.alarm.clock.name'))}</span><input data-al-f="name" maxlength="80" value="${escHtml(agent.name || '')}"></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.alarm.clock.prompt'))}</span><textarea data-al-f="prompt" rows="3" maxlength="4000"></textarea></label>
      <div class="st-row st-row--wrap">
        <label class="chat-field"><span>${escHtml(t('tab.chat.alarm.clock.preset'))}</span><select data-al-f="preset">${String(opts)}</select></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.alarm.clock.time'))}</span><input data-al-f="time" type="time" value="08:00"></label>
      </div>
      <div class="st-row"><button type="button" class="btn btn--primary" data-al="add">${escHtml(t('tab.chat.alarm.clock.save'))}</button></div>
    </details>`;
}

/** Wires one section element: fetches the agent's schedules and its usage, and handles its own clicks. */
function mount(el, agent, editable) {
  const q = sel => el.querySelector(sel);
  const fail = e => toast(errorText(e));

  async function previews(s) {
    if (!s.enabled) return null;
    try { return (await assist('/v1/schedules/preview', { body: { schedule: s.schedule, count: 3 } })).next_runs || null; } catch (_) { return null; }
  }

  async function loadClock() {
    const box = q('[data-al-clock]');
    if (!box) return;
    let list = [];
    try { list = RX.ownSchedules((await assist('/v1/schedules')).schedules, agent.id); } catch (e) { fail(e); }
    const nexts = await Promise.all(list.map(previews));
    if (!el.isConnected) return;
    const off = agent.autonomy === 'off' ? `<p class="chat-auto-note" data-tone="warn">${escHtml(t('tab.chat.alarm.clock.autonomy_off'))}</p>` : '';
    box.innerHTML = off + (list.length ? list.map((s, i) => scheduleHtml(s, nexts[i])).join('') : `<p class="chat-auto-empty">${escHtml(t('tab.chat.alarm.clock.empty'))}</p>`)
      + (editable ? addFormHtml(agent) : '');
  }

  async function loadUsage() {
    const box = q('[data-al-usage]');
    if (!box || !F.alarm && !F.home) return;
    try {
      const row = ((await assist('/v1/agents/roster')).agents || []).find(r => r.id === agent.id);
      if (row && el.isConnected) box.innerHTML = usageHtml(row.usage);
    } catch (_) { /* the roster flag may be off: the meter is simply not shown */ }
  }

  async function add() {
    const f = k => (q(`[data-al-f="${k}"]`) || {}).value;
    const r = RX.newScheduleBody({ agentId: agent.id, name: f('name'), prompt: f('prompt'), preset: f('preset'), time: f('time') });
    if (r.error) { toast(t(`tab.chat.alarm.clock.err.${r.error}`)); return; }
    try { await assist('/v1/schedules', { body: r.body }); toast(t('tab.chat.alarm.clock.saved')); } catch (e) { fail(e); return; }
    loadClock();
  }

  async function saveCaps() {
    const f = {};
    el.querySelectorAll('[data-al-cap]').forEach(i => { f[i.dataset.alCap] = i.value; });
    const r = RX.capsBody(f);
    if (r.error) { toast(t(`tab.chat.alarm.caps.err.${r.error}`)); return; }
    try {
      const a = await assist(`/v1/agents/${enc(agent.id)}`, { method: 'PATCH', body: { caps: r.caps } });
      agent.caps = a.caps;
      toast(t('tab.chat.alarm.caps.saved'));
    } catch (e) {
      const k = RX.capsErrorKey(e);
      toast(k ? t(`tab.chat.alarm.caps.err.${k}`) : errorText(e));
    }
    loadUsage();
  }

  el.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.tagName !== 'TEXTAREA' && e.target.tagName !== 'BUTTON' && e.target.tagName !== 'SUMMARY') e.preventDefault();   // never saves the agent
  });
  el.addEventListener('click', async e => {
    const b = e.target.closest('[data-al]');
    if (!b) return;
    e.stopPropagation();
    switch (b.dataset.al) {
      case 'home':
        try { const h = await assist(`/v1/agents/${enc(agent.id)}/home`, { method: 'POST' }); if (h.conversation_id) open(h.conversation_id); } catch (err) { toast(t('tab.chat.roster.home_err', { error: errorText(err) })); }
        break;
      case 'toggle':
        try { await assist(`/v1/schedules/${enc(b.dataset.sid)}`, { method: 'PATCH', body: { enabled: b.dataset.on === '1' } }); } catch (err) { fail(err); }
        loadClock();
        break;
      case 'delete':
        if (!confirm(t('tab.chat.alarm.clock.confirm_delete'))) break;
        try { await assist(`/v1/schedules/${enc(b.dataset.sid)}`, { method: 'DELETE' }); toast(t('tab.chat.alarm.clock.deleted')); } catch (err) { fail(err); }
        loadClock();
        break;
      case 'add': add(); break;
      case 'save-caps': saveCaps(); break;
      default: break;
    }
  });
  if (F.alarm) loadClock();
  loadUsage();
}

export const section = { id: 'home', visible, configure, setCaps, html, mount };
