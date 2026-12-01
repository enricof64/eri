// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Chat tab — the automation panels, as dialogs over the chat (the MCP / OpenAPI
 * tool servers moved to the Agent Studio's «Tool sources», js/chat/studio-ui.js):
 *
 *   «Scheduled tasks» prompts run on a schedule by an agent, results in a chat
 *                     of the «Scheduled tasks» project — SPEC §20,
 *                     REST /v1/schedules/…
 *   «ERI Agenda»      the morning brief: time, days, sections, phone work
 *                     calendar — SPEC §35, REST /v1/agenda/…
 *
 * Same transport and identity as the chat (js/chat/client.js): no token in the
 * browser. Every server string is escaped; secrets are write-only (a password
 * input that is never prefilled — the API never returns them anyway).
 * Pure logic lives in js/chat/automation.js.
 */
import { t, d as fmtIn } from '../i18n.js';
import { escHtml, toast, modal } from '../ui.js';
import { assist } from './client.js';
import {
  DAYS, KINDS, NOTIFY, specFromForm, formFromSpec, summary, statusTone,
} from './automation.js';
import { SECTIONS as AGENDA_SECTIONS, formFromPrefs, bodyFromForm, phoneStatus } from './agenda.js';

const enc = encodeURIComponent;
const dayName = d => t(`tab.chat.sched.day.${d}`);
// Dates in the dashboard's active language and, for schedules, in the
// server's schedule timezone (the panel says «times in <tz>»): a browser in
// another zone must not show 06:00 for an 08:00 task.
const when = (v, tz) => {
  if (!v) return '—';
  const opts = { dateStyle: 'short', timeStyle: 'short' };
  if (tz) opts.timeZone = tz;
  try { return fmtIn(new Date(typeof v === 'number' ? v * 1000 : v), opts); } catch { return fmtIn(v); }
};

function dialog(titleKey) {
  const bk = modal(`
    <div class="chat-auto">
      <div class="chat-auto-head">
        <h2 id="chat-auto-h">${escHtml(t(titleKey))}</h2>
        <button type="button" class="chat-icon" data-close aria-label="${escHtml(t('common.close'))}"
          title="${escHtml(t('common.close'))}">✕</button>
      </div>
      <div class="chat-auto-body"></div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-auto-h');
  bk.querySelector('.modal').classList.add('modal--wide');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  // Escape closes the dialog (focus stays inside it: forms, buttons).
  bk.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); bk.remove(); } });
  bk.querySelector('[data-close]').focus();
  return { bk, body: bk.querySelector('.chat-auto-body') };
}

function badge(text, tone) {
  return `<span class="chat-auto-badge" data-tone="${escHtml(tone || 'idle')}">${escHtml(text)}</span>`;
}

function note(text, tone) {
  return `<p class="chat-auto-note" data-tone="${escHtml(tone || 'warn')}">${escHtml(text)}</p>`;
}

// ═════════════════════════════════════════════════════════════════════════════
// Scheduled tasks
// ═════════════════════════════════════════════════════════════════════════════
export function openSchedulesPanel({ errorText, openConversation }) {
  const { bk, body } = dialog('tab.chat.sched.title');
  const st = { data: null, view: 'list', editing: null, runs: null, sched: null };
  const fail = e => toast(errorText(e));
  let previewTimer = null;

  async function load() {
    try { st.data = await assist('/v1/schedules'); } catch (e) { fail(e); st.data = { schedules: [] }; }
    render();
  }

  function render() {
    if (!bk.isConnected) return;
    if (st.view === 'form') return renderForm();
    if (st.view === 'runs') return renderRuns();
    const list = (st.data && st.data.schedules) || [];
    let html = '';
    if (st.data && st.data.timezone) html += `<p class="chat-auto-dim">${escHtml(t('tab.chat.sched.tz', { tz: st.data.timezone }))}</p>`;
    if (!list.length) html += `<p class="chat-auto-empty">${escHtml(t('tab.chat.sched.empty'))}</p>`;
    html += '<ul class="chat-auto-list">' + list.map(schedRow).join('') + '</ul>';
    html += `<div class="chat-form-actions">
      <button type="button" class="btn btn--primary" data-a="new">＋ ${escHtml(t('tab.chat.sched.new'))}</button></div>`;
    body.innerHTML = html;
  }

  function statusBadge(status) {
    if (!status) return '';
    return badge(t(`tab.chat.sched.status.${status}`), statusTone(status));
  }

  function schedRow(s) {
    const sm = summary(s.schedule, dayName);
    return `<li class="chat-auto-item">
      <div class="chat-auto-row"><strong>${escHtml(s.name)}</strong>` +
        (s.running ? badge(t('tab.chat.sched.status.running'), 'busy') : statusBadge(s.last_status)) +
        (s.agent_id && s.agent_id !== 'eri' ? badge(t('tab.chat.sched.agent_badge', { id: s.agent_id }), 'idle') : '') + `
      </div>
      <div class="chat-auto-dim">${escHtml(t(sm.key, sm.vars))}
        · ${escHtml(s.enabled ? t('tab.chat.sched.next', { when: when(s.next_run_local, s.timezone) }) : t('tab.chat.sched.paused'))}</div>
      <div class="chat-auto-prompt">${escHtml(s.prompt)}</div>
      ${s.last_error ? `<div class="chat-auto-err">${escHtml(s.last_error)}</div>` : ''}
      <div class="chat-form-actions chat-auto-actions">
        <label class="chat-check"><input type="checkbox" data-a="toggle" data-id="${escHtml(s.id)}"${s.enabled ? ' checked' : ''}>
          ${escHtml(t('tab.chat.mcp.enabled'))}</label>
        <button type="button" class="btn" data-a="run" data-id="${escHtml(s.id)}"${s.running ? ' disabled' : ''}>${escHtml(t('tab.chat.sched.run_now'))}</button>
        <button type="button" class="btn" data-a="runs" data-id="${escHtml(s.id)}">${escHtml(t('tab.chat.sched.history'))}</button>
        ${s.conversation_id ? `<button type="button" class="btn" data-a="open" data-conv="${escHtml(s.conversation_id)}">${escHtml(t('tab.chat.sched.open_chat'))}</button>` : ''}
        <button type="button" class="btn" data-a="edit" data-id="${escHtml(s.id)}">${escHtml(t('tab.chat.edit'))}</button>
        <button type="button" class="btn btn--danger" data-a="del" data-id="${escHtml(s.id)}">${escHtml(t('tab.chat.delete'))}</button>
      </div>
    </li>`;
  }

  function renderForm() {
    const s = st.editing || {};
    const f = formFromSpec(s.schedule);
    const limits = (st.data && st.data.limits) || {};
    const kinds = KINDS.map(k => `<option value="${escHtml(k)}"${f.kind === k ? ' selected' : ''}>${escHtml(t(`tab.chat.sched.kind.${k}`))}</option>`).join('');
    const days = DAYS.map(d => {
      const on = f.days.includes(d);
      return `<label class="chat-check"><input type="checkbox" name="days" value="${escHtml(d)}"${on ? ' checked' : ''}>
      ${escHtml(dayName(d))}</label>`;
    }).join('');
    const chosen = s.notify || 'always';
    const notify = NOTIFY.map(n => `<option value="${escHtml(n)}"${chosen === n ? ' selected' : ''}>${escHtml(t(`tab.chat.sched.notify.${n}`))}</option>`).join('');
    body.innerHTML = `
      <form class="chat-form" data-form="sched" autocomplete="off">
        <label class="chat-field"><span>${escHtml(t('tab.chat.sched.f.name'))}</span>
          <input name="name" maxlength="80" required value="${escHtml(s.name || '')}"></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.sched.f.prompt'))}</span>
          <textarea name="prompt" rows="4" maxlength="4000" required
            placeholder="${escHtml(t('tab.chat.sched.f.prompt_hint'))}">${escHtml(s.prompt || '')}</textarea></label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.sched.f.when'))}</span>
          <select name="kind">` + kinds + `</select></label>
        <div class="chat-auto-kind" data-kind="weekly"><div class="chat-auto-days">` + days + `</div></div>
        <div class="chat-auto-grid">
          <label class="chat-field chat-auto-kind" data-kind="daily weekly"><span>${escHtml(t('tab.chat.sched.f.time'))}</span>
            <input name="time" type="time" value="${escHtml(f.time)}"></label>
          <label class="chat-field chat-auto-kind" data-kind="hourly"><span>${escHtml(t('tab.chat.sched.f.every_hours'))}</span>
            <input name="every_hours" type="number" min="1" max="24" value="${escHtml(String(f.every_hours))}"></label>
          <label class="chat-field chat-auto-kind" data-kind="hourly"><span>${escHtml(t('tab.chat.sched.f.minute'))}</span>
            <input name="minute" type="number" min="0" max="59" value="${escHtml(String(f.minute))}"></label>
          <label class="chat-field chat-auto-kind" data-kind="cron"><span>${escHtml(t('tab.chat.sched.f.cron'))}</span>
            <input name="cron" class="chat-auto-mono" maxlength="120" value="${escHtml(f.cron)}"></label>
        </div>
        <p class="chat-auto-preview chat-auto-dim" aria-live="polite"></p>
        <div class="chat-auto-grid">
          <label class="chat-field"><span>${escHtml(t('tab.chat.sched.f.agent'))}</span>
            <input name="agent_id" maxlength="64" value="${escHtml(s.agent_id || 'eri')}"></label>
          <label class="chat-field"><span>${escHtml(t('tab.chat.sched.f.notify'))}</span>
            <select name="notify">` + notify + `</select></label>
          <label class="chat-field"><span>${escHtml(t('tab.chat.sched.f.runtime'))}</span>
            <input name="max_runtime_s" type="number" min="30" max="${escHtml(String(limits.max_runtime_s || 1800))}"
              value="${escHtml(String(s.max_runtime_s || limits.default_runtime_s || 300))}"></label>
        </div>
        <p class="chat-auto-dim">${escHtml(t('tab.chat.sched.readonly_note'))}</p>
        <div class="chat-form-actions">
          <button type="button" class="btn" data-a="back">${escHtml(t('common.cancel'))}</button>
          <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
        </div>
      </form>`;
    syncKind();
    preview();
    body.querySelector('input[name=name]').focus();
  }

  function formValues() {
    const form = body.querySelector('form');
    const f = new FormData(form);
    return {
      name: String(f.get('name') || '').trim(), prompt: String(f.get('prompt') || '').trim(),
      kind: f.get('kind'), time: f.get('time'), days: f.getAll('days'), every_hours: f.get('every_hours'),
      minute: f.get('minute'), cron: f.get('cron'), agent_id: String(f.get('agent_id') || '').trim(),
      notify: f.get('notify'), max_runtime_s: Number(f.get('max_runtime_s')) || null,
    };
  }

  function syncKind() {
    const kind = body.querySelector('select[name=kind]')?.value;
    body.querySelectorAll('.chat-auto-kind').forEach(el => {
      el.hidden = !el.dataset.kind.split(' ').includes(kind);
    });
  }

  function preview() {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(async () => {
      const out = body.querySelector('.chat-auto-preview');
      if (!out) return;
      const r = specFromForm(formValues());
      if (r.error) { out.textContent = t(`tab.chat.sched.err.${r.error}`); return; }
      try {
        const p = await assist('/v1/schedules/preview', { body: { schedule: r.spec, count: 3 } });
        out.textContent = t('tab.chat.sched.preview', { runs: (p.next_runs_local || []).map(x => when(x, p.timezone)).join(' · ') });
      } catch (e) { out.textContent = errorText(e); }
    }, 300);
  }

  async function renderRunsFor(id) {
    st.sched = ((st.data && st.data.schedules) || []).find(s => s.id === id) || null;
    st.view = 'runs';
    st.runs = null;
    render();
    try { st.runs = (await assist(`/v1/schedules/${enc(id)}/runs?limit=30`)).runs || []; } catch (e) { fail(e); st.runs = []; }
    render();
  }

  function renderRuns() {
    let html = `<div class="chat-auto-row">
      <button type="button" class="btn" data-a="back">← ${escHtml(t('tab.chat.mcp.back'))}</button>
      <strong>${escHtml((st.sched && st.sched.name) || '')}</strong></div>`;
    if (!st.runs) { body.innerHTML = html + `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; return; }
    if (!st.runs.length) html += `<p class="chat-auto-empty">${escHtml(t('tab.chat.sched.no_runs'))}</p>`;
    html += '<ul class="chat-auto-list">' + st.runs.map(r => `<li class="chat-auto-item">
      <div class="chat-auto-row">` + statusBadge(r.status) + `
        <span>${escHtml(when(r.started || r.created, st.sched && st.sched.timezone))}</span>
        <span class="chat-auto-dim">${escHtml(t(r.trigger === 'manual' ? 'tab.chat.sched.manual' : 'tab.chat.sched.scheduled'))}</span>
        <span class="chat-grow"></span>
        ${r.conversation_id ? `<button type="button" class="btn" data-a="open" data-conv="${escHtml(r.conversation_id)}">${escHtml(t('tab.chat.sched.open_chat'))}</button>` : ''}
      </div>
      ${r.error ? `<div class="chat-auto-err">${escHtml(r.error)}</div>` : ''}
      ${r.result ? `<div class="chat-auto-prompt">${escHtml(r.result)}</div>` : ''}
    </li>`).join('') + '</ul>';
    body.innerHTML = html;
  }

  body.addEventListener('click', async e => {
    const b = e.target.closest('[data-a]');
    if (!b || b.tagName === 'INPUT' || b.tagName === 'SELECT') return;
    const id = b.dataset.id;
    const find = () => ((st.data && st.data.schedules) || []).find(s => s.id === id);
    switch (b.dataset.a) {
      case 'new': st.editing = null; st.view = 'form'; render(); break;
      case 'edit': st.editing = find() || null; st.view = 'form'; render(); break;
      case 'back': st.view = 'list'; load(); break;
      case 'runs': renderRunsFor(id); break;
      case 'open': bk.remove(); openConversation(b.dataset.conv); break;
      case 'run':
        b.disabled = true;
        try { await assist(`/v1/schedules/${enc(id)}/run`, { body: {} }); toast(t('tab.chat.sched.started')); } catch (err) { fail(err); }
        load();
        break;
      case 'del': {
        const s = find();
        if (!s || !confirm(t('tab.chat.sched.delete_confirm', { name: s.name }))) return;
        try { await assist(`/v1/schedules/${enc(id)}`, { method: 'DELETE' }); } catch (err) { fail(err); }
        load();
        break;
      }
    }
  });

  body.addEventListener('change', async e => {
    const x = e.target;
    if (x.dataset && x.dataset.a === 'toggle') {
      try { await assist(`/v1/schedules/${enc(x.dataset.id)}`, { method: 'PATCH', body: { enabled: x.checked } }); } catch (err) { fail(err); }
      load();
      return;
    }
    if (x.closest('form[data-form="sched"]')) { if (x.name === 'kind') syncKind(); preview(); }
  });
  body.addEventListener('input', e => {
    if (e.target.closest('form[data-form="sched"]') && ['time', 'cron', 'every_hours', 'minute'].includes(e.target.name)) preview();
  });

  body.addEventListener('submit', async e => {
    e.preventDefault();
    const v = formValues();
    const r = specFromForm(v);
    if (r.error) { toast(t(`tab.chat.sched.err.${r.error}`)); return; }
    const payload = { name: v.name, prompt: v.prompt, schedule: r.spec, notify: v.notify,
                      agent_id: v.agent_id && v.agent_id !== 'eri' ? v.agent_id : null };
    if (v.max_runtime_s) payload.max_runtime_s = v.max_runtime_s;
    try {
      if (st.editing) await assist(`/v1/schedules/${enc(st.editing.id)}`, { method: 'PATCH', body: payload });
      else await assist('/v1/schedules', { body: payload });
      toast(t('tab.chat.sched.saved'));
      st.view = 'list';
      load();
    } catch (err) { fail(err); }
  });

  body.innerHTML = `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`;
  load();
}

// ═════════════════════════════════════════════════════════════════════════════
// ERI Agenda — the morning brief's preferences (SPEC brain-assist §35)
// ═════════════════════════════════════════════════════════════════════════════
export function openAgendaPanel({ errorText, openConversation }) {
  const { bk, body } = dialog('tab.chat.agenda.title');
  const st = { prefs: null, preview: null };
  const fail = e => toast(errorText(e));
  const clock = ts => { try { return fmtIn(new Date(ts * 1000), { timeStyle: 'short' }); } catch { return ''; } };

  async function load() {
    try { st.prefs = await assist('/v1/agenda/prefs'); } catch (e) { fail(e); st.prefs = null; }
    render();
  }

  function render() {
    if (!bk.isConnected) return;
    const p = st.prefs;
    if (!p) { body.innerHTML = note(t('tab.chat.agenda.unavailable')); return; }
    const f = formFromPrefs(p);
    const win = p.window || { from: '06:00', to: '11:00' };
    const days = DAYS.map(d => {
      const on = f.days.includes(d);
      return `<label class="chat-check"><input type="checkbox" name="days" value="${escHtml(d)}"${on ? ' checked' : ''}>
      ${escHtml(dayName(d))}</label>`;
    }).join('');
    const secs = AGENDA_SECTIONS.map(s => {
      const on = f.sections.includes(s);
      return `<label class="chat-check"><input type="checkbox" name="sections" value="${escHtml(s)}"${on ? ' checked' : ''}>
      ${escHtml(t(`tab.chat.agenda.sec.${s}`))}</label>`;
    }).join('');
    const ph = phoneStatus(p.phone, clock);
    const hours = String(Math.round((p.phone_ttl_s || 43200) / 3600));
    body.innerHTML = `
      <p class="chat-auto-dim">${escHtml(t('tab.chat.agenda.intro'))}</p>
      <form class="chat-form" data-form="agenda" autocomplete="off">
        <label class="chat-check"><input type="checkbox" name="enabled"${f.enabled ? ' checked' : ''}>
          ${escHtml(t('tab.chat.agenda.enabled'))}</label>
        <label class="chat-field"><span>${escHtml(t('tab.chat.agenda.time', { from: win.from, to: win.to }))}</span>
          <input name="time" type="time" min="${escHtml(win.from)}" max="${escHtml(win.to)}" value="${escHtml(f.time)}"></label>
        <div class="chat-auto-days" role="group" aria-label="${escHtml(t('tab.chat.agenda.days'))}">` + days + `</div>
        <p class="chat-auto-dim">${escHtml(t('tab.chat.agenda.sections'))}</p>
        <div class="chat-auto-days" role="group" aria-label="${escHtml(t('tab.chat.agenda.sections'))}">` + secs + `</div>
        <label class="chat-check"><input type="checkbox" name="phone_calendar"${f.phone_calendar ? ' checked' : ''}>
          ${escHtml(t('tab.chat.agenda.phone'))}</label>
        <p class="chat-auto-dim">${escHtml(t('tab.chat.agenda.phone_note', { hours }))}</p>
        <p class="chat-auto-dim">${escHtml(t(ph.key, ph.vars))}</p>
        <div class="chat-form-actions">
          ${p.conversation_id ? `<button type="button" class="btn" data-a="open" data-conv="${escHtml(p.conversation_id)}">${escHtml(t('tab.chat.agenda.open'))}</button>` : ''}
          <button type="button" class="btn" data-a="preview">${escHtml(t('tab.chat.agenda.preview'))}</button>
          <button type="button" class="btn" data-a="send">${escHtml(t('tab.chat.agenda.send'))}</button>
          <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
        </div>
      </form>
      <div class="chat-auto-prompt" aria-live="polite"${st.preview ? '' : ' hidden'}>${escHtml(st.preview || '')}</div>`;
  }

  function values() {
    const f = new FormData(body.querySelector('form'));
    return { enabled: f.get('enabled') === 'on', time: f.get('time'), days: f.getAll('days'),
      sections: f.getAll('sections'), phone_calendar: f.get('phone_calendar') === 'on' };
  }

  body.addEventListener('submit', async e => {
    e.preventDefault();
    const r = bodyFromForm(values(), st.prefs && st.prefs.window);
    if (r.error) { toast(t(`tab.chat.agenda.err.${r.error}`)); return; }
    try { st.prefs = await assist('/v1/agenda/prefs', { method: 'PUT', body: r.body }); toast(t('tab.chat.agenda.saved')); } catch (err) { fail(err); }
    render();
  });

  body.addEventListener('click', async e => {
    const b = e.target.closest('[data-a]');
    if (!b) return;
    switch (b.dataset.a) {
      case 'open': bk.remove(); openConversation(b.dataset.conv); break;
      case 'preview':
        b.disabled = true;
        try { st.preview = (await assist('/v1/agenda/brief', { body: { send: false } })).full || ''; } catch (err) { fail(err); }
        render();
        break;
      case 'send':
        b.disabled = true;
        try { await assist('/v1/agenda/brief', { body: { send: true } }); toast(t('tab.chat.agenda.sent')); } catch (err) { fail(err); }
        load();
        break;
    }
  });

  body.innerHTML = `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`;
  load();
}
