// SPDX-License-Identifier: MPL-2.0
/**
 * Calendario tab — Nextcloud CalDAV agenda with full CRUD.
 * Endpoints: GET /v1/calendar/calendars, GET/POST /v1/calendar/events,
 *            PATCH/DELETE /v1/calendar/events/{uid}
 *
 * Day / Week / Month (redesign 2026-10): an hourly grid for day and
 * week — «when am I free» is half of the questions asked of
 * an agenda — and the month grid. ‹ Oggi › navigation.
 *
 * The section title is rendered by the topbar (`topbar.calendario.*`, app.js:269).
 */
import { api, errMessage } from '../api.js';
import { state } from '../app.js';
import { escHtml, toast, spinner, empty, modal, icon, orb } from '../ui.js';
import { t, d } from '../i18n.js';
import * as CM from '../calendar/model.js';
import * as CV from '../calendar/views.js';
import { createSource, demoAllowed } from '../calendar/source.js';
import { attachDrag } from '../calendar/drag.js';
const { DAY_MS, isoDate, parseCalDate, daySpan } = CM;

let root;
let calendars = [];     // [{name,owner,writable,read_only_reason}] cache for the modal's select and the legend
let caps = {};          // `capabilities` of GET /v1/calendar/calendars: what this server edits by itself (one occurrence, guests)
let calendarsUser = ''; // WHICH user the cache above belongs to

/**
 * Color class of a calendar.
 *
 * The eri-brain-api CalDAV API returns only `{name, url}`: there is NO color, and
 * inventing one per event would be false data. What can be done without
 * lying is a DETERMINISTIC assignment of the name onto five palette
 * tokens: the same calendar always has the same color, in every week and
 * after every reload, and that is all the legend promises.
 *
 * Deliberately on the NAME and not on the position in the /calendars list:
 * the index would be guaranteed distinct for the first five, but adding a
 * calendar in the middle would recolor all the ones after it. With ten calendars and
 * five hues collisions are inevitable anyway, and the name in the legend
 * is what disambiguates.
 */
function calTone(name) {
  // The modulo must be applied ONLY at the end: an intermediate `% 9973` (9973 % 5 = 3)
  // unbalanced the five hues, and on the ten real calendars it used three of them.
  let h = 0;
  for (const ch of String(name || '')) h = (Math.imul(h, 33) + ch.codePointAt(0)) | 0;
  return `cal-c${Math.abs(h % 5)}`;
}

const isWeekend = day => day.getDay() === 0 || day.getDay() === 6;

function mondayOf(x) {
  const day = new Date(x.getFullYear(), x.getMonth(), x.getDate());
  day.setDate(day.getDate() - (day.getDay() + 6) % 7);
  return day;
}

// ── views (redesign 2026-10, DESIGN.md §4 «Agenda») ─────────────────────────
// Giorno / Settimana / Mese. The week and the day are a time grid (56px hour
// column, 48px per hour, an all-day row, weekends on --s2, a rose now-line);
// the month is a 6×7 grid. A phone opens on the day.
const HOUR_PX = 48;
const VIEWS = CM.VIEWS;
const OFF_KEY = 'sb-cal-off';
const AGENDA_DAYS = 30;
let view = 'week';
let anchor = new Date();            // a day inside the shown range
let off = new Set();                // calendars hidden by their chip
let lastEvents = [];                // the range's events, for the chips

/* The one place the tab talks to the server: the live calls it always made, or the invented calendar of `?cal-demo=1`. */
let src = null;
let drag = null;
let panes = { inbox: false, tasks: false };
let inboxItems = [];
let inboxError = '';
let inboxBusy = null;
let tasksAll = [];
let paneProbe = { inbox: true, tasks: true };    // a pane the server does not have is not offered
let peopleCache = null;
const calH = () => ({ t, d });
const uq = () => `user_id=${encodeURIComponent(state.user)}`;
const evApi = {
  calendars: () => (src.mode === 'demo' ? src.calendars() : api(`/v1/calendar/calendars?${uq()}`)),
  events: (start, end) => (src.mode === 'demo' ? src.events({ start, end }) : api(`/v1/calendar/events?start=${start}&end=${end}&${uq()}`)),
  create: (body) => (src.mode === 'demo' ? src.createEvent(body) : api('/v1/calendar/events', { body })),
  update: (uid, body) => (src.mode === 'demo' ? src.updateEvent(uid, body) : api(`/v1/calendar/events/${encodeURIComponent(uid)}`, { method: 'PATCH', body })),
  remove: (uid) => (src.mode === 'demo' ? src.deleteEvent(uid) : api(`/v1/calendar/events/${encodeURIComponent(uid)}?${uq()}`, { method: 'DELETE' })),
};

const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
};

function range() {
  if (view === 'day') {
    const s = new Date(anchor.getFullYear(), anchor.getMonth(), anchor.getDate());
    return { start: s, days: 1 };
  }
  if (view === 'week') return { start: mondayOf(anchor), days: 7 };
  if (view === 'agenda') return { start: new Date(anchor.getFullYear(), anchor.getMonth(), anchor.getDate()), days: AGENDA_DAYS };
  const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
  return { start: mondayOf(first), days: 42, month: anchor.getMonth() };
}

function shift(dir) {
  const a = new Date(anchor);
  if (view === 'day') a.setDate(a.getDate() + dir);
  else if (view === 'week') a.setDate(a.getDate() + 7 * dir);
  else if (view === 'agenda') a.setDate(a.getDate() + 14 * dir);
  else a.setMonth(a.getMonth() + dir, 1);
  anchor = a;
}

export async function init(el) {
  root = el;
  src = createSource({ demo: demoAllowed(), call: (path, o) => api(path, { space: false, ...o }), user: () => state.user });
  paneProbe = { inbox: true, tasks: true };
  try { off = new Set(JSON.parse(store.get(OFF_KEY) || '[]')); } catch { off = new Set(); }
  const saved = store.get('sb-cal-view');
  view = VIEWS.includes(saved) ? saved : (matchMedia('(max-width: 899.98px)').matches ? 'day' : 'week');
  anchor = new Date();
  el.innerHTML = `
    <section class="cal" aria-label="${escHtml(t('tab.calendario.region'))}">
      <div class="cal-bar">
        <div class="cal-navs">
          <button type="button" class="cal-nav" data-action="prev" aria-label="${escHtml(t('tab.calendario.prev'))}">${icon('chevron_left', { size: 20 })}</button>
          <button type="button" class="cal-today" data-action="today">${escHtml(t('tab.calendario.today'))}</button>
          <button type="button" class="cal-nav" data-action="next" aria-label="${escHtml(t('tab.calendario.next'))}">${icon('chevron_right', { size: 20 })}</button>
        </div>
        <span id="cal-range" class="cal-range" aria-live="polite"></span>
        <div class="cal-seg" role="group" aria-label="${escHtml(t('tab.calendario.view_label'))}">${VIEWS.map(v =>
          `<button type="button" class="cal-seg-item" data-view="${escHtml(v)}">${escHtml(t(`tab.calendario.view.${v}`))}</button>`).join('')}</div>
        <button type="button" class="cal-seg-item" data-action="pane-inbox" id="cal-btn-inbox" aria-pressed="false" hidden></button>
        <button type="button" class="cal-seg-item" data-action="pane-tasks" id="cal-btn-tasks" aria-pressed="false" hidden>${escHtml(t('tab.calendario.x_tasks'))}</button>
        <button type="button" class="cal-seg-item" data-action="booking">${escHtml(t('tab.calendario.booking'))}</button>
        <button type="button" class="cal-new" data-action="new">${icon('add', { size: 18 })}${escHtml(t('tab.calendario.new_event_short'))}</button>
      </div>
      <div id="cal-legend" class="cal-legend" role="group" aria-label="${escHtml(t('tab.calendario.legend'))}"></div>
      <form class="cal-eri" id="cal-eri" autocomplete="off">
        <span class="cal-eri-orb" aria-hidden="true">${orb(28, { nohalo: true })}</span>
        <label class="visually-hidden" for="cal-eri-input">${escHtml(t('tab.calendario.eri_label'))}</label>
        <input id="cal-eri-input" type="text" placeholder="${escHtml(t('tab.calendario.eri_placeholder'))}">
        <button type="button" class="cal-eri-chip" data-action="eri-week">${escHtml(t('tab.calendario.eri_week'))}</button>
        <button type="submit" class="cal-eri-go" aria-label="${escHtml(t('tab.calendario.eri_send'))}">${icon('arrow_upward', { size: 18 })}</button>
      </form>
      <div class="cal-body"><div id="cal-grid">${spinner()}</div><aside id="cal-panes" class="cal-panes" aria-label="${escHtml(t('tab.calendario.x_panes'))}" hidden></aside></div>
      <div id="cal-live" class="visually-hidden" role="status" aria-live="polite"></div>
    </section>`;
  el.addEventListener('click', handleClick);
  el.querySelector('#cal-eri').addEventListener('submit', e => {
    e.preventDefault();
    const inp = el.querySelector('#cal-eri-input');
    const q = inp.value.trim();
    if (!q) return;
    // Natural language goes to ERI: it has the calendar tools, and a write
    // asks for the person's approval there. Nothing is parsed or written here.
    import('../dock.js').then(m => { if (m.askDock(t('tab.calendario.eri_prompt', { text: q }))) inp.value = ''; });
  });
  await load();
  loadPanes();
}

export async function refresh() { if (root) await load(); }

async function loadCalendars() {
  /* The cache is BOUND to the user: the calendar list has been per-user since
   * 2026-09-03, and a global cache would show someone switching profile the
   * previous profile's calendars. */
  if (calendars.length && calendarsUser === state.user) return calendars;
  /* `user_id`: without the parameter the endpoint answers for the default
   * user, i.e. with someone else's agenda. */
  try {
    const got = await evApi.calendars();
    calendars = got.calendars || [];
    caps = got.capabilities || {};     // what this server can do (older servers declare nothing: nothing extra is offered)
    calendarsUser = state.user;
  } catch {}
  return calendars;
}

function rangeLabel(r) {
  const last = new Date(r.start.getTime() + (r.days - 1) * DAY_MS);
  if (view === 'day') return d(r.start, { weekday: 'long', day: 'numeric', month: 'long' });
  if (view === 'month') return d(new Date(anchor.getFullYear(), anchor.getMonth(), 1), { month: 'long', year: 'numeric' });
  /* Range with d(): the order of day and month is part of localization.
   * The year appears only when the week spans one. */
  return r.start.getFullYear() === last.getFullYear()
    ? `${d(r.start, { day: 'numeric', month: 'short' })} – ${d(last, { day: 'numeric', month: 'short' })}`
    : `${d(r.start, { day: 'numeric', month: 'short', year: 'numeric' })} – ${d(last, { day: 'numeric', month: 'short', year: 'numeric' })}`;
}

async function load() {
  const grid = root.querySelector('#cal-grid');
  const r = range();
  const end = new Date(r.start.getTime() + r.days * DAY_MS);
  const rangeEl = root.querySelector('#cal-range');
  if (rangeEl) rangeEl.textContent = rangeLabel(r);
  root.querySelectorAll('[data-view]').forEach(b => {
    const on = b.dataset.view === view;
    b.classList.toggle('active', on); b.setAttribute('aria-pressed', String(on));
  });
  if (grid) grid.innerHTML = spinner();
  try {
    const [res] = await Promise.all([evApi.events(`${isoDate(r.start)}T00:00`, `${isoDate(end)}T00:00`), loadCalendars()]);
    lastEvents = res.events || [];
    render();
    renderPanes();
  } catch (e) {
    if (grid) grid.innerHTML = empty(t('tab.calendario.error', { message: e.message }));
    lastEvents = [];
    renderLegend();
  }
}

function render() {
  const grid = root.querySelector('#cal-grid');
  const r = range();
  const events = lastEvents.filter(ev => !off.has(ev.calendar)).map(ev => ({ ev, days: daySpan(ev) }));
  const todayIso = isoDate(new Date());
  if (grid) {
    if (drag) { drag.destroy(); drag = null; }
    grid.innerHTML = view === 'month' ? monthHtml(r, events, todayIso)
      : view === 'agenda' ? CV.agendaHtml(calH(), { groups: CM.agendaView(lastEvents, isoDate(r.start), r.days, off), tone: calTone, today: todayIso })
        : timeGridHtml(r, events, todayIso);
    if (view === 'day' || view === 'week') {
      drag = attachDrag(grid, { hourPx: HOUR_PX, canDrag: ev => CM.canDrag(ev, calendars, lastEvents, caps), onCommit: moveEvent,
        onAnnounce: ch => { const l = root.querySelector('#cal-live'); if (l) l.textContent = t('tab.calendario.x_moving', { start: ch.start.replace('T', ' ') }); } });
    }
  }
  renderLegend();
  // Scroll the time grid to the first event of the range (and never past
  // «now − 1h» when today is shown), not to midnight.
  const body = grid && grid.querySelector('.cal-tg-body');
  if (body) {
    const hours = events.filter(x => !x.ev.all_day).map(x => (parseCalDate(x.ev.start) || new Date()).getHours());
    let h = hours.length ? Math.min(...hours) : 8;
    if (events.length === 0 || r.days < 42) {
      const now = new Date();
      const shown = isoDate(now) >= isoDate(r.start) && isoDate(now) < isoDate(new Date(r.start.getTime() + r.days * DAY_MS));
      if (shown) h = Math.min(h, Math.max(0, now.getHours() - 1));
    }
    body.scrollTop = Math.max(0, h - 1) * HOUR_PX;
  }
}

/** Minutes from midnight of `day` (local), clamped to the day. */
function minutesIn(dt, dayIso) {
  if (!dt) return 0;
  if (isoDate(dt) < dayIso) return 0;
  if (isoDate(dt) > dayIso) return 24 * 60;
  return dt.getHours() * 60 + dt.getMinutes();
}

/** Side-by-side columns for overlapping timed events of one day. */
function layoutDay(items, dayIso) {
  const rows = items.map(x => {
    const s = parseCalDate(x.ev.start), e = parseCalDate(x.ev.end);
    const top = minutesIn(s, dayIso);
    let bottom = e ? minutesIn(e, dayIso) : top + 30;
    if (bottom - top < 20) bottom = top + 20;   // reminders (end == start) stay readable
    return { ...x, top, bottom, col: 0, cols: 1 };
  }).sort((a, b) => a.top - b.top || b.bottom - a.bottom);
  let group = [], groupEnd = -1;
  const flush = () => {
    const ends = [];
    for (const r of group) {
      let c = ends.findIndex(end => end <= r.top);
      if (c < 0) { c = ends.length; ends.push(0); }
      ends[c] = r.bottom; r.col = c;
    }
    for (const r of group) r.cols = ends.length;
    group = [];
  };
  for (const r of rows) {
    if (r.top >= groupEnd && group.length) flush();
    group.push(r); groupEnd = Math.max(groupEnd, r.bottom);
  }
  if (group.length) flush();
  return rows;
}

function timeGridHtml(r, events, todayIso) {
  const days = Array.from({ length: r.days }, (_, i) => new Date(r.start.getTime() + i * DAY_MS));
  const cols = `grid-template-columns: 56px repeat(${r.days}, minmax(0, 1fr))`;
  const head = '<div class="cal-tg-head" style="' + cols + '"><span></span>' + days.map(day => {
    const iso = isoDate(day);
    const we = isWeekend(day);
    return `<div class="cal-tg-day${iso === todayIso ? ' is-today' : ''}${we ? ' is-weekend' : ''}">
      <span class="cal-dow">${escHtml(d(day, { weekday: 'short' }))}</span><span class="cal-dnum">${escHtml(d(day, { day: 'numeric' }))}</span></div>`;
  }).join('') + '</div>';
  const allDay = '<div class="cal-tg-allday" style="' + cols + '"><span class="cal-tg-label">' + escHtml(t('tab.calendario.all_day_short')) + '</span>'
    + days.map(day => {
      const iso = isoDate(day);
      const we = isWeekend(day);
      const chipsHtml = events.filter(x => x.ev.all_day && x.days.includes(iso)).map(x => eventChip(x.ev)).join('');
      return `<div class="cal-tg-allcell${we ? ' is-weekend' : ''}">${chipsHtml}</div>`;
    }).join('') + '</div>';
  const hoursHtml = Array.from({ length: 24 }, (_, h) => `<span class="cal-tg-hour" style="top:${Number(h * HOUR_PX)}px">${escHtml(
    d(new Date(2000, 0, 1, h), { hour: '2-digit', minute: '2-digit' }))}</span>`).join('');
  const now = new Date();
  const body = '<div class="cal-tg-body"><div class="cal-tg-inner" style="' + cols + ';height:' + (24 * HOUR_PX) + 'px">'
    + `<div class="cal-tg-hours">${hoursHtml}</div>`
    + days.map(day => {
      const iso = isoDate(day);
      const timed = layoutDay(events.filter(x => !x.ev.all_day && x.days.includes(iso)), iso);
      const nowLine = iso === todayIso
        ? `<span class="cal-now" style="top:${Number((now.getHours() * 60 + now.getMinutes()) * HOUR_PX / 60)}px" aria-hidden="true"></span>` : '';
      const we = isWeekend(day);
      return `<div class="cal-tg-col${we ? ' is-weekend' : ''}" aria-label="${escHtml(t('tab.calendario.cell_aria', {
        date: d(day, { weekday: 'long', day: 'numeric', month: 'long' }), count: timed.length }))}">`
        + timed.map(x => eventBlock(x)).join('') + nowLine + '</div>';
    }).join('') + '</div></div>';
  return `<div class="cal-tg cal-tg--${r.days === 1 ? 'day' : 'week'}">` + head + allDay + body + '</div>';
}

function eventBlock(x) {
  const top = x.top * HOUR_PX / 60;
  const height = Math.max(18, (x.bottom - x.top) * HOUR_PX / 60 - 2);
  const left = (x.col / x.cols) * 100;
  const width = 100 / x.cols;
  return eventButton(x.ev, 'cal-ev cal-ev--block',
    `top:${top.toFixed(1)}px;height:${height.toFixed(1)}px;left:calc(${left.toFixed(3)}% + 2px);width:calc(${width.toFixed(3)}% - 4px)`);
}

function eventChip(ev) { return eventButton(ev, 'cal-ev cal-ev--chip', ''); }

function eventButton(ev, cls, style) {
  /* Times with d(), never with ISO string slices. When start and end coincide
   * — reminders — a single time is shown: «09:30–09:30» is noise. */
  let time = '';
  if (!ev.all_day) {
    const s = parseCalDate(ev.start), e = parseCalDate(ev.end);
    const fmt = { hour: '2-digit', minute: '2-digit' };
    time = !s ? '' : (e && e.getTime() !== s.getTime()) ? `${d(s, fmt)}–${d(e, fmt)}` : d(s, fmt);
  }
  const movable = cls.includes('--block') && CM.canDrag(ev, calendars, lastEvents, caps);
  const ro = !CM.isWritable(CM.calendarOf(calendars, ev.calendar));
  return `<button type="button" class="${escHtml(cls)} ${escHtml(calTone(ev.calendar))}${movable ? ' is-movable' : ''}${ro ? ' is-readonly' : ''}"${style ? ` style="${escHtml(style)}"` : ''}
      title="${escHtml([ev.summary, ev.calendar].filter(Boolean).join(' · '))}"${movable ? ` aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown Alt+ArrowLeft Alt+ArrowRight" aria-description="${escHtml(t('tab.calendario.x_move_hint'))}"` : ''}
      data-action="edit" data-ev="${escHtml(JSON.stringify(ev))}">${movable ? '<span class="cal-ev-grip" data-grip aria-hidden="true"></span>' : ''}
      <span class="cal-ev-title">${escHtml(ev.summary || t('tab.calendario.untitled'))}</span>
      ${time ? `<span class="cal-ev-time">${escHtml(time)}</span>` : ''}
      ${ev.location ? `<span class="cal-ev-loc">${escHtml(ev.location)}</span>` : ''}
    </button>`;
}

function monthHtml(r, events, todayIso) {
  const dows = Array.from({ length: 7 }, (_, i) => new Date(r.start.getTime() + i * DAY_MS));
  const head = '<div class="cal-month-head">' + dows.map(day => `<span>${escHtml(d(day, { weekday: 'short' }))}</span>`).join('') + '</div>';
  const cells = Array.from({ length: r.days }, (_, i) => {
    const day = new Date(r.start.getTime() + i * DAY_MS);
    const iso = isoDate(day);
    const items = events.filter(x => x.days.includes(iso))
      .sort((a, b) => (a.ev.all_day ? 0 : 1) - (b.ev.all_day ? 0 : 1) || String(a.ev.start || '').localeCompare(String(b.ev.start || '')));
    const more = items.length > 3 ? `<button type="button" class="cal-more" data-day="${escHtml(iso)}">${escHtml(t('tab.calendario.more', { count: items.length - 3 }))}</button>` : '';
    const out = day.getMonth() !== r.month;
    const we = isWeekend(day);
    return `<section class="cal-mcell${iso === todayIso ? ' is-today' : ''}${out ? ' is-out' : ''}${we ? ' is-weekend' : ''}"
      aria-label="${escHtml(t('tab.calendario.cell_aria', { date: d(day, { weekday: 'long', day: 'numeric', month: 'long' }), count: items.length }))}">
      <span class="cal-dnum">${escHtml(d(day, { day: 'numeric' }))}</span>` + items.slice(0, 3).map(x => eventChip(x.ev)).join('') + more + '</section>';
  }).join('');
  return '<div class="cal-month">' + head + '<div class="cal-month-grid">' + cells + '</div></div>';
}

/* The calendars' chips: every calendar of the shown range, plus the hidden
 * ones (so a hidden calendar can come back). A chip toggles its calendar. */
function renderLegend() {
  const box = root.querySelector('#cal-legend');
  if (!box) return;
  box.innerHTML = CV.legendHtml(calH(), CM.legendItems(calendars, lastEvents, off), calTone);
}

/** An event moved or resized (by pointer or keys): one PATCH, then the grid is read again. A guest hears about it, so the person is asked. */
async function moveEvent(ev, change) {
  const guests = Array.isArray(ev.attendees) && ev.attendees.length;
  if (guests && !confirm(t('tab.calendario.x_move_guests', { count: ev.attendees.length }))) { render(); return; }
  try {
    // one occurrence of a repeating event is written as that occurrence; guests are told only because the person just agreed to it
    await evApi.update(ev.uid, CM.moveBody(ev, change, { user: state.user, events: lastEvents, guestsTold: !!guests }));
    toast(t('tab.calendario.toast.updated'));
  } catch (err) { toast(t('tab.calendario.error', { message: errMessage(err) })); }
  await load();
}

// ── Modal crea/modifica ──────────────────────────────────────────────────────
export async function openEventModal(ev = null, onSaved = null) {
  const cals = await loadCalendars();
  const isEdit = !!ev;
  if (!src) src = createSource({ demo: demoAllowed(), call: (path, o) => api(path, { space: false, ...o }), user: () => state.user });
  // Guests and linked people exist when the service says an event can carry them (an event with an `attendees` list) or in the demo.
  const people = src.mode === 'demo' || lastEvents.some(e => Array.isArray(e.attendees)) || (isEdit && Array.isArray(ev.attendees));
  const had = isEdit && Array.isArray(ev.attendees) ? ev.attendees.map(a => a.email).filter(Boolean) : [];
  const linked = (isEdit && Array.isArray(ev.linked_people) ? ev.linked_people : []).map(l => ({ id: l.id, name: l.name }));
  let known = [];
  if (people) { try { known = ((await src.people()).contacts || []).map(c => ({ id: c.id, name: c.name || c.complete_name || '' })); } catch { known = []; } }
  const peopleHtml = () => CV.peopleFieldsHtml(calH(), { guests: had.join(', '), linked, people: known, bad: [], summary: CM.inviteSummary({ guests: had, linked, existing: isEdit, had }) });
  const start = ev?.start || '';
  const end = ev?.end || '';
  const allDay = ev?.all_day || false;
  const recurrenceHtml = CV.recurrenceHtml(calH(), { existing: isEdit, transparent: !!ev?.transparent, freq: '', interval: 1, days: [CM.weekdayOf(start.slice(0, 10) || isoDate(new Date()))] });
  const bk = modal(`
    <h2 id="cal-modal-title" class="cal-modal-h">${escHtml(t(isEdit ? 'tab.calendario.modal.edit' : 'tab.calendario.modal.new'))}</h2>
    <div class="cal-form">
      <input id="ev-summary" type="text" placeholder="${escHtml(t('tab.calendario.field.summary_ph'))}"
             value="${escHtml(ev?.summary || '')}" aria-label="${escHtml(t('tab.calendario.field.summary'))}">
      <label class="cal-form-check">
        <input id="ev-allday" type="checkbox" ${allDay ? 'checked' : ''}>
        <span>${escHtml(t('tab.calendario.all_day'))}</span>
      </label>
      <div class="cal-form-row">
        <input id="ev-start-d" type="date" class="cal-form-grow"
               value="${escHtml(start.slice(0, 10) || isoDate(new Date()))}"
               aria-label="${escHtml(t('tab.calendario.field.start_date'))}">
        <input id="ev-start-t" type="time" value="${escHtml(allDay ? '' : start.slice(11, 16) || '09:00')}"
               aria-label="${escHtml(t('tab.calendario.field.start_time'))}" ${allDay ? 'hidden' : ''}>
      </div>
      <div class="cal-form-row">
        <input id="ev-end-d" type="date" class="cal-form-grow" value="${escHtml((allDay ? '' : end.slice(0, 10)) || '')}"
               aria-label="${escHtml(t('tab.calendario.field.end_date'))}">
        <input id="ev-end-t" type="time" value="${escHtml(allDay ? '' : end.slice(11, 16) || '')}"
               aria-label="${escHtml(t('tab.calendario.field.end_time'))}" ${allDay ? 'hidden' : ''}>
      </div>
      <input id="ev-location" type="text" placeholder="${escHtml(t('tab.calendario.field.location'))}"
             value="${escHtml(ev?.location || '')}" aria-label="${escHtml(t('tab.calendario.field.location'))}">
      <textarea id="ev-desc" rows="3" placeholder="${escHtml(t('tab.calendario.field.description'))}"
                aria-label="${escHtml(t('tab.calendario.field.description'))}">${escHtml(ev?.description || '')}</textarea>
      ${recurrenceHtml}
      ${people ? `<div id="ev-people">${peopleHtml()}</div>` : ''}
      ${isEdit
        ? `<div class="cal-form-cal">${escHtml(t('tab.calendario.field.calendar_fixed', { name: ev.calendar || '' }))}</div>`
        : `<select id="ev-cal" aria-label="${escHtml(t('tab.calendario.field.calendar'))}"></select>`}
      <div class="cal-form-actions">
        ${isEdit ? `<button class="btn btn--danger cal-del" data-action="ev-delete">${escHtml(t('tab.calendario.delete'))}</button>` : ''}
        <button class="btn" data-action="ev-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="ev-save">${escHtml(t('common.save'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cal-modal-title');
  /* The <option>s are injected after the template: an interpolation that carries
   * markup doesn't go through escHtml() — and the calendar names come from
   * Nextcloud, i.e. from outside. */
  const calSel = bk.querySelector('#ev-cal');
  if (calSel) calSel.innerHTML = cals.filter(CM.isWritable).map(c =>
    `<option value="${escHtml(c.name)}">${escHtml(c.name)}</option>`).join('');
  setTimeout(() => bk.querySelector('#ev-summary').focus(), 50);

  /* An all-day event is free time unless the person says otherwise (a birthday, a holiday, a trip do not block the day). */
  let transpTouched = false;
  bk.querySelector('#ev-transp')?.addEventListener('change', () => { transpTouched = true; });
  bk.querySelector('#ev-allday').addEventListener('change', e => {
    bk.querySelector('#ev-start-t').hidden = e.target.checked;
    bk.querySelector('#ev-end-t').hidden = e.target.checked;
    const tr = bk.querySelector('#ev-transp');
    if (tr && !isEdit && !transpTouched) tr.value = e.target.checked ? 'free' : 'busy';
  });
  bk.querySelector('#ev-freq')?.addEventListener('change', e => {
    bk.querySelector('#ev-rep').hidden = !e.target.value;
    bk.querySelector('#ev-days').hidden = e.target.value !== 'WEEKLY';
  });
  /* The sentence about invitations is said BEFORE saving and follows what is typed; the button says it too. */
  const guestsNow = () => CM.parseGuests(bk.querySelector('#ev-guests')?.value || '');
  const refreshInvite = () => {
    const box = bk.querySelector('#ev-invite-status');
    if (!box) return;
    const sum = CM.inviteSummary({ guests: guestsNow().ok, linked, existing: isEdit, had });
    box.innerHTML = CV.inviteStatusHtml(calH(), sum);
    const save = bk.querySelector('[data-action="ev-save"]');
    if (save) save.textContent = sum.count ? t('tab.calendario.x_save_send', { count: sum.count }) : t('common.save');
  };
  bk.querySelector('#ev-guests')?.addEventListener('input', refreshInvite);
  bk.querySelector('#ev-link-add')?.addEventListener('change', e => {
    const p = known.find(k => String(k.id) === e.target.value);
    if (p && !linked.some(l => l.id === p.id)) linked.push(p);
    const guests = bk.querySelector('#ev-guests').value;
    bk.querySelector('#ev-people').innerHTML = CV.peopleFieldsHtml(calH(), { guests, linked, people: known, bad: [], summary: CM.inviteSummary({ guests: CM.parseGuests(guests).ok, linked, existing: isEdit, had }) });
    refreshInvite();
    bk.querySelector('#ev-link-add')?.focus();
  });
  refreshInvite();

  bk.addEventListener('click', async e => {
    const act = e.target.dataset.action;
    if (act === 'unlink') {
      const i = linked.findIndex(l => String(l.id) === e.target.dataset.id);
      if (i >= 0) linked.splice(i, 1);
      const guests = bk.querySelector('#ev-guests').value;
      bk.querySelector('#ev-people').innerHTML = CV.peopleFieldsHtml(calH(), { guests, linked, people: known, bad: [], summary: CM.inviteSummary({ guests: CM.parseGuests(guests).ok, linked, existing: isEdit, had }) });
      refreshInvite();
      return;
    }
    if (act === 'ev-cancel') { bk.remove(); return; }
    if (act === 'ev-delete') {
      if (!confirm(t('tab.calendario.confirm_delete'))) return;
      try {
        await evApi.remove(ev.uid);
        bk.remove(); toast(t('tab.calendario.toast.deleted')); (onSaved || load)();
      } catch (err) { toast(t('tab.calendario.error', { message: errMessage(err) })); }
      return;
    }
    if (act !== 'ev-save') return;
    const summary = bk.querySelector('#ev-summary').value.trim();
    if (!summary) { toast(t('tab.calendario.required_summary')); return; }
    const allD = bk.querySelector('#ev-allday').checked;
    const sd = bk.querySelector('#ev-start-d').value;
    const st = bk.querySelector('#ev-start-t').value;
    const ed = bk.querySelector('#ev-end-d').value;
    const et = bk.querySelector('#ev-end-t').value;
    if (!sd) { toast(t('tab.calendario.required_start')); return; }
    const body = {
      summary, all_day: allD,
      start: allD ? sd : `${sd}T${st || '09:00'}`,
      location: bk.querySelector('#ev-location').value.trim(),
      description: bk.querySelector('#ev-desc').value.trim(),
      user_id: state.user,
    };
    if (allD) { if (ed) body.end = ed; }
    else if (ed || et) body.end = `${ed || sd}T${et || st || '10:00'}`;
    if (!isEdit) {
      body.transparent = bk.querySelector('#ev-transp')?.value === 'free';
      const rr = CM.buildRrule({ freq: bk.querySelector('#ev-freq')?.value || '', interval: bk.querySelector('#ev-interval')?.value,
        days: [...bk.querySelectorAll('#ev-days input:checked')].map(x => x.value), until: bk.querySelector('#ev-until')?.value, count: bk.querySelector('#ev-count')?.value });
      if (rr) body.rrule = rr;
    }
    if (people) {
      const g = guestsNow();
      if (g.bad.length) { toast(t('tab.calendario.x_guests_bad', { list: g.bad.join(', ') })); return; }
      body.attendees = g.ok.map(email => ({ email }));
      body.linked_people = linked.map(l => ({ id: l.id, name: l.name }));
      // the screen said «saving sends invitations»: only then does the server get to send them (it holds new guests otherwise)
      if (CM.sendsOnSave(CM.inviteSummary({ guests: g.ok, linked, existing: isEdit, had }))) body.send_invitations = true;
    }
    try {
      if (isEdit) {
        await evApi.update(ev.uid, body);
      } else {
        body.calendar = bk.querySelector('#ev-cal')?.value || null;
        await evApi.create(body);
      }
      bk.remove();
      toast(t(isEdit ? 'tab.calendario.toast.updated' : 'tab.calendario.toast.created'));
      (onSaved || load)();
    } catch (err) { toast(t('tab.calendario.error', { message: errMessage(err) })); }
  });
}

// ── Event delegation ─────────────────────────────────────────────────────────
function handleClick(e) {
  const v = e.target.closest('[data-view]');
  if (v) { view = v.dataset.view; store.set('sb-cal-view', view); load(); return; }
  const chip = e.target.closest('[data-cal]');
  if (chip) {
    const name = chip.dataset.cal;
    if (off.has(name)) off.delete(name); else off.add(name);
    store.set(OFF_KEY, JSON.stringify([...off]));
    render();
    return;
  }
  const more = e.target.closest('[data-day]');
  if (more) { anchor = parseCalDate(more.dataset.day) || anchor; view = 'day'; load(); return; }
  const act = e.target.closest('[data-action]')?.dataset.action;
  if (act === 'prev') { shift(-1); load(); return; }
  if (act === 'next') { shift(1); load(); return; }
  if (act === 'today') { anchor = new Date(); load(); return; }
  if (act === 'new') { openEventModal(); return; }
  if (act === 'booking') { import('./booking.js').then(m => m.open(root)); return; }   // SPEC 952.10: the booking link's panel
  if (act === 'eri-week') {
    import('../dock.js').then(m => m.askDock(t('tab.calendario.eri_week_prompt')));
    return;
  }
  if (act === 'pane-inbox' || act === 'pane-tasks') {
    const k = act === 'pane-inbox' ? 'inbox' : 'tasks';
    panes[k] = !panes[k];
    renderPanes();
    return;
  }
  if (act === 'inbox-accept' || act === 'inbox-dismiss') { answerInvite(e.target.closest('[data-id]').dataset.id, act === 'inbox-accept'); return; }
  if (act === 'task-done') { completeTask(e.target.closest('[data-ref]').dataset.ref); return; }
  if (act === 'edit') {
    const card = e.target.closest('[data-ev]');
    let ev;
    try { ev = JSON.parse(card.dataset.ev); } catch { return; }
    const cal = CM.calendarOf(calendars, ev.calendar);
    // A subscribed or derived calendar (the birthdays) cannot be changed here: say what it is instead of failing on save.
    if (cal && !CM.isWritable(cal)) {
      const bk = modal(CV.readOnlyHtml(calH(), ev, CM.isDerived(cal)));
      bk.querySelector('.modal').setAttribute('aria-labelledby', 'cal-modal-title');
      bk.addEventListener('click', x => { if (x.target.dataset.action === 'ev-cancel') bk.remove(); });
      return;
    }
    openEventModal(ev);
  }
}

// ── the invitation inbox and the tasks pane ──────────────────────────────────
/** The panes are read once per visit; one the server does not have (404) is not offered. */
async function loadPanes() {
  const [inb, tk] = await Promise.allSettled([src.inbox(), src.tasks()]);
  if (inb.status === 'fulfilled') { inboxItems = CM.inboxView(inb.value.items); inboxError = ''; } else { paneProbe.inbox = false; }
  if (tk.status === 'fulfilled' && tk.value && tk.value.configured !== false) tasksAll = tk.value.tasks || []; else paneProbe.tasks = false;
  renderPanes();
}

function renderPanes() {
  if (!root) return;
  const bi = root.querySelector('#cal-btn-inbox'), bt = root.querySelector('#cal-btn-tasks'), box = root.querySelector('#cal-panes');
  if (!bi || !box) return;
  bi.hidden = !paneProbe.inbox; bt.hidden = !paneProbe.tasks;
  bi.textContent = t('tab.calendario.x_inbox_btn', { count: inboxItems.length });
  bi.setAttribute('aria-pressed', String(panes.inbox)); bt.setAttribute('aria-pressed', String(panes.tasks));
  bi.classList.toggle('active', panes.inbox); bt.classList.toggle('active', panes.tasks);
  const r = range();
  const today = isoDate(new Date());
  const html = (panes.inbox && paneProbe.inbox ? CV.inboxHtml(calH(), { items: inboxItems, busy: inboxBusy, error: inboxError }) : '')
    + (panes.tasks && paneProbe.tasks ? CV.tasksHtml(calH(), { view: CM.tasksView(tasksAll, today, isoDate(r.start), isoDate(new Date(r.start.getTime() + r.days * DAY_MS))) }) : '');
  box.hidden = !html;
  box.innerHTML = html;
  root.querySelector('.cal-body')?.classList.toggle('has-panes', !!html);
}

/** Accepting adds the event to the calendar and sends nothing (not even an answer to the organizer); dismissing just closes the item. */
async function answerInvite(id, accept) {
  inboxBusy = Number(id); inboxError = ''; renderPanes();
  try {
    await (accept ? src.accept(id) : src.dismiss(id));
    inboxItems = inboxItems.filter(i => String(i.id) !== String(id));
    toast(t(accept ? 'tab.calendario.x_inbox_accepted' : 'tab.calendario.x_inbox_dismissed'));
    inboxBusy = null; renderPanes();
    if (accept) await load();
  } catch (err) { inboxBusy = null; inboxError = errMessage(err); renderPanes(); }
}

async function completeTask(ref) {
  try { await src.completeTask(ref); tasksAll = tasksAll.filter(x => x.ref !== ref); renderPanes(); }
  catch (err) { toast(t('tab.calendario.error', { message: errMessage(err) })); }
}
