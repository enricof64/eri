// SPDX-License-Identifier: MPL-2.0
/**
 * The calendar's extra screens as pure HTML strings (the pattern of mail-app): `h` is `{t, d}`. Every value that came from a person,
 * a server or a mail goes through `escHtml`. tests/calendar-views.test.mjs draws them with the real catalogs.
 */
import { WEEKDAYS, FREQS, icsStart, parseCalDate } from './model.js';

export const escHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtDay = (h, iso, o = { weekday: 'long', day: 'numeric', month: 'long' }) => { const dt = parseCalDate(String(iso).slice(0, 10)); return dt ? h.d(dt, o) : ''; };
const fmtTime = (h, iso) => { const dt = parseCalDate(iso); return dt ? h.d(dt, { hour: '2-digit', minute: '2-digit' }) : ''; };
const btnHtml = (cls, act, label, extra = '') => `<button type="button" class="${cls}" data-action="${act}" ${extra}>${escHtml(label)}</button>`;

/** The agenda: days that have something, each a heading and a list. `v`: {groups, tone: name -> class, today} */
export function agendaHtml(h, v) {
  if (!v.groups.length) return `<div class="empty">${escHtml(h.t('tab.calendario.x_agenda_empty'))}</div>`;
  return `<div class="cal-agenda">${v.groups.map((g) => `<section class="cal-ag-day${g.day === v.today ? ' is-today' : ''}" aria-labelledby="ag-${escHtml(g.day)}">
    <h3 class="cal-ag-h" id="ag-${escHtml(g.day)}">${escHtml(fmtDay(h, g.day))}${g.day === v.today ? ` <span class="cal-ag-today">${escHtml(h.t('tab.calendario.today'))}</span>` : ''}</h3>
    <ul class="cal-ag-list">${g.items.map((e) => `<li><button type="button" class="cal-ag-ev ${escHtml(v.tone(e.calendar))}" data-action="edit" data-ev="${escHtml(JSON.stringify(e))}">
      <span class="cal-ag-time">${escHtml(e.all_day ? h.t('tab.calendario.all_day_short') : fmtTime(h, e.start))}</span>
      <span class="cal-ag-title">${escHtml(e.summary || h.t('tab.calendario.untitled'))}</span>
      <span class="cal-ag-meta">${escHtml([e.location, e.calendar].filter(Boolean).join(' · '))}</span></button></li>`).join('')}</ul></section>`).join('')}</div>`;
}

/** The calendars' chips, every calendar of the person. `items` from `legendItems`; a read-only one says why. */
export function legendHtml(h, items, tone) {
  return items.map((c) => `<button type="button" class="cal-chip ${escHtml(tone(c.name))}${c.on ? ' active' : ''}" data-cal="${escHtml(c.name)}" aria-pressed="${String(c.on)}">
    <i class="cal-legend-dot" aria-hidden="true"></i>${escHtml(c.name)}${c.derived ? ` <span class="cal-chip-note">${escHtml(h.t('tab.calendario.x_derived'))}</span>` : !c.writable ? ` <span class="cal-chip-note">${escHtml(h.t('tab.calendario.x_readonly'))}</span>` : ''}</button>`).join('');
}

/** The invitation inbox. `v`: {items: inboxView(), busy: id|null, error} */
export function inboxHtml(h, v) {
  const rows = v.items.map((i) => {
    const when = icsStart(i.start);
    const what = i.kind === 'cancel' ? h.t('tab.calendario.x_inbox_cancel') : h.t('tab.calendario.x_inbox_invite');
    const act = i.kind === 'cancel' ? h.t('tab.calendario.x_inbox_accept_cancel') : h.t('tab.calendario.x_inbox_accept');
    return `<li class="cal-in-item" data-inbox="${escHtml(i.id)}">
      <div class="cal-in-main"><span class="cal-chip-note">${escHtml(what)}</span> <strong class="cal-in-title">${escHtml(i.title || h.t('tab.calendario.untitled'))}</strong>
        <span class="cal-in-meta">${escHtml(when ? (when.length > 10 ? `${fmtDay(h, when, { dateStyle: 'medium' })} ${fmtTime(h, when)}` : fmtDay(h, when, { dateStyle: 'medium' })) : '')}</span></div>
      <div class="cal-in-from">${escHtml(h.t('tab.calendario.x_inbox_from', { sender: i.sender || '' }))}${i.organizer_is_sender === false ? ` <span class="cal-warn">${escHtml(h.t('tab.calendario.x_inbox_not_organizer'))}</span>` : ''}</div>
      <div class="cal-in-acts">${btnHtml('btn btn--primary btn--sm', 'inbox-accept', act, `data-id="${escHtml(i.id)}" ${v.busy === i.id ? 'disabled' : ''}`)}${btnHtml('btn btn--sm', 'inbox-dismiss', h.t('tab.calendario.x_inbox_dismiss'), `data-id="${escHtml(i.id)}" ${v.busy === i.id ? 'disabled' : ''}`)}</div></li>`;
  }).join('');
  return `<section class="cal-pane" id="cal-inbox" aria-labelledby="cal-inbox-h"><h3 class="cal-pane-h" id="cal-inbox-h">${escHtml(h.t('tab.calendario.x_inbox'))}</h3>
    <p class="cal-hint">${escHtml(h.t('tab.calendario.x_inbox_hint'))}</p>
    ${v.items.length ? `<ul class="cal-in-list">${rows}</ul>` : `<p class="cal-none">${escHtml(h.t('tab.calendario.x_inbox_empty'))}</p>`}
    ${v.error ? `<p class="cal-none" role="alert">${escHtml(v.error)}</p>` : ''}</section>`;
}

/** The tasks pane. `v`: {view: tasksView(), today} */
export function tasksHtml(h, v) {
  const row = (t) => `<li class="cal-tk"><button type="button" class="cal-tk-check" data-action="task-done" data-ref="${escHtml(t.ref)}" aria-label="${escHtml(h.t('tab.calendario.x_task_done', { title: t.title }))}"></button>
    <span class="cal-tk-title">${escHtml(t.title)}</span>${t.due ? ` <span class="cal-chip-note${t.overdue ? ' is-overdue' : ''}">${escHtml(t.overdue ? h.t('tab.calendario.x_task_overdue', { date: fmtDay(h, t.due, { dateStyle: 'medium' }) }) : fmtDay(h, t.due, { dateStyle: 'medium' }))}</span>` : ''}</li>`;
  const v2 = v.view;
  return `<section class="cal-pane" id="cal-tasks" aria-labelledby="cal-tasks-h"><h3 class="cal-pane-h" id="cal-tasks-h">${escHtml(h.t('tab.calendario.x_tasks'))}</h3>
    ${v2.dated.length || v2.undated.length ? `<ul class="cal-tk-list">${v2.dated.map(row).join('')}${v2.undated.map(row).join('')}</ul>` : `<p class="cal-none">${escHtml(h.t('tab.calendario.x_tasks_empty'))}</p>`}</section>`;
}

// ── the event editor's extra fields ──────────────────────────────────────────

/** Availability and repeat. `v`: {existing, transparent, allDay, freq, interval, days, until, count, rruleText} */
export function recurrenceHtml(h, v) {
  const opt = (val, label, cur) => `<option value="${val}"${val === cur ? ' selected' : ''}>${escHtml(label)}</option>`;
  const showAsHtml = `<label class="cal-fl">${escHtml(h.t('tab.calendario.x_show_as'))}
      <select id="ev-transp" ${v.existing ? 'disabled' : ''}>${opt('busy', h.t('tab.calendario.x_busy'), v.transparent ? 'free' : 'busy')}${opt('free', h.t('tab.calendario.x_free'), v.transparent ? 'free' : 'busy')}</select></label>`;
  // The service changes an event's dates, title, place and notes; availability and repeat are set when it is created.
  if (v.existing) return `<fieldset class="cal-fs"><legend>${escHtml(h.t('tab.calendario.x_when'))}</legend>${showAsHtml}<p class="cal-hint">${escHtml(h.t('tab.calendario.x_locked_hint'))}</p></fieldset>`;
  return `<fieldset class="cal-fs"><legend>${escHtml(h.t('tab.calendario.x_when'))}</legend>${showAsHtml}
    <label class="cal-fl">${escHtml(h.t('tab.calendario.x_repeat'))}
      <select id="ev-freq">${FREQS.map((f) => opt(f, h.t(`tab.calendario.x_freq_${f || 'none'}`), v.freq || '')).join('')}</select></label>
    <div class="cal-rep" id="ev-rep" ${v.freq ? '' : 'hidden'}>
      <label class="cal-fl">${escHtml(h.t('tab.calendario.x_every'))}<input id="ev-interval" type="number" min="1" max="99" value="${escHtml(v.interval || 1)}"></label>
      <div class="cal-days" id="ev-days" role="group" aria-label="${escHtml(h.t('tab.calendario.x_on_days'))}" ${v.freq === 'WEEKLY' ? '' : 'hidden'}>${WEEKDAYS.map((d) => `<label class="cal-day"><input type="checkbox" value="${d}" ${(v.days || []).includes(d) ? 'checked' : ''}><span>${escHtml(h.t(`tab.calendario.x_wd_${d}`))}</span></label>`).join('')}</div>
      <label class="cal-fl">${escHtml(h.t('tab.calendario.x_until'))}<input id="ev-until" type="date" value="${escHtml(v.until || '')}"></label>
      <label class="cal-fl">${escHtml(h.t('tab.calendario.x_count'))}<input id="ev-count" type="number" min="1" max="999" value="${escHtml(v.count || '')}"></label></div></fieldset>`;
}

/** The sentence under the guests box, said before saving. `s` from `inviteSummary`. The most careful wording wins: sending is loud. */
export function inviteStatusHtml(h, s) {
  const names = s.linked.map((n) => n.name || n).join(', ');
  if (s.mode === 'none') return `<p class="cal-invite is-quiet" role="status" data-mode="none">${escHtml(h.t('tab.calendario.x_inv_none'))}</p>`;
  if (s.mode === 'linked_only') return `<p class="cal-invite is-quiet" role="status" data-mode="linked_only">${escHtml(h.t('tab.calendario.x_inv_none'))} ${escHtml(h.t('tab.calendario.x_inv_linked_only', { names }))}</p>`;
  if (s.mode === 'removed') return `<p class="cal-invite is-sending" role="status" data-mode="removed"><strong>${escHtml(h.t('tab.calendario.x_inv_removed', { count: s.removed.length }))}</strong> ${escHtml(s.removed.join(', '))}</p>`;
  const key = s.mode === 'update' ? 'tab.calendario.x_inv_update' : 'tab.calendario.x_inv_send';
  return `<p class="cal-invite is-sending" role="status" data-mode="${s.mode}"><strong>${escHtml(h.t(key, { count: s.count }))}</strong> ${escHtml(s.send.join(', '))}${names ? ` ${escHtml(h.t('tab.calendario.x_inv_linked_also', { names }))}` : ''}</p>`;
}

/** Guests and linked people. `v`: {guests: text, linked: [{id,name}], people: [{id,name}], summary, bad: [..]} */
export function peopleFieldsHtml(h, v) {
  const free = v.people.filter((p) => !v.linked.some((l) => Number(l.id) === Number(p.id)));
  return `<fieldset class="cal-fs"><legend>${escHtml(h.t('tab.calendario.x_people'))}</legend>
    <label class="cal-fl">${escHtml(h.t('tab.calendario.x_guests'))}
      <textarea id="ev-guests" rows="2" placeholder="${escHtml(h.t('tab.calendario.x_guests_ph'))}" aria-describedby="ev-invite-status">${escHtml(v.guests || '')}</textarea></label>
    <p class="cal-hint">${escHtml(h.t('tab.calendario.x_guests_hint'))}</p>
    ${v.bad && v.bad.length ? `<p class="cal-none" role="alert">${escHtml(h.t('tab.calendario.x_guests_bad', { list: v.bad.join(', ') }))}</p>` : ''}
    <div class="cal-fl"><span id="ev-linked-l">${escHtml(h.t('tab.calendario.x_linked'))}</span>
      <ul class="cal-linked" aria-labelledby="ev-linked-l">${v.linked.map((l) => `<li><span class="cal-chip-note">${escHtml(l.name)} · ${escHtml(h.t('tab.calendario.x_not_invited'))}</span>
        <button type="button" class="icon-btn" data-action="unlink" data-id="${escHtml(l.id)}" aria-label="${escHtml(h.t('tab.calendario.x_unlink', { name: l.name }))}">×</button></li>`).join('')}</ul>
      <select id="ev-link-add" aria-labelledby="ev-linked-l"><option value="">${escHtml(h.t('tab.calendario.x_link_pick'))}</option>${free.map((p) => `<option value="${escHtml(p.id)}">${escHtml(p.name)}</option>`).join('')}</select>
      <p class="cal-hint">${escHtml(h.t('tab.calendario.x_linked_hint'))}</p></div>
    <div id="ev-invite-status">${inviteStatusHtml(h, v.summary)}</div></fieldset>`;
}

/** A read-only event (a subscribed or derived calendar): what it is and why it cannot be changed here. */
export function readOnlyHtml(h, ev, derived) {
  const when = ev.all_day ? fmtDay(h, ev.start, { dateStyle: 'full' }) : `${fmtDay(h, ev.start, { dateStyle: 'full' })} ${fmtTime(h, ev.start)}${ev.end ? `–${fmtTime(h, ev.end)}` : ''}`;
  return `<h2 id="cal-modal-title" class="cal-modal-h">${escHtml(ev.summary || h.t('tab.calendario.untitled'))}</h2>
    <p>${escHtml(when)}</p>${ev.location ? `<p>${escHtml(ev.location)}</p>` : ''}${ev.description ? `<p class="cal-hint">${escHtml(ev.description)}</p>` : ''}
    <p class="cal-hint" role="status">${escHtml(h.t(derived ? 'tab.calendario.x_ro_derived' : 'tab.calendario.x_ro_calendar', { name: ev.calendar || '' }))}</p>
    <div class="cal-form-actions">${btnHtml('btn', 'ev-cancel', h.t('common.close', null, 'Close'))}</div>`;
}
