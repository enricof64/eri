// SPDX-License-Identifier: MPL-2.0
/**
 * Oggi tab — the home. Rewritten for phase 6 of the refactoring
 * (UI refactor plan § "Fase 6"): from the previous 4 widgets to the 9 of the
 * spec, restyling and localization in the same pass because they are
 * the same `innerHTML` (§3.3: separating them means rewriting it twice and
 * re-verifying every escHtml by hand).
 *
 * FOUR SOURCES, NOT ONE. Before there was a single `GET /v1/today`; now:
 *   · /v1/today            → agenda, tasks, people, yesterday's journal
 *   · /v1/stats            → the 4 KPIs (via app.js, cache shared with the
 *                            topbar subtitles: one fetch, two readers)
 *   · /v1/health/services  → System health card (ditto, shared with the pill)
 *   · /v1/ingest/recent    → Recent ingest card
 *   · /v1/location/points  → the mini-map pins
 *   · /v1/insights         → Insight card (off by default, see below)
 * Each has its own try/catch and degrades inside its own card: it is the phase's
 * Definition of done («a card that fails doesn't empty the section»), and it is tested by
 * stopping a container — /v1/today already isolates its sections on the server side.
 *
 * WHAT THE SPEC ASKS FOR AND THIS FILE DOESN'T DO, for lack of data and not of
 * time — inventing a number on the home is the worst defect of a memory
 * dashboard, because it is indistinguishable from a memory:
 *   · «Brain insights»: `/v1/insights` now exists, but the fear of §8.1 —
 *     4-6 days and false positives that hit the credibility of the whole
 *     product — has not been disproved by anyone, so the feature is OFF
 *     by default and the card shows the previously declared empty state until
 *     someone turns it on (`BRAIN_INSIGHTS_ENABLED=1`). When on, every
 *     report carries its evidence: the «prove» button opens the cited
 *     memories, and that is what makes the card verifiable instead of oracular.
 *   · «TORINO · 3 luoghi · 11,4 km» and the time+place+distance rows under the
 *     map: `/v1/location/points` returns ONLY [lat,lon] pairs, without
 *     time, without place name and without distance. The pins are real (actual
 *     coordinates normalized in the box), the label says what is known —
 *     how many points — and the rows are not there. It would need reverse geocoding and
 *     clustering on the server side.
 *   · «sync 12 min» in the agenda header: events come from a CalDAV proxy
 *     in real time, not from a periodic ingest. There is no sync
 *     instant to show; the last ingest that the topbar pill
 *     shows is the brain's, and attributing it to the calendar would be false.
 *   · the «SILENZIO» insight type among people (nobody computes it).
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, spinner, empty, modal, agoText, orb, icon } from '../ui.js';
import { t, n, d } from '../i18n.js';
import { renderHealthList } from '../health-ui.js';
import { state, showTab, brainStats, brainHealth, brainToday } from '../app.js';
import { mountWelcome } from '../welcome.js';
import * as LiveMini from './live-mini.js';
import { assist } from '../chat/client.js';
import { layoutToday, projectRows, resolveWidgets, TODAY_DEFAULT } from './today-widgets-model.js';
import { workSpaces } from '../space-state.js';
import * as W from '../work/api.js';
import { liveSource } from '../people/source.js';
import { mountToday as mountPeopleProposals } from '../people/proactive-ui.js';

let root;
let peopleProps = null;   // the proposals about people (roadmap C3), a list that exists only while something waits
let liveMini = null;   // the Home's small live-brain card (SPEC 221.10)
// SPEC §835: the widgets this person enabled on Today, in order (the default set until they choose).
let widgets = [...TODAY_DEFAULT];
const on = id => widgets.includes(id);

// The cards of the left and right column, in the spec's order. The
// table serves two purposes: building the headers without repeating the markup, and
// giving `fail()` the list of cards that depend on /v1/today — so a
// failure of that route degrades exactly those four and not the others.
// Redesign 2026-10 (DESIGN.md §4 «Oggi»): monochrome cards with a Material
// icon; «La tua giornata» (the mini-map) left the home — it lives in Mappa.
const CARDS = [
  { id: 'agenda',  icon: 'calendar_month', go: 'calendario' },
  { id: 'task',    icon: 'task_alt',       go: 'task' },
  { id: 'people',  icon: 'group',          go: 'crm' },
  { id: 'health',  icon: 'monitor_heart',  go: 'sistema' },
  { id: 'ingest',  icon: 'download',       go: 'sistema' },
  { id: 'journal', icon: 'menu_book',      go: 'journal' },
  { id: 'projects_overview', icon: 'folder', go: 'progetti' },   // SPEC §835: off by default
];
// The brief's prompt chips: PROMPTS for ERI, not facts about the world.
const BRIEF_PROMPTS = ['open_threads', 'week', 'today'];
const TODAY_CARDS = ['agenda', 'task', 'people', 'journal'];

/** The person's widget list (chat/app prefs); any failure leaves the default set, so Today never breaks on it. */
async function loadWidgets() {
  try { widgets = resolveWidgets((await assist('/v1/app/chat/prefs')).today_widgets); } catch { widgets = [...TODAY_DEFAULT]; }
}

export async function init(el) {
  root = el;
  await loadWidgets();
  const kpiHtml = on('kpi') ? '<div class="kpi-row" id="oggi-kpi">' + spinner() + '</div>' : '';
  el.innerHTML = `
    <section class="oggi" aria-label="${escHtml(t('topbar.oggi.title'))}">
      <header class="oggi-head">
        <div class="oggi-id">
          <!-- Kicker: il maiuscolo è in CSS (text-transform) e non in JS. Un
               toUpperCase() in JavaScript è sbagliato in almeno una lingua che
               questa dashboard potrebbe parlare (il turco e la ı senza punto),
               mentre il CSS applica le regole del locale del documento. -->
          <div class="oggi-kicker">${escHtml(d(new Date(),
            { weekday: 'long', day: 'numeric', month: 'long' }))}</div>
          <h1 class="oggi-greet">${greetingHtml()}</h1>
        </div>
        <div class="oggi-qa" role="group" aria-label="${escHtml(t('tab.oggi.quick_actions'))}">
          <button type="button" class="qa-btn" data-action="qa-mem">${icon('neurology', { size: 16 })}${escHtml(t('tab.oggi.qa_memory'))}</button>
          <button type="button" class="qa-btn" data-action="qa-task">${icon('task_alt', { size: 16 })}${escHtml(t('tab.oggi.qa_task'))}</button>
          <button type="button" class="qa-btn" data-action="qa-event">${icon('event', { size: 16 })}${escHtml(t('tab.oggi.qa_event'))}</button>
          <button type="button" class="qa-btn" data-action="qa-note">${icon('edit_note', { size: 16 })}${escHtml(t('tab.oggi.qa_note'))}</button>
          <button type="button" class="qa-btn" data-action="qa-voice">${icon('graphic_eq', { size: 16 })}${escHtml(t('tab.oggi.qa_voice'))}</button>
        </div>
      </header>

      <div id="oggi-welcome"></div>

      <form class="askbar" id="oggi-ask">
        <span class="askbar-mark" aria-hidden="true">${orb(52, { core: 0.56, live: true })}</span>
        <span class="askbar-field">
          <input id="oggi-ask-input" type="text" autocomplete="off"
                 placeholder="${escHtml(t('tab.oggi.ask_placeholder'))}"
                 aria-label="${escHtml(t('tab.oggi.ask_label'))}">
          <span class="askbar-hint">${escHtml(t('tab.oggi.ask_layers'))}</span>
        </span>
        <button class="askbar-go" type="submit">${escHtml(t('tab.oggi.ask_send'))}${icon('arrow_forward', { size: 18 })}</button>
      </form>

      ${kpiHtml}

      <div id="oggi-people-props" class="oggi-people-props" hidden></div>

      <div class="oggi-cols"></div>

    </section>`;
  // The two columns are composed by CONCATENATION and not by interpolating card()
  // in the template literal above. Reason: ui-lint counts every `${…}` inside
  // markup that doesn't go through escHtml()/t(), and rightly so — it is the
  // rule that keeps XSS away. But card() *emits* markup already built by
  // itself, so it is not a value to escape; doing so would destroy it. The
  // concatenation expresses this difference in a way verifiable by eye, without
  // widening the linter's exception list for our own convenience.
  root.querySelector('.oggi-cols').innerHTML = withLive(columnsHtml(layoutToday(widgets).columns));
  liveMini?.destroy();
  liveMini = null;
  const liveEl = el.querySelector('#w-live');
  if (liveEl) liveMini = LiveMini.mount(liveEl);
  el.addEventListener('click', handleClick);
  el.querySelector('#oggi-ask').addEventListener('submit', e => {
    e.preventDefault();
    ask(el.querySelector('#oggi-ask-input').value);
  });
  // The Insight card has no fetch: its state is known statically.
  if (on('brief')) renderInsight();
  // First-run welcome (#381): not awaited, the cards below do not wait for it.
  mountWelcome(el.querySelector('#oggi-welcome'), {
    user: state.user, health: () => brainHealth(), go: openSettings,
  }).catch(() => { /* no welcome: the page works without it */ });
  await load();
}

/** One widget's markup (cards are built by concatenation: see the note in init()). */
function widgetHtml(id) {
  return id === 'brief' ? briefCard() : card(id);
}

/** The two columns of a layout: a column holds ids and `[task, people]` pairs sharing a row. */
function columnsHtml(columns) {
  return columns.map(col => '<div class="oggi-col">' + col.map(item => Array.isArray(item)
    ? '<div class="oggi-pair">' + item.map(widgetHtml).join('') + '</div>' : widgetHtml(item)).join('') + '</div>').join('');
}

/** The small live-brain card (SPEC 221.10) heads the right column, as before widgets were configurable. */
function withLive(html) {
  const tag = '<div class="oggi-col">';
  const i = html.indexOf(tag, tag.length);
  return i < 0 ? html : html.slice(0, i + tag.length) + liveCard() + html.slice(i + tag.length);
}

/** Open Settings on one section (welcome's «Next steps»). */
function openSettings(section) {
  try { localStorage.setItem('sb-set-section', section); } catch { /* private mode */ }
  return showTab('sistema');
}

export async function refresh() { if (root) await load(true); }

/**
 * «Il brief di ERI» (DESIGN.md §4): it replaces the «Insight del brain» card
 * and keeps its content — the insights when they are on, each with its
 * evidence — with ERI's orb and three prompt chips for the dock. No invented
 * sentence: without insights the card says so and offers the prompts.
 */
function briefCard() {
  return '<article class="card oggi-card oggi-brief" id="w-insight">'
    + '<span class="oggi-brief-orb" aria-hidden="true">' + orb(40, { nohalo: true }) + '</span>'
    + '<div class="oggi-brief-main">'
    +   '<div class="oggi-card-h"><span class="oggi-card-t oggi-card-t--static">' + escHtml(t('tab.oggi.card_brief')) + '</span>'
    +   '<span class="oggi-card-m" data-meta="insight"></span></div>'
    +   '<div class="oggi-card-b" data-body="insight">' + spinner() + '</div>'
    +   '<div class="oggi-brief-chips">' + BRIEF_PROMPTS.map(k => {
          const label = t(`dock.starter.${k}`);
          return '<button type="button" class="oggi-chip" data-ask="' + escHtml(label) + '">' + escHtml(label) + '</button>';
        }).join('') + '</div>'
    + '</div></article>';
}

/**
 * The small «live brain» card (SPEC 221.10). Hidden until the live bus is connected (BRAIN_LIVE on, tab visible), so a server
 * without the feature shows nothing. The title leads to the Graph tab, where the same events carry names.
 */
function liveCard() {
  return '<article class="card oggi-card oggi-live" id="w-live" hidden>'
    + '<div class="oggi-card-h">'
    +   icon('hub', { size: 19, cls: 'oggi-card-g' })
    +   '<button class="oggi-card-t" data-action="go-grafo">' + escHtml(t('tab.oggi.card_live')) + '</button>'
    + '</div>'
    + '<div class="oggi-live-body"></div>'
    + '</article>';
}

/** Header + body of a card: Material icon, title, mono meta. */
function card(id) {
  const c = CARDS.find(x => x.id === id);
  const title = escHtml(t(`tab.oggi.card_${id}`));
  // The title is a <button> when it leads to a section: before it was a <div> with
  // `cursor:pointer`, i.e. a command invisible to the keyboard and to screen
  // readers. The visible focus comes from button:focus-visible in base.css.
  const head = c.go
    ? '<button class="oggi-card-t" data-action="go-' + escHtml(c.go) + '">' + title + '</button>'
    : '<span class="oggi-card-t oggi-card-t--static">' + title + '</span>';
  return '<article class="card oggi-card" id="w-' + escHtml(id) + '">'
    + '<div class="oggi-card-h">'
    +   icon(c.icon, { size: 19, cls: 'oggi-card-g' })
    +   head
    +   '<span class="oggi-card-m" data-meta="' + escHtml(id) + '"></span>'
    + '</div>'
    + '<div class="oggi-card-b" data-body="' + escHtml(id) + '">' + spinner() + '</div>'
    + '</article>';
}

const body = id => root.querySelector(`[data-body="${id}"]`);
const meta = id => root.querySelector(`[data-meta="${id}"]`);
function setMeta(id, text) { const el = meta(id); if (el) el.textContent = text; }
function fail(id, e) { const el = body(id); if (el) el.innerHTML = empty(t('tab.oggi.card_error', { message: e.message })); }

/**
 * Today's date as 'YYYY-MM-DD' in the timezone of WHOEVER IS LOOKING.
 *
 * NOT `toISOString().slice(0,10)`, which is the UTC date: in Turin in summer, between
 * midnight and 02:00, that is YESTERDAY's date. The previous code depended on it to decide
 * whether an event was «today» or «tomorrow», and in those two hours it labeled the whole
 * agenda as tomorrow. The same string serves the GPS points
 * interval, where the error would be silent: it would ask for the previous
 * day's points.
 */
function todayLocal() {
  const t0 = new Date();
  const p = k => String(k).padStart(2, '0');
  return `${t0.getFullYear()}-${p(t0.getMonth() + 1)}-${p(t0.getDate())}`;
}

/** Saluto in base all'ora, col nome visualizzato dell'utente attivo. */
function greeting() {
  const h = new Date().getHours();
  const part = h < 12 ? 'morning' : h < 18 ? 'afternoon' : 'evening';
  const me = state.users.find(u => u.user_id === state.user);
  return { text: t(`tab.oggi.greet_${part}`, { name: me?.display_name || state.user }), name: me?.display_name || state.user };
}

/** The greeting with the name in the amber→lilac gradient (DESIGN.md §4). */
function greetingHtml() {
  const g = greeting();
  const at = g.name ? g.text.lastIndexOf(g.name) : -1;
  if (at < 0) return escHtml(g.text);
  return escHtml(g.text.slice(0, at)) + '<span class="oggi-name">' + escHtml(g.name) + '</span>'
    + escHtml(g.text.slice(at + g.name.length));
}

// ── loading: five independent chains ────────────────────────────────────────
// No upstream Promise.all and no serial await: a slow route (§7.8:
// /v1/stats scans two large tables) must not hold back the other cards, and
// one that fails must not interrupt the loading of the others.
async function load(force = false) {
  const jobs = [[TODAY_CARDS.some(on), loadToday], [on('kpi'), loadKpi], [on('health'), loadHealth],
    [on('ingest'), loadIngest], [on('brief'), loadInsight], [on('projects_overview'), loadProjects]];
  await Promise.allSettled(jobs.filter(([wanted]) => wanted).map(([, fn]) => fn(force)));
  await loadPeopleProposals();
}

/** «People to get in touch with» (roadmap C3): the proposals still waiting. Hidden while there are none, off, or the server lacks the feature. */
async function loadPeopleProposals() {
  const host = root.querySelector('#oggi-people-props');
  if (!host) return;
  if (peopleProps) { peopleProps.destroy(); peopleProps = null; }
  let people = [];
  try { people = ((await api(`/v1/crm/contacts?user_id=${encodeURIComponent(state.user)}`, { space: false })).contacts) || []; } catch { return; }
  const src = liveSource({ call: (path, o) => api(path, { space: false, ...o }), user: () => state.user, assist: (path, o) => assist(path, { space: false, ...o }) });
  peopleProps = mountPeopleProposals(host, { source: src, h: { t, d, n, err: errMessage }, people, today: todayLocal() });
}

async function loadToday(force) {
  let dd;
  try {
    dd = await brainToday(state.user, force);
  } catch (e) {
    for (const id of TODAY_CARDS.filter(on)) fail(id, e);
    return;
  }
  // Each renderer is wrapped on its own: an unexpected field in `events` must
  // not leave tasks, people and journal empty too.
  const safe = (id, fn) => { if (!on(id)) return; try { fn(); } catch (e) { fail(id, e); } };
  safe('agenda', () => renderAgenda(dd.events));
  safe('task', () => renderTasks(dd.tasks));
  safe('people', () => renderPeople(dd.birthdays, dd.reminders));
  safe('journal', () => renderJournal(dd.journal));
}

async function loadKpi() {
  const el = root.querySelector('#oggi-kpi');
  try {
    renderKpi(await brainStats());
  } catch (e) {
    el.innerHTML = empty(t('tab.oggi.card_error', { message: e.message }));
  }
}

/**
 * «Projects overview» (SPEC §835): the projects the person works on and their state. One /v1/me/work call
 * (their open tickets per project) plus each work space's project list; no work space = an honest empty card.
 */
async function loadProjects() {
  try {
    const spaces = workSpaces().map(sp => ({ id: sp.id, name: sp.name }));
    if (!spaces.length) { renderProjects({ rows: [], truncated: false }, 0); return; }
    const [work, lists] = await Promise.all([W.meWork().catch(() => null),
      Promise.all(spaces.map(sp => W.projects(sp.id).catch(() => [])))]);
    const bySpace = {};
    spaces.forEach((sp, i) => { bySpace[sp.id] = lists[i]; });
    renderProjects(projectRows(work, bySpace, spaces), spaces.length);
  } catch (e) { fail('projects_overview', e); }
}

function renderProjects(res, spaceCount) {
  const el = body('projects_overview');
  if (!el) return;
  setMeta('projects_overview', res.rows.length ? t('tab.oggi.projects_count', { count: res.rows.length }) : '');
  if (!res.rows.length) { el.innerHTML = empty(t('tab.oggi.projects_none')); return; }
  el.innerHTML = res.rows.map(r => {
    const bits = [];
    if (r.assigned) bits.push(t('tab.oggi.projects_assigned', { count: r.assigned }));
    if (r.urgent) bits.push(t('tab.oggi.projects_urgent', { count: r.urgent }));
    if (r.dueSoon) bits.push(t('tab.oggi.projects_due', { count: r.dueSoon }));
    if (r.inReview) bits.push(t('tab.oggi.projects_review', { count: r.inReview }));
    const where = spaceCount > 1 && r.space ? r.space + ' · ' : '';
    const detail = where + (bits.length ? bits.join(' · ') : t('tab.oggi.projects_quiet'));
    return `<div class="ig">
      <span class="ig-n">${escHtml(r.name)}</span>
      <span class="ig-d" data-tone="${escHtml(r.status === 'active' ? 'add' : 'none')}">${escHtml(t(`tab.oggi.projects_status_${r.status}`, null, r.status))}</span>
      <span class="ig-t">${escHtml(detail)}</span>
    </div>`;
  }).join('');
}

async function loadHealth() {
  try { renderHealth(await brainHealth()); } catch (e) { fail('health', e); }
}

async function loadIngest() {
  try {
    renderIngest(await api(`/v1/ingest/recent?user_id=${encodeURIComponent(state.user)}&limit=5`));
  } catch (e) { fail('ingest', e); }
}

// ── KPI ──────────────────────────────────────────────────────────────────────
/** A KPI cell. Short name because ui-lint knows it as a markup helper. */
function kpi({ label, value, delta, tone, sub, dotTone }) {
  return `<div class="kpi">
    <div class="kpi-l"><span class="tdot" data-tone="${escHtml(dotTone || '')}" aria-hidden="true"></span>${escHtml(label)}</div>
    <div class="kpi-v">${escHtml(value)}</div>
    ${delta ? `<div class="kpi-d" data-tone="${escHtml(tone || 'green')}">${escHtml(delta)}</div>` : ''}
    ${sub ? `<div class="kpi-s">${escHtml(sub)}</div>` : ''}
  </div>`;
}

function renderKpi(s) {
  const tasks = s.tasks;
  // `tasks: null` means «I couldn't count», not «zero». A 0 in its
  // place would say «you have nothing to do», which is the opposite reading of
  // «the task archive isn't responding». Hence the em dash and the subtitle that explains it.
  const taskKnown = tasks && typeof tasks.open === 'number';
  const overdue = taskKnown ? (tasks.overdue || 0) : 0;
  root.querySelector('#oggi-kpi').innerHTML = [
    kpi({ label: t('tab.oggi.kpi_memories'), dotTone: 'lilac', value: n(s.memories?.total ?? 0),
          delta: s.memories?.today ? t('tab.oggi.kpi_today_delta', { count: s.memories.today }) : '' }),
    kpi({ label: t('tab.oggi.kpi_documents'), dotTone: 'aqua', value: n(s.documents?.total ?? 0),
          delta: s.documents?.today ? t('tab.oggi.kpi_today_delta', { count: s.documents.today }) : '',
          sub: t('tab.oggi.kpi_chunks', { count: s.documents?.chunks ?? 0, value: n(s.documents?.chunks ?? 0) }) }),
    kpi({ label: t('tab.oggi.kpi_tasks'), dotTone: 'amber', value: taskKnown ? n(tasks.open) : '—',
          delta: overdue ? t('tab.oggi.kpi_overdue', { count: overdue }) : '',
          tone: 'red',
          sub: taskKnown ? '' : t('tab.oggi.kpi_tasks_unknown') }),
    kpi({ label: t('tab.oggi.kpi_history'), dotTone: '', value: n(s.history?.days ?? 0),
          sub: s.history?.since ? t('tab.oggi.kpi_since',
            { date: d(s.history.since, { dateStyle: 'medium' }) }) : '' }),
  ].join('');
}

// ── Insight ──────────────────────────────────────────────────────────────────
// Three states, and keeping them distinct is half the value of the card: `disabled` («I'm
// not looking»), `empty` («I looked and have nothing to tell you») and `ok`.
// Confusing them is the defect the plan feared, in reverse — a mute card that
// looks like a verdict instead of a switch turned off.
function renderInsight(data) {
  const el = body('insight');
  const list = Array.isArray(data?.insights) ? data.insights : [];
  if (data?.status === 'disabled') {
    setMeta('insight', t('tab.oggi.insight_meta'));
    el.innerHTML = `<div class="oggi-blank">
      <div>${escHtml(t('tab.oggi.insight_off'))}</div>
      <div class="oggi-blank-why">${escHtml(t('tab.oggi.insight_why'))}</div>
    </div>`;
    return;
  }
  if (!list.length) {
    setMeta('insight', data?.generated_at ? agoText(data.generated_at) : t('tab.oggi.insight_meta_on'));
    el.innerHTML = `<div class="oggi-blank">
      <div>${escHtml(t('tab.oggi.insight_empty'))}</div>
      <div class="oggi-blank-why">${escHtml(t('tab.oggi.insight_none_why'))}</div>
    </div>`;
    return;
  }
  setMeta('insight', [t('tab.oggi.insight_count', { count: list.length }),
                      data.generated_at ? agoText(data.generated_at) : ''].filter(Boolean).join(' · '));
  el.innerHTML = list.map(i => `<div class="ins">
    <div class="ins-h">
      <span class="ins-k" data-tone="${escHtml(i.type)}">${escHtml(t(`tab.oggi.insight_type.${i.type}`, null, i.type))}</span>
      <button class="ins-x" data-action="ins-dismiss" data-id="${escHtml(i.id)}"
              title="${escHtml(t('tab.oggi.insight_dismiss'))}"
              aria-label="${escHtml(t('tab.oggi.insight_dismiss'))}">${icon('close', { size: 16 })}</button>
    </div>
    <div class="ins-t">${escHtml(i.text)}</div>
    <button class="ins-e" data-action="ins-evidence" data-id="${escHtml(i.id)}">
      ${escHtml(t('tab.oggi.insight_evidence', { count: i.evidence_ids.length }))}
    </button>
  </div>`).join('');
  // The evidence stays here and not in the DOM: a `data-` attribute with twelve UUIDs inside is
  // markup that nobody rereads, and only the click on «prove» needs them.
  INSIGHT_EVIDENCE = new Map(list.map(i => [i.id, i.evidence_ids]));
}

// insight id → ids of the memories that support it, for the evidence modal.
let INSIGHT_EVIDENCE = new Map();

async function loadInsight() {
  try {
    renderInsight(await api(`/v1/insights?user_id=${encodeURIComponent(state.user)}&limit=5`));
  } catch (e) { fail('insight', e); }
}

/** The «prove» modal: the cited memories, full text, one per row.
 *
 * It is the reason why an insight without `evidence_ids` isn't even
 * written (`brain_core.facts.insights`): a report that can't be
 * checked can't be refuted either, and in a memory dashboard
 * that is the difference between a tool and an oracle.
 */
async function showEvidence(id) {
  const ids = INSIGHT_EVIDENCE.get(id) || [];
  const bk = modal(`
    <h2 id="ins-ev-title" class="modal-t">${escHtml(t('tab.oggi.insight_evidence_title'))}</h2>
    <div id="ins-ev-body">${spinner()}</div>
    <div class="modal-foot">
      <button class="btn" data-action="ins-ev-close">${escHtml(t('common.close'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'ins-ev-title');
  bk.addEventListener('click', e => {
    if (e.target.dataset.action === 'ins-ev-close') bk.remove();
  });
  const box = bk.querySelector('#ins-ev-body');
  const mems = await Promise.all(ids.map(m =>
    api(`/v1/memories/${encodeURIComponent(m)}`).catch(() => null)));
  // A memory deleted between the card load and the click: the route
  // already filters out insights whose evidence no longer exists, but between the two
  // calls time passes and the list is cached for a minute.
  box.innerHTML = mems.map((m, k) => m
    ? `<div class="ins-ev">
         <div class="ins-ev-t">${escHtml(m.memory || m.text || '')}</div>
         <div class="ins-ev-m">${escHtml(m.created_at ? d(m.created_at, { dateStyle: 'medium' }) : '')}</div>
       </div>`
    : `<div class="ins-ev"><div class="ins-ev-m">${escHtml(t('tab.oggi.insight_evidence_gone', { id: ids[k] }))}</div></div>`
  ).join('') || empty(t('tab.oggi.insight_evidence_none'));
}

// ── Agenda ───────────────────────────────────────────────────────────────────
// The spec assigns a fixed color to three calendars ("lavoro", "personale",
// "casa"): names that don't exist on this CalDAV — here the calendar is called
// "Family Calendar". Instead of hardwiring three strings that will match
// nothing, the color is derived from the name with a stable hash over the spec's
// three hues: the same calendar always has the same color, different calendars
// tend to different colors, and no configuration is required.
const CAL_TONES = ['accent', 'violet', 'amber'];
function calTone(name) {
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.codePointAt(0)) % 9973;
  return CAL_TONES[h % CAL_TONES.length];
}

function renderAgenda(events) {
  const el = body('agenda');
  // /v1/today puts an {error} in place of the list when the section fails
  // on the server side: it is its way of isolating failures, and it must be distinguished from empty.
  if (!Array.isArray(events)) { el.innerHTML = empty(events?.error || t('tab.oggi.unavailable')); return; }
  setMeta('agenda', `${t('tab.oggi.agenda_source')} · ${t('tab.oggi.agenda_count', { count: events.length })}`);
  if (!events.length) { el.innerHTML = empty(t('tab.oggi.no_events')); return; }
  const todayIso = todayLocal();
  el.innerHTML = events.map(e => {
    const day = String(e.start || '').slice(0, 10);
    const tomorrow = day !== todayIso;
    const time = e.all_day ? '' : d(e.start, { hour: '2-digit', minute: '2-digit' });
    const mins = e.all_day ? 0
      : Math.round((new Date(e.end) - new Date(e.start)) / 60000);
    // Duration only if positive: in this calendar many events have end ==
    // start (point reminders), and «0 min» would be noise.
    const dur = Number.isFinite(mins) && mins > 0
      ? (mins < 60 ? t('tab.oggi.dur_min', { count: mins })
                   : t('tab.oggi.dur_hour', { count: Math.round(mins / 60) }))
      : '';
    const sub = [tomorrow ? t('tab.oggi.tomorrow') : '', e.location].filter(Boolean).join(' · ');
    return `<div class="ev">
      <div class="ev-when">
        <span class="ev-h">${escHtml(e.all_day ? t('tab.oggi.all_day') : time)}</span>
        ${dur ? `<span class="ev-d">${escHtml(dur)}</span>` : ''}
      </div>
      <span class="ev-bar" data-tone="${escHtml(calTone(e.calendar))}" aria-hidden="true"></span>
      <div class="ev-body">
        <div class="ev-t">${escHtml(e.summary || t('tab.oggi.untitled'))}</div>
        ${sub ? `<div class="ev-m">${escHtml(sub)}</div>` : ''}
      </div>
      ${e.calendar ? `<span class="ev-cal">${escHtml(e.calendar)}</span>` : ''}
    </div>`;
  }).join('');
}

// ── Task ─────────────────────────────────────────────────────────────────────
function renderTasks(tk) {
  const el = body('task');
  if (!tk || tk.error) { el.innerHTML = empty(tk?.error || t('tab.oggi.unavailable')); return; }
  // `configured: false`: this person has no task store linked yet (SPEC
  // §36.11) — an invitation to link it, not «nothing due».
  if (tk.configured === false) { el.innerHTML = empty(t('tab.oggi.tasks_not_linked')); return; }
  setMeta('task', t('tab.oggi.task_open', { count: tk.open_count ?? 0 }));
  const row = (task, late) => `<div class="tk">
    <input class="tick" type="checkbox" data-action="done-task"
           data-id="${escHtml(String(task.id))}"
           aria-label="${escHtml(t('tab.oggi.task_complete', { title: task.title || '' }))}">
    <span class="tk-t">${escHtml(task.title || t('tab.oggi.untitled'))}</span>
    ${task.due_date ? `<span class="tk-m" data-late="${escHtml(String(!!late))}">${escHtml(
      t('tab.oggi.task_due', { date: d(task.due_date, { dateStyle: 'short' }) }))}</span>` : ''}
  </div>`;
  let html = (tk.overdue || []).map(x => row(x, true)).join('')
           + (tk.due_soon || []).map(x => row(x, false)).join('');
  // `top` is the API's fallback when nothing is due: it shows the
  // first open tasks, which is better than an empty card over a non-empty list.
  if (!html) html = (tk.top || []).slice(0, 4).map(x => row(x, false)).join('');
  el.innerHTML = html || empty(t('tab.oggi.no_tasks'));
}

// ── Persone ──────────────────────────────────────────────────────────────────
/** Initials for the avatar: two at most, from the first two tokens of the name. */
function initials(name) {
  return String(name || '?').trim().split(/\s+/).slice(0, 2)
    .map(w => [...w][0] || '').join('').toUpperCase() || '?';
}

function renderPeople(birthdays, reminders) {
  const el = body('people');
  const bd = Array.isArray(birthdays) ? birthdays : [];
  const rm = Array.isArray(reminders) ? reminders : [];
  // Meta only if there is something: «0 da vedere» above a body that already says «nessun
  // compleanno né promemoria» is the same sentence twice, in two different wordings.
  const nPeople = bd.length + rm.length;
  if (nPeople) setMeta('people', t('tab.oggi.people_count', { count: nPeople }));
  const row = (name, sub, kind) => `<div class="pp">
    <span class="pp-av" aria-hidden="true">${escHtml(initials(name))}</span>
    <div class="pp-body">
      <div class="pp-n">${escHtml(name || t('tab.oggi.untitled'))}</div>
      ${sub ? `<div class="pp-m">${escHtml(sub)}</div>` : ''}
    </div>
    <span class="pp-tag" data-kind="${escHtml(kind)}">${escHtml(t(`tab.oggi.people_${kind}`))}</span>
  </div>`;
  const html = bd.map(b => row(b.name, b.age ? t('tab.oggi.age', { count: b.age }) : '', 'birthday')).join('')
             + rm.map(r => row(r.contact_name || r.title,
                 [r.title, r.next_expected_date ? d(r.next_expected_date, { dateStyle: 'short' }) : '']
                   .filter(Boolean).join(' · '), 'reminder')).join('');
  el.innerHTML = html || empty(t('tab.oggi.no_people'));
}

// ── Salute sistema ───────────────────────────────────────────────────────────
function renderHealth(h) {
  const el = body('health');
  if (!Array.isArray(h.services) || !h.services.length) { el.innerHTML = empty(t('tab.oggi.unavailable')); return; }
  const r = renderHealthList(h, { compact: true });
  setMeta('health', r.text);
  el.innerHTML = r.html;
}

// ── Ingest recente ───────────────────────────────────────────────────────────
function renderIngest(rows) {
  const el = body('ingest');
  const list = Array.isArray(rows) ? rows : [];
  if (!list.length) { el.innerHTML = empty(t('tab.oggi.no_ingest')); return; }
  el.innerHTML = list.map(r => {
    // Three distinct states, and the distinction is the point of the card:
    //   delta > 0  → «+N», green: it added stuff;
    //   delta === 0 → «0», gray: it ran and there was nothing new;
    //   delta null → «—»: the watermark date is unreadable, so we don't know
    //                whether it added anything. A 0 here would say something false.
    const known = typeof r.delta === 'number';
    const tone = !known ? 'unknown' : r.delta > 0 ? 'add' : 'none';
    const label = !known ? '—' : r.delta > 0 ? t('tab.oggi.ingest_added', { count: r.delta, value: n(r.delta) }) : n(0);
    const bad = r.status && r.status !== 'complete';
    return `<div class="ig">
      <span class="ig-n" data-bad="${escHtml(String(!!bad))}"
            title="${escHtml(r.error || r.status || '')}">${escHtml(r.source || '?')}</span>
      <span class="ig-d" data-tone="${escHtml(tone)}"
            title="${escHtml(known ? '' : t('tab.oggi.ingest_unknown'))}">${escHtml(label)}</span>
      <span class="ig-t">${escHtml(agoText(r.at))}</span>
    </div>`;
  }).join('');
}

// ── Yesterday's journal ──────────────────────────────────────────────────────
function renderJournal(j) {
  const el = body('journal');
  if (!j) { el.innerHTML = empty(t('tab.oggi.no_journal')); return; }
  if (j.error) { el.innerHTML = empty(j.error); return; }
  const date = j.metadata?.date || '';
  if (date) setMeta('journal', d(date, { dateStyle: 'medium' }));
  // The «[2026-07-29] » prefix is already in the header's date: repeating it in
  // the text's opening steals one body line out of four.
  const text = String(j.memory || '').replace(/^\[\d{4}-\d{2}-\d{2}\]\s*/, '');
  const tags = Array.isArray(j.metadata?.tags) ? j.metadata.tags : [];
  el.innerHTML = `<p class="jr-t">${escHtml(text.slice(0, 320))}${escHtml(text.length > 320 ? '…' : '')}</p>
    ${tags.length ? `<div class="jr-tags">${tags.map(x =>
      `<span class="jr-tag" data-tag="${escHtml(x)}">#${escHtml(x)}</span>`).join('')}</div>` : ''}`;
}

// ── Ask bar ──────────────────────────────────────────────────────────────────
/**
 * The question goes to the ERI dock, which is the spec's conversational
 * surface. It goes through the dock's form and not through an exported function of
 * dock.js on purpose: `requestSubmit()` triggers the same handler that
 * the user would trigger by typing there, so there is no second path to
 * maintain — and dock.js, which belongs to another phase, doesn't need to be touched.
 *
 * On mobile the dock is `display:none` (mobile.css): `askDock()` then carries the
 * question into the ERI tab, which takes its place there (PWA handoff). The
 * fallback to Cerca remains for a dock that doesn't respond at all.
 */
async function ask(q) {
  const text = String(q || '').trim();
  if (!text) return;
  const input = root.querySelector('#oggi-ask-input');
  // `askDock()` and not `#dock-input`/`#dock-form`: it was the only coupling that
  // would have broken silently, because an id renamed in the dock would have made the bar
  // fall back to Cerca without anyone noticing. Now a change over
  // there becomes an import error. It is also the dock that decides whether it is usable —
  // on mobile it is display:none and it knows that, not us.
  const dock = await import('../dock.js');
  if (dock.askDock(text)) {
    if (input) input.value = '';
    return;
  }
  await showTab('cerca');
  const box = document.getElementById('ask-input');
  if (!box) { toast(t('tab.oggi.ask_failed')); return; }
  box.value = text;
  (await import('./cerca.js')).refresh();
}

// ── Quick action ─────────────────────────────────────────────────────────────
function quickMemory() {
  const bk = modal(`
    <h2 id="qa-mem-title" class="modal-t">${escHtml(t('tab.oggi.new_memory'))}</h2>
    <textarea id="qa-mem-text" rows="4" placeholder="${escHtml(t('tab.oggi.memory_hint'))}"
              style="width:100%"></textarea>
    <div class="modal-foot">
      <button class="btn" data-action="qa-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="qa-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'qa-mem-title');
  setTimeout(() => bk.querySelector('#qa-mem-text').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'qa-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'qa-save') return;
    const content = bk.querySelector('#qa-mem-text').value.trim();
    if (!content) return;
    try {
      await api('/v1/memories/', { body: { messages: [{ role: 'user', content }],
        user_id: state.user, metadata: { source: 'manual', source_ui: 'dashboard-oggi' } } });
      bk.remove();
      toast(t('tab.oggi.memory_saved'));
      // The Memorie KPI has just changed: the /v1/stats cache must be invalidated,
      // otherwise the home shows the previous total and it looks like the save
      // didn't work.
      brainStats(true).then(renderKpi).catch(() => { /* the toast has already spoken */ });
    } catch (err) { toast(t('tab.oggi.save_error', { message: err.message })); }
  });
}

async function quickTask() {
  // The lists of the person's own task store (CalDAV or their Vikunja, via
  // brain-assist). Best effort: without them the task goes to the default list.
  let lists = [];
  let defaultList = null;
  try {
    const r = await api(`/v1/tasks/lists?user_id=${encodeURIComponent(state.user)}`);
    lists = (r?.lists || []).filter(l => !l.readonly);
    defaultList = r?.default_list_id || null;
  } catch { /* empty select: the title is enough */ }
  const bk = modal(`
    <h2 id="qa-task-title" class="modal-t">${escHtml(t('tab.oggi.new_task'))}</h2>
    <div class="modal-body">
      <input id="qa-task-text" type="text" placeholder="${escHtml(t('tab.oggi.task_title'))}">
      <div class="modal-row">
        <select id="qa-task-proj" style="flex:1" aria-label="${escHtml(t('tab.oggi.task_project'))}">${
          lists.map(l => `<option value="${escHtml(String(l.id))}"${l.id === defaultList ? ' selected' : ''}>${escHtml(l.name)}</option>`).join('')}</select>
        <input id="qa-task-due" type="date" aria-label="${escHtml(t('tab.oggi.task_due_label'))}">
      </div>
      <div class="modal-foot">
        <button class="btn" data-action="qa-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="qa-save">${escHtml(t('tab.oggi.create'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'qa-task-title');
  setTimeout(() => bk.querySelector('#qa-task-text').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'qa-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'qa-save') return;
    const title = bk.querySelector('#qa-task-text').value.trim();
    if (!title) return;
    const payload = { title, user_id: state.user };
    const listId = bk.querySelector('#qa-task-proj').value;
    if (listId) payload.list_id = listId;
    // A due DAY (YYYY-MM-DD), not a fake noon UTC: the task store keeps
    // «all day» and «at a time» apart (SPEC §36.2).
    const due = bk.querySelector('#qa-task-due').value;
    if (due) payload.due = due;
    try {
      await api('/v1/tasks/', { body: payload });
      bk.remove();
      toast(t('tab.oggi.task_created'));
      brainStats(true).then(renderKpi).catch(() => {});
      await load(true);
    } catch (err) { toast(t('tab.oggi.save_error', { message: errMessage(err) })); }
  });
}

async function quickEvent() {
  const { openEventModal } = await import('./calendario.js');
  openEventModal(null, load);
}

// ── Click delegation ─────────────────────────────────────────────────────────
async function handleClick(e) {
  const askBtn = e.target.closest('[data-ask]');
  if (askBtn) return ask(askBtn.dataset.ask);
  const act = e.target.closest('[data-action]')?.dataset.action;
  if (!act) return;
  if (act.startsWith('go-')) return showTab(act.slice(3));
  if (act === 'qa-voice') return showTab('voce');
  if (act === 'qa-note') {   // ERI's own notes (ERI Note's), not the wiki (SPEC §214)
    await showTab('note');
    return (await import('./note.js')).openComposer();
  }
  if (act === 'qa-mem') return quickMemory();
  if (act === 'qa-task') return quickTask();
  if (act === 'qa-event') return quickEvent();
  if (act === 'ins-evidence') return showEvidence(e.target.closest('[data-id]').dataset.id);
  if (act === 'ins-dismiss') {
    const id = e.target.closest('[data-id]').dataset.id;
    // The row disappears before the response: «Ignora» must feel immediate,
    // and it is the only action on the home that changes nothing irreversible —
    // if the call fails, the reload puts it back where it was.
    e.target.closest('.ins')?.remove();
    try {
      await api(`/v1/insights/${encodeURIComponent(id)}/dismiss`,
                { body: { user_id: state.user } });
    } catch (err) {
      toast(t('tab.oggi.save_error', { message: errMessage(err) }));
      await loadInsight();
    }
  }
  if (act === 'done-task') {
    const id = e.target.dataset.id;
    try {
      await api(`/v1/tasks/${encodeURIComponent(id)}`,
                { method: 'PATCH', body: { done: true, user_id: state.user } });
      toast(t('tab.oggi.task_done'));
      brainStats(true).then(renderKpi).catch(() => {});
      await load(true);
    } catch (err) {
      // The checkmark is already drawn by the browser: if the call fails it must
      // be put back, or the row stays struck through while the task is still open.
      e.target.checked = false;
      toast(t('tab.oggi.save_error', { message: err.message }));
    }
  }
}
