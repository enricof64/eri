// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Booking (SPEC 952.10): the owner's view of the public booking link, opened from Calendar → Booking.
 * API: /assist/v1/booking/* (brain-assist, the signed-in person's identity). Pure helpers: booking-model.js.
 *
 * A panel on top of the Calendar tab (`open(host)`): profile, hours, types (with invites), requests, upcoming, holds.
 * Nothing is written without the person pressing a button; a type is `manual` unless they choose `auto`.
 */
import { assist } from '../chat/client.js';
import { escHtml, toast, spinner } from '../ui.js';
import { t } from '../i18n.js';
import { state } from '../app.js';
import * as M from './booking-model.js';

let box;           // the panel
let host;          // the calendar tab's container (its grid is hidden while the panel is open)
let data = { profile: null, options: null, schedules: [], types: [], bookings: [], holds: [], invites: [] };

const dayName = d => t(`booking.day.${d}`);
const errText = e => (e?.message || t('booking.error'));

export async function open(h) {
  host = h;
  for (const c of [...host.children]) c.hidden = true;
  box = document.createElement('section');
  box.className = 'bk-panel';
  box.setAttribute('aria-label', t('booking.title'));
  host.appendChild(box);
  box.addEventListener('click', onClick);
  box.addEventListener('submit', onSubmit);
  box.innerHTML = spinner();
  await reload();
}

function close() {
  box?.remove();
  for (const c of [...host.children]) c.hidden = false;
}

async function reload() {
  try {
    const [p, o, s, ty, b, hd, iv] = await Promise.all([
      assist('/v1/booking/profile'), assist('/v1/booking/options'), assist('/v1/booking/schedules'), assist('/v1/booking/types'),
      assist('/v1/booking/bookings?status=upcoming'), assist('/v1/booking/holds'), assist('/v1/booking/invites')]);
    data = { profile: p.profile, options: o, schedules: s.schedules, types: ty.types, bookings: b.bookings, holds: hd.holds, invites: iv.invites };
  } catch (e) {
    box.innerHTML = `<div class="empty">${escHtml(errText(e))}</div>`;
    return;
  }
  render();
}

const optHtml = (v, label, sel) => `<option value="${escHtml(v)}"${sel ? ' selected' : ''}>${escHtml(label)}</option>`;

function render() {
  const { profile, options } = data;
  const head = `<header class="bk-head"><button type="button" class="btn ghost" data-action="close">← ${escHtml(t('booking.back'))}</button>
    <h2>${escHtml(t('booking.title'))}</h2></header>
    <p class="hint">${escHtml(t('booking.intro'))}</p>`;
  if (!options.public_base_url) {
    box.innerHTML = head + `<div class="empty">${escHtml(t('booking.not_published'))}</div>`;
    return;
  }
  box.innerHTML = head + profileHtml() + (profile ? hoursHtml() + typesHtml() + requestsHtml() + upcomingHtml() + holdsHtml() : '');
}

function profileHtml() {
  const p = data.profile;
  const cals = data.options.calendars.filter(c => c.writable !== false);
  const cur = p ? `${p.write_cal_owner || ''}|${p.write_cal_name}` : '';
  return `<form class="card bk-card" data-form="profile"><h3>${escHtml(t('booking.profile'))}</h3>
    <label>${escHtml(t('booking.handle'))}<input name="handle" required maxlength="32" value="${escHtml(p?.handle || '')}" pattern="[a-z0-9][a-z0-9-]{1,30}[a-z0-9]"></label>
    <label>${escHtml(t('booking.display_name'))}<input name="display_name" maxlength="80" value="${escHtml(p?.display_name || '')}"></label>
    <label>${escHtml(t('booking.write_calendar'))}<select name="write_calendar"><option value="">—</option>${cals.map(c =>
      optHtml(M.calKey(c), c.name + (c.owner && c.owner !== state.user ? ` (${c.owner})` : ''), M.calKey(c) === cur)).join('')}</select></label>
    <label class="check"><input type="checkbox" name="enabled"${p?.enabled ? ' checked' : ''}> ${escHtml(t('booking.enabled'))}</label>
    ${p?.url ? `<p class="bk-url"><code>${escHtml(p.url)}</code> <button type="button" class="btn ghost" data-copy="${escHtml(p.url)}">${escHtml(t('booking.copy'))}</button></p>` : ''}
    <button class="btn primary" type="submit">${escHtml(t('booking.save'))}</button></form>`;
}

function hoursHtml() {
  return `<div class="card bk-card"><h3>${escHtml(t('booking.hours'))}</h3>${data.schedules.map(s => {
    const txt = M.weeklyToText(s.weekly);
    return `<form data-form="schedule" data-id="${escHtml(s.id)}"><label>${escHtml(t('booking.schedule_name'))}<input name="name" value="${escHtml(s.name)}" maxlength="60"></label>
      <label>${escHtml(t('booking.tz'))}<input name="tz" value="${escHtml(s.tz)}" required></label>
      ${M.DAYS.map(d => `<label class="bk-day">${escHtml(dayName(d))}<input name="d_${escHtml(d)}" value="${escHtml(txt[d])}" placeholder="09:00-12:00, 14:00-17:00"></label>`).join('')}
      <button class="btn primary" type="submit">${escHtml(t('booking.save'))}</button></form>
      <h4>${escHtml(t('booking.overrides'))}</h4>
      <ul class="bk-list">${s.overrides.map(o => `<li>${escHtml(o.day)} · ${escHtml(t(`booking.override.${o.kind}`))} ${escHtml(M.formatWindows(o.windows) || t('booking.day_off'))}
        <button type="button" class="btn ghost" data-action="del-override" data-id="${escHtml(s.id)}" data-oday="${escHtml(o.day)}" data-kind="${escHtml(o.kind)}">${escHtml(t('booking.remove'))}</button></li>`).join('')}</ul>
      <form class="bk-inline" data-form="override" data-id="${escHtml(s.id)}"><input type="date" name="day" required>
        <select name="kind">${optHtml('replace', t('booking.override.replace'))}${optHtml('extra', t('booking.override.extra'))}</select>
        <input name="windows" placeholder="${escHtml(t('booking.windows_placeholder'))}"><button class="btn" type="submit">${escHtml(t('booking.add'))}</button></form>`;
  }).join('') || `<p>${escHtml(t('booking.no_schedule'))}</p><button class="btn primary" data-action="new-schedule">${escHtml(t('booking.create_hours'))}</button>`}</div>`;
}

function typesHtml() {
  return `<div class="card bk-card"><h3>${escHtml(t('booking.types'))}</h3><ul class="bk-list">${data.types.map(ty => `
    <li><strong>${escHtml(ty.title)}</strong> · ${escHtml(t('booking.minutes', { n: ty.duration_min }))} · ${escHtml(t(`booking.vis.${ty.visibility}`))} · ${escHtml(t(`booking.mode.${ty.confirm_mode}`))}${ty.active ? '' : ` · ${escHtml(t('booking.inactive'))}`}
      ${ty.sender_account ? `· ${escHtml(t('booking.mail_from', { box: ty.sender_account }))}` : ''}
      <div class="bk-actions">${ty.url ? `<button type="button" class="btn ghost" data-copy="${escHtml(ty.url)}">${escHtml(t('booking.copy'))}</button>` : ''}
        <button type="button" class="btn ghost" data-action="edit-type" data-id="${escHtml(ty.id)}">${escHtml(t('booking.edit'))}</button>
        <button type="button" class="btn ghost" data-action="invite" data-id="${escHtml(ty.id)}">${escHtml(t('booking.invite'))}</button>
        <button type="button" class="btn ghost" data-action="del-type" data-id="${escHtml(ty.id)}">${escHtml(t('booking.remove'))}</button></div></li>`).join('')}</ul>
    <button class="btn primary" data-action="edit-type" data-id="">${escHtml(t('booking.new_type'))}</button>
    <div id="bk-type-form"></div><div id="bk-invite-out" role="status"></div></div>`;
}

function typeFormHtml(ty) {
  const o = data.options;
  const cur = ty || { confirm_mode: 'manual', visibility: 'public', duration_min: 30, min_notice_min: 240, horizon_days: 30, step_min: 30, buffer_before: 0, buffer_after: 0, active: true, questions: [], title_mode: 'named' };
  const calOpts = (sel) => o.calendars.map(c => optHtml(M.calKey(c), c.name + (c.owner ? ` (${c.owner})` : ''), sel(c))).join('');
  const busySel = ty?.busy_calendars ? new Set(ty.busy_calendars.map(c => `${c.owner || ''}|${c.name}`)) : null;
  const num = (k, lo, hi) => `<label>${escHtml(t(`booking.f.${k}`))}<input type="number" name="${escHtml(k)}" min="${String(lo)}" max="${String(hi)}" value="${escHtml(cur[k] ?? '')}"></label>`;
  const numsHtml = [['duration_min', 5, 480], ['buffer_before', 0, 240], ['buffer_after', 0, 240], ['min_notice_min', 0, 86400],
    ['horizon_days', 1, 180], ['max_per_day', 1, 50]].map(([k, lo, hi]) => num(k, lo, hi)).join('');
  const schedHtml = data.schedules.map(sc => optHtml(sc.id, sc.name, sc.id === cur.schedule_id)).join('');
  const visHtml = optHtml('public', t('booking.vis.public'), cur.visibility === 'public') + optHtml('secret', t('booking.vis.secret'), cur.visibility === 'secret');
  const modeHtml = optHtml('manual', t('booking.mode.manual'), cur.confirm_mode !== 'auto') + optHtml('auto', t('booking.mode.auto'), cur.confirm_mode === 'auto');
  const writeHtml = calOpts(c => ty?.write_calendar && M.calKey(c) === M.calKey(ty.write_calendar));
  const busyHtml = calOpts(c => (busySel ? busySel.has(M.calKey(c)) : c.default_busy));
  return `<form class="bk-typeform" data-form="type" data-id="${escHtml(ty?.id || '')}">
    <label>${escHtml(t('booking.f.title'))}<input name="title" required maxlength="80" value="${escHtml(cur.title || '')}"></label>
    <label>${escHtml(t('booking.f.description'))}<textarea name="description" maxlength="1000">${escHtml(cur.description || '')}</textarea></label>
    ${numsHtml}
    <label>${escHtml(t('booking.f.location_text'))}<input name="location_text" maxlength="200" value="${escHtml(cur.location_text || '')}"></label>
    <label>${escHtml(t('booking.f.schedule'))}<select name="schedule_id">${schedHtml}</select></label>
    <label>${escHtml(t('booking.f.visibility'))}<select name="visibility">${visHtml}</select></label>
    <label>${escHtml(t('booking.f.confirm_mode'))}<select name="confirm_mode">${modeHtml}</select></label>
    <label>${escHtml(t('booking.f.write_calendar'))}<select name="write_calendar"><option value="">${escHtml(t('booking.same_as_profile'))}</option>${writeHtml}</select></label>
    <label>${escHtml(t('booking.f.busy_calendars'))}<select name="busy_calendars" multiple size="4">${busyHtml}</select></label>
    <label class="check"><input type="checkbox" name="include_shared"${cur.include_shared ? ' checked' : ''}> ${escHtml(t('booking.f.include_shared'))}</label>
    <label>${escHtml(t('booking.f.sender'))}<select name="sender_account"><option value="">${escHtml(t('booking.no_mail'))}</option>${o.mailboxes.map(m => optHtml(m.name, `${m.label} <${m.email}>`, m.name === cur.sender_account)).join('')}</select></label>
    <p class="hint">${escHtml(t('booking.mail_hint'))}</p>
    <label class="check"><input type="checkbox" name="generic_title"${cur.title_mode === 'generic' ? ' checked' : ''}> ${escHtml(t('booking.f.generic_title'))}</label>
    <label>${escHtml(t('booking.f.questions'))}<textarea name="questions" placeholder="${escHtml(t('booking.questions_placeholder'))}">${escHtml((cur.questions || []).map(q => (q.required ? '* ' : '') + q.label).join('\n'))}</textarea></label>
    <label class="check"><input type="checkbox" name="active"${cur.active ? ' checked' : ''}> ${escHtml(t('booking.f.active'))}</label>
    <button class="btn primary" type="submit">${escHtml(t('booking.save'))}</button> <button class="btn ghost" type="button" data-action="cancel-type">${escHtml(t('booking.cancel'))}</button></form>`;
}

const when = b => M.whenText(b.start_utc, data.schedules[0]?.tz || 'UTC');

function bookingRowHtml(b, actions) {
  return `<li class="bk-${escHtml(M.statusTone(b.status))}"><strong>${escHtml(b.type)}</strong> · ${escHtml(when(b))} · ${escHtml(t(`booking.status.${b.status}`))}
    <div>${escHtml(b.visitor_name || '')} ${b.visitor_email ? `&lt;${escHtml(b.visitor_email)}&gt;` : ''}${b.visitor_note ? ` — ${escHtml(b.visitor_note)}` : ''}</div>
    <div class="bk-actions">${actions.map(a => `<button type="button" class="btn ghost" data-action="${a}" data-id="${escHtml(b.id)}">${escHtml(t(`booking.${a}`))}</button>`).join('')}</div></li>`;
}

function requestsHtml() {
  const rows = data.bookings.filter(b => b.status === 'pending');
  return `<div class="card bk-card"><h3>${escHtml(t('booking.requests'))}</h3>${rows.length ? `<ul class="bk-list">${rows.map(b => bookingRowHtml(b, ['approve', 'decline'])).join('')}</ul>` : `<p>${escHtml(t('booking.none'))}</p>`}</div>`;
}

function upcomingHtml() {
  const rows = data.bookings.filter(b => b.status === 'confirmed');
  return `<div class="card bk-card"><h3>${escHtml(t('booking.upcoming'))}</h3>${rows.length ? `<ul class="bk-list">${rows.map(b => bookingRowHtml(b, ['cancel'])).join('')}</ul>` : `<p>${escHtml(t('booking.none'))}</p>`}
    <form class="bk-inline" data-form="forget"><input type="email" name="email" required placeholder="${escHtml(t('booking.forget_placeholder'))}"><button class="btn ghost" type="submit">${escHtml(t('booking.forget'))}</button></form></div>`;
}

function holdsHtml() {
  return `<div class="card bk-card"><h3>${escHtml(t('booking.holds'))}</h3><ul class="bk-list">${data.holds.map(h => `<li>${escHtml(M.whenText(h.start_utc, data.schedules[0]?.tz || 'UTC'))} → ${escHtml(M.whenText(h.end_utc, data.schedules[0]?.tz || 'UTC'))} ${escHtml(h.note || '')}
    <button type="button" class="btn ghost" data-action="del-hold" data-id="${escHtml(h.id)}">${escHtml(t('booking.remove'))}</button></li>`).join('')}</ul>
    <form class="bk-inline" data-form="hold"><input type="datetime-local" name="start" required><input type="datetime-local" name="end" required><input name="note" maxlength="80" placeholder="${escHtml(t('booking.note'))}"><button class="btn" type="submit">${escHtml(t('booking.block'))}</button></form></div>`;
}

// ── actions ──
async function run(fn, okMsg) {
  try {
    await fn();
    if (okMsg) toast(okMsg);
    await reload();
  } catch (e) {
    toast(errText(e));
  }
}

async function onClick(ev) {
  ev.stopPropagation();           // the calendar tab listens on the same container: its handlers are not ours
  const copy = ev.target.closest('[data-copy]');
  if (copy) {
    try { await navigator.clipboard.writeText(copy.dataset.copy); toast(t('booking.copied')); } catch { toast(copy.dataset.copy); }
    return;
  }
  const b = ev.target.closest('[data-action]');
  if (!b) return;
  const { action, id } = b.dataset;
  if (action === 'close') return close();
  if (action === 'edit-type') { box.querySelector('#bk-type-form').innerHTML = typeFormHtml(data.types.find(x => x.id === id)); return; }
  if (action === 'cancel-type') { box.querySelector('#bk-type-form').innerHTML = ''; return; }
  if (action === 'new-schedule') return run(() => assist('/v1/booking/schedules', { method: 'POST', body: {} }));
  if (action === 'del-type') { if (!confirm(t('booking.confirm_remove'))) return; return run(() => assist(`/v1/booking/types/${id}`, { method: 'DELETE' })); }
  if (action === 'del-override') return run(() => assist(`/v1/booking/schedules/${id}/overrides?day=${encodeURIComponent(b.dataset.oday)}&kind=${encodeURIComponent(b.dataset.kind)}`, { method: 'DELETE' }));
  if (action === 'del-hold') return run(() => assist(`/v1/booking/holds/${id}`, { method: 'DELETE' }));
  if (action === 'approve') return run(() => assist(`/v1/booking/bookings/${id}/approve`, { method: 'POST' }), t('booking.done'));
  if (action === 'decline') return run(() => assist(`/v1/booking/bookings/${id}/decline`, { method: 'POST', body: {} }), t('booking.done'));
  if (action === 'cancel') { if (!confirm(t('booking.confirm_cancel'))) return; return run(() => assist(`/v1/booking/bookings/${id}/cancel`, { method: 'POST', body: {} }), t('booking.done')); }
  if (action === 'invite') {
    try {
      const r = await assist(`/v1/booking/types/${id}/invites`, { method: 'POST', body: { label: '', days_valid: 7, max_uses: 1 } });
      box.querySelector('#bk-invite-out').innerHTML = `<p>${escHtml(t('booking.invite_made'))} <code>${escHtml(r.url)}</code> <button type="button" class="btn ghost" data-copy="${escHtml(r.url)}">${escHtml(t('booking.copy'))}</button></p>`;
    } catch (e) { toast(errText(e)); }
  }
}

async function onSubmit(ev) {
  const f = ev.target.closest('form[data-form]');
  if (!f) return;
  ev.preventDefault();
  const fd = new FormData(f);
  const kind = f.dataset.form;
  if (kind === 'profile') {
    const body = { handle: String(fd.get('handle')).trim().toLowerCase(), display_name: String(fd.get('display_name')).trim(), enabled: fd.get('enabled') === 'on' };
    const wc = String(fd.get('write_calendar') || '');
    if (wc) body.write_calendar = M.calFromKey(wc);
    return run(() => assist('/v1/booking/profile', { method: 'PUT', body }), t('booking.saved'));
  }
  if (kind === 'schedule') {
    const w = M.weeklyFromText(Object.fromEntries(M.DAYS.map(d => [d, fd.get(`d_${d}`)])));
    if (w.error) return toast(t('booking.bad_hours', { day: t(`booking.day.${w.error}`) }));
    return run(() => assist(`/v1/booking/schedules/${f.dataset.id}`, { method: 'PUT', body: { name: String(fd.get('name')), tz: String(fd.get('tz')).trim(), weekly: w.weekly } }), t('booking.saved'));
  }
  if (kind === 'override') {
    const w = M.parseWindows(fd.get('windows'));
    if (w === null) return toast(t('booking.bad_hours', { day: String(fd.get('day')) }));
    return run(() => assist(`/v1/booking/schedules/${f.dataset.id}/overrides`, { method: 'PUT', body: { day: String(fd.get('day')), kind: String(fd.get('kind')), windows: w } }));
  }
  if (kind === 'type') {
    const sel = [...f.querySelector('[name=busy_calendars]').selectedOptions].map(o => M.calFromKey(o.value));
    const qlines = String(fd.get('questions') || '').split('\n').map(s => s.trim()).filter(Boolean);
    const r = M.typeBody({
      title: fd.get('title'), description: fd.get('description'), duration_min: fd.get('duration_min'), buffer_before: fd.get('buffer_before'),
      buffer_after: fd.get('buffer_after'), min_notice_min: fd.get('min_notice_min'), horizon_days: fd.get('horizon_days'), max_per_day: fd.get('max_per_day'),
      location_text: fd.get('location_text'), schedule_id: fd.get('schedule_id'), visibility: fd.get('visibility'), confirm_mode: fd.get('confirm_mode'),
      include_shared: fd.get('include_shared') === 'on', sender_account: fd.get('sender_account'), active: fd.get('active') === 'on',
      title_mode: fd.get('generic_title') === 'on' ? 'generic' : 'named', write_calendar: fd.get('write_calendar') ? M.calFromKey(String(fd.get('write_calendar'))) : null,
      busy_calendars: sel, questions: qlines.map(l => ({ label: l.replace(/^\*\s*/, ''), required: l.startsWith('*') })),
    });
    if (r.error) return toast(t('booking.bad_field', { field: t(`booking.f.${r.error}`) }));
    const id = f.dataset.id;
    return run(() => (id ? assist(`/v1/booking/types/${id}`, { method: 'PATCH', body: r.body }) : assist('/v1/booking/types', { method: 'POST', body: r.body })), t('booking.saved'));
  }
  if (kind === 'hold') {
    const iso = v => new Date(String(v)).toISOString();
    return run(() => assist('/v1/booking/holds', { method: 'POST', body: { start: iso(fd.get('start')), end: iso(fd.get('end')), note: String(fd.get('note') || '') } }));
  }
  if (kind === 'forget') {
    return run(async () => { const r = await assist('/v1/booking/forget', { method: 'POST', body: { email: String(fd.get('email')) } }); toast(t('booking.forgotten', { n: r.erased })); });
  }
}
