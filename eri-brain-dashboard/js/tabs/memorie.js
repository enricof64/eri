// SPDX-License-Identifier: MPL-2.0
/**
 * Memories tab — layer 1 of the Second Brain: short facts about a person, plus the
 * two synthesized layers that sit on top of it.
 * Endpoints: GET /v1/memories/?user_id=, POST /v1/memories/search/,
 *            POST /v1/memories/, PATCH/DELETE /v1/memories/{id}.
 *
 * Restyling + i18n in the same pass (UI refactor plan §3.3): they are
 * the same `innerHTML`, and rewriting it twice would mean re-verifying the
 * escaping discipline twice.
 *
 * ══ THE L3/L2/L1 PYRAMID: WHY IT STAYS, AGAINST PLAN §8.2 ═══════════════════
 * §8.2 defers the pyramid, saying it «does not exist: neither in `memorie.js`, nor as
 * an endpoint», and that exposing it would require «a decision on what exactly
 * L2 is (per category? per period?) that the design does not answer». Both
 * statements are false on this stack, verified:
 *
 *  1. The pyramid EXISTS in this file from before the refactoring (there were
 *     `renderPyramid`, the L3/L2 toggles and the per-category sub-cards).
 *  2. The question about L2 already has an answer, and it is in the code that produces them:
 *     `scripts/hierarchy.py` writes **one L2 per (user, category) with ≥4
 *     memories**, tag `l2-scenario`, and **one L3 per user**, tag `l3-persona`.
 *     It is per category, not per period, and it is not an opinion: it is an upsert by
 *     key in the weekly script.
 *  3. No new endpoint is needed, and not even the one that §8.2 proposes as a
 *     fallback (`/v1/ingest/overview`, which is about connectors and not layers):
 *     the three levels are read from the tags of the same list that the section loads
 *     anyway. Typical order of magnitude: 1 L3, a dozen L2, hundreds of L1.
 *
 * What is taken from §8.2 is the **layout**: three side-by-side count cards,
 * and NOT the two inventions of the design that the data does not support —
 * no expanded sub-cards inside the L2 card (they would sit in a 230px column) and
 * no segmented L1 bar per category, which with about half of the
 * memories uncategorized would be half a «don't know» segment. The per-category
 * counts live on the filter chips, where they are also actionable.
 *
 * What is kept against §8.2 is the **expansion**: the persona text and the
 * scenarios are the only way to read them in the whole dashboard, and removing it
 * would be a loss of functionality for a reason («the data is not there»)
 * that does not hold up. It opens below the grid and not inside the card, so the three
 * columns stay as in the design.
 *
 * No use of `/v1/stats`: it gives 780 memories for `alice` because it sums the `family`
 * scope AND counts journal and coding sessions, which this section excludes by
 * definition. That would be two different numbers for the same word on the same
 * screen. All counts here derive from the single loaded list: consistent
 * by construction, and without a second call (§7.8).
 */
import { api, debounce, errMessage, RAG } from '../api.js';
import { escHtml, toast, modal, spinner, empty, orb, icon } from '../ui.js';
import { state } from '../app.js';
import { t, d, n } from '../i18n.js';
import * as Caps from '../capabilities.js';
import * as MR from './memory-review-model.js';
import * as MP from './memory-proposals-model.js';
import { mountBeliefs } from './memory-beliefs.js';
import { sourceDocHtml } from '../chat/citations.js';

let root;
/* All loaded memories, before the split into levels. Needed only by the
 * conflicts section, which needs the FULL text of a memory: the
 * supersession pass truncates to 300 characters, and on an IBAN or an address
 * the truncated characters are often exactly the ones that tell one fact
 * from another — that is, the ones the decision is based on. */
let allMems = [];
/* The three populations of the pyramid, disjoint by construction: an atom is a
 * memory that carries neither of the two hierarchy tags. */
let l1 = [], l2 = [], l3 = [];
/* Set currently in view: the atoms, or the search results.
 * It exists because the category chips filter *what is being looked at*: with
 * `l1` hardwired, clicking a chip after a search wiped it without saying so. */
let viewSet = [];
let currentFilter = 'all';
/* Which level is open in the panel below the grid, or null. Only one at a
 * time: they are two different readings of the same archive, not two panels. */
let openLayer = null;

/* State of the «conflicting facts» section. Three distinct values, NOT two:
 * `null` is «I don't know yet» (loading), `[]` is «I know, and there
 * are none». Collapsing them into an empty array would show «all fine» for
 * half a second on every tab open, i.e. a reassurance given before
 * having the data — the worst possible defect in a screen whose
 * only purpose is to tell the truth about contradictions. */
let conflicts = null;
let conflictsErr = null;
/* Closed when the tab opens: it is a rarely used feature, and whoever opens
 * Memories almost always wants the memories. The header alone already says whether there is
 * anything to look at. */
let conflictsOpen = false;

/* SPEC §166 «Da rivedere»: memories in conflict with a document, and facts
 * from a chat nobody confirmed. null = loading, [] = nothing to review. */
let review = null;
let reviewErr = null;
let reviewOpen = false;

/* B3 «Proposte da documenti»: facts a document suggests, waiting for a yes. A separate table on the server;
 * only a confirmation makes a memory. null = loading. */
let proposals = null;
let proposalsErr = null;
let proposalsOpen = false;

/* B4 «È ancora vero?»: a fact with no fact_key is never replaced by a newer value, so a daily card asks. */
let stale = null;
let staleErr = null;
let staleOpen = false;

// ── helpers ─────────────────────────────────────────────────────────────────
const memTags = m => m.metadata?.tags || [];
const memCat = m => m.metadata?.category || '';

/* Hierarchy memories are written with a prefix that tells retrieval
 * which layer they belong to («[Persona] …», «[Scenario: finance] …»). On screen the L3/L2
 * badge already says the same thing, so the prefix is noise. */
function cleanTxt(m) {
  return (m.memory || m.text || '').replace(/^\[(Persona|Scenario:[^\]]*)[^\]]*\]\s*/, '');
}

/** The most recent date between update and creation, which is the one that matters for
 *  a "living" memory rewritten in place by the weekly cron. */
function lastTouch(m) { return m.updated_at || m.created_at || ''; }

/* Date only, without time: on a memory distilled from a document the ingest
 * time means nothing and takes up space in the row. */
const dateOnly = v => d(v, { dateStyle: 'short' });

function isToday(iso) {
  if (!iso) return false;
  const dt = new Date(iso);
  return !Number.isNaN(dt.getTime()) && dt.toDateString() === new Date().toDateString();
}

/** Count per category over the atoms, sorted by frequency: this way the chips
 *  put the categories that really exist first, not the alphabet. */
function catCounts(mems) {
  const map = new Map();
  for (const m of mems) {
    const c = memCat(m);
    if (c) map.set(c, (map.get(c) || 0) + 1);
  }
  return [...map.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

// ── module entry points ──────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="mm-page" aria-label="${escHtml(t('tab.memorie.region'))}">
      <div class="mm-pyramid" id="mem-pyramid" role="group"
           aria-label="${escHtml(t('tab.memorie.pyramid_label'))}"></div>
      <!-- Il pannello dei livelli è fuori dalla griglia: dentro una colonna da
           230px il testo della persona sarebbe una striscia di sei parole. -->
      <div id="mem-layer-body" class="mm-layer-body" hidden></div>
      <!-- I fatti in conflitto stanno QUI, e non in Impostazioni: l'oggetto su
           cui si agisce è la memoria — la stessa che la lista qui sotto mostra,
           modifica e cancella — mentre Impostazioni parla di servizi,
           connettori e credenziali, cioè di configurazione. Ed è sopra la lista
           perché una contraddizione fra due valori vivi rende sospetto tutto
           quello che si legge dopo: saperlo prima cambia come si legge. -->
      <section id="mem-conflicts" class="mm-conflicts"
               aria-label="${escHtml(t('tab.memorie.conflicts.region'))}"></section>
      <section id="mem-review" class="mm-conflicts mm-review"
               aria-label="${escHtml(t('tab.memorie.review.region'))}"></section>
      <section id="mem-proposals" class="mm-conflicts mm-review"
               aria-label="${escHtml(t('tab.memorie.proposals.region'))}"></section>
      <section id="mem-stale" class="mm-conflicts mm-review"
               aria-label="${escHtml(t('tab.memorie.stale.region'))}"></section>
      <section id="mem-beliefs" class="mm-conflicts mm-review"
               aria-label="${escHtml(t('tab.memorie.beliefs.region'))}"></section>
      <div class="mm-bar">
        <label class="mm-search">
          <span class="mm-search-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
          <input id="mem-search" type="search" autocomplete="off"
                 placeholder="${escHtml(t('tab.memorie.about_placeholder'))}"
                 aria-label="${escHtml(t('tab.memorie.about_label'))}">
        </label>
        <button type="button" class="mm-add" id="mem-add">${icon('add', { size: 18 })}${escHtml(t('tab.memorie.add_short'))}</button>
      </div>
      <div id="mem-filters" class="mm-chips" role="group"
           aria-label="${escHtml(t('tab.memorie.filters_label'))}"></div>
      <div id="mem-list">${spinner()}</div>
    </section>`;

  // Delegation on the tab container: showTab() recreates it on every section
  // change, so the listeners die with it and do not accumulate.
  el.addEventListener('click', handleClick);
  el.querySelector('#mem-search').addEventListener('input', debounce(handleSearch, 400));

  await load();
}

export async function refresh() { if (root) await load(); }

// ── data loading ─────────────────────────────────────────────────────────────
async function load() {
  const list = root.querySelector('#mem-list');
  list.innerHTML = spinner();
  try {
    const data = await api(`/v1/memories/?user_id=${encodeURIComponent(state.user)}`);
    // journal and coding sessions live in the same archive but each has its own
    // section: here they would be 219 rows out of 771 that the user did not
    // write as memories and cannot edit as such.
    const all = (data.results || data || []).filter(
      m => !['coding_session', 'journal'].includes(m.metadata?.type)
    );
    allMems = all;
    l3 = all.filter(m => memTags(m).includes('l3-persona'));
    l2 = all.filter(m => memTags(m).includes('l2-scenario'));
    l1 = all.filter(m => !memTags(m).includes('l3-persona') && !memTags(m).includes('l2-scenario'));
    viewSet = l1;
    renderPyramid();
    renderLayerBody();
    renderChips();
    renderMemories();
  } catch (e) {
    root.querySelector('#mem-pyramid').innerHTML = '';
    list.innerHTML = empty(t('tab.memorie.error', { message: e.message }));
  }
  // Outside the try: the supersession pass is an independent call, and
  // an error in it must not take down the list of memories (nor vice versa).
  // It is not awaited for the same reason — the list is the main
  // content of the tab and must not wait for a check query.
  loadConflicts();
  loadReview();
  loadProposals();
  loadStale();
  mountBeliefs(root.querySelector('#mem-beliefs'), state.user, load);
}

// ── the pyramid ───────────────────────────────────────────────────────────────
/* One card per level. L3 and L2 are <button> because they open something; L1 is a
 * <div> because its content is the list below and a command that does
 * nothing is worse than no command. The chevron is ::after in CSS: it is decoration,
 * not text, and must not end up in a translation or in a screen reader —
 * `aria-expanded` already says the same thing to whoever cannot see it. */
function renderPyramid() {
  const el = root.querySelector('#mem-pyramid');
  if (!el) return;

  const l3date = l3.length ? dateOnly(lastTouch(l3[0])) : '';
  const l2cats = new Set(l2.map(memCat).filter(Boolean)).size;
  const todayCount = l1.filter(m => isToday(m.created_at)).length;
  const l1cats = catCounts(l1).length;
  // Composed outside the markup: a template literal nested inside the
  // interpolation of another is readable only by whoever wrote it, and ui-lint
  // counts the interpolations per literal — nesting them skews its count.
  const l1body = t('tab.memorie.l1_body', { count: l1cats })
    + (todayCount ? ` · ${t('tab.memorie.l1_today', { count: todayCount })}` : '');

  // An empty level offers «Sintetizza con ERI» (DESIGN.md §4): the request
  // goes to ERI, which runs the synthesis; nothing is invented here.
  const level = (k, count, name, body, open) => {
    const synthHtml = !count && k !== 'l1'
      ? `<button type="button" class="mm-synth" data-ask="${escHtml(t(`tab.memorie.synth_prompt_${k}`))}">${icon('auto_awesome', { size: 16 })}${escHtml(t('tab.memorie.synth'))}</button>` : '';
    const tag = k === 'l1' ? 'div' : 'button';
    const attrsHtml = k === 'l1' ? '' : ` type="button" data-layer="${escHtml(k)}" aria-expanded="${String(open)}" aria-controls="mem-layer-body"${count ? '' : ' disabled'}`;
    return `<div class="mm-lvl-wrap"><${escHtml(tag)} class="mm-lvl mm-lvl--${escHtml(k)}"${attrsHtml}>
      <span class="mm-lvl-head">
        <span class="mm-badge mm-badge--${escHtml(k)}">${escHtml(k.toUpperCase())}</span>
        <span class="mm-lvl-name">${escHtml(name)}</span>
        <span class="mm-lvl-count">${escHtml(n(count))}</span>
      </span>
      <span class="mm-lvl-body">${escHtml(body)}</span>
    </${escHtml(tag)}>` + synthHtml + '</div>';
  };
  el.innerHTML = level('l3', l3.length, t('tab.memorie.l3_name', { user: state.user }),
      l3.length ? t('tab.memorie.l3_body', { date: l3date }) : t('tab.memorie.l3_empty'), openLayer === 'l3')
    + level('l2', l2.length, t('tab.memorie.l2_name'),
      l2.length ? t('tab.memorie.l2_body', { count: l2cats }) : t('tab.memorie.l2_empty'), openLayer === 'l2')
    + level('l1', l1.length, t('tab.memorie.l1_name'), l1body, false);
}

/** The panel below the grid: the persona text, or the list of
 *  scenarios. Empty and `hidden` when no level is open — `hidden` and not
 *  inline `display:none`, so the panel is not even in the accessibility
 *  tree while closed. */
function renderLayerBody() {
  const el = root.querySelector('#mem-layer-body');
  if (!el) return;
  if (!openLayer) { el.hidden = true; el.innerHTML = ''; return; }
  el.hidden = false;

  if (openLayer === 'l3') {
    const p = l3[0];
    el.innerHTML = `<p class="mm-persona">${escHtml(cleanTxt(p))}</p>`;
    return;
  }

  // Sorted by category: there is one per category, so alphabetical order
  // is also the only stable order between two openings.
  const sorted = [...l2].sort((a, b) => memCat(a).localeCompare(memCat(b)));
  el.innerHTML = sorted.map(m => `
    <article class="mm-scenario">
      <div class="mm-scenario-head">
        <span class="mm-chip mm-chip--cat">${escHtml(memCat(m) || t('tab.memorie.filter_nocat'))}</span>
        <span class="mm-scenario-when">${escHtml(dateOnly(lastTouch(m)))}</span>
      </div>
      <p class="mm-scenario-text">${escHtml(cleanTxt(m))}</p>
    </article>`).join('');
}

/* ══ CONFLICTING FACTS ════════════════════════════════════════════════════════
 *
 * WHAT IT IS. The brain keeps single-valued facts — salary, address, IBAN —
 * under a `fact_key`: writing a new value automatically retires the
 * previous one, so search never returns two different salaries. The
 * 27/07 backfill, however, assigned the key to memories that had never gone
 * through that rule, and merged too much: as of 2026-08-01
 * `bank_iban` covers THREE different accounts, `payment_day_of_month` TWO distinct
 * payments. They are live values that contradict each other.
 *
 * WHY AN INTERFACE, and not a script. Until now the only way to resolve them was
 * for the brain's owner to open Postgres and edit the payloads by hand.
 * For a project meant to be published that is unacceptable twice over: whoever
 * installs it neither has the database credentials in their head nor the duty to
 * know its schema, and an operation that retires memories cannot
 * depend on an `UPDATE` written on the spot.
 *
 * THE TWO ANSWERS, and why both are needed. Faced with a conflicting group
 * there are exactly two possible truths, and no machine can choose:
 *   1. «they are the same fact» → collapse, one wins and the others are retired
 *      (POST supersede-sweep with dry_run=false);
 *   2. «they are different facts» → separate them under keys of their own
 *      (POST /v1/memories/fact-key).
 * Offering only the first would turn a real loss of information into the
 * default behavior: three bank accounts would become one.
 *
 * WHY THE RULE IS SHOWN. The winner is not chosen at random and is not always
 * chosen well: `recenza` takes the highest `valid_from`, which is right for a
 * payslip that arrived out of order and wrong when that date is the date of the
 * fact — that is how a birth date with day and month swapped beat
 * many correct memories. An interface that only said «I'd keep this one»
 * would ask for trust in precisely the fallible part. So it always says
 * *by which rule*, and the rule carries its explanation with it.
 * ════════════════════════════════════════════════════════════════════════════ */

/** The pass is idempotent and a dry run: `dry_run=true` touches nothing, so
 *  it can be reloaded on every tab open without consequences. */
async function loadConflicts() {
  conflicts = null; conflictsErr = null;
  renderConflicts();
  try {
    const data = await api('/v1/memories/supersede-sweep'
      + `?user_id=${encodeURIComponent(state.user)}&dry_run=true`, { method: 'POST' });
    conflicts = data.dettaglio || [];
  } catch (e) {
    conflicts = null;
    conflictsErr = e.message;
  }
  renderConflicts();
}

/** The full text of the memory, when the already loaded list has it.
 *
 *  The pass truncates to 300 characters so as not to ship the whole archive, but the
 *  user's decision depends on the content: two IBANs differ in the
 *  last digits, two billing addresses in the street number. The tab's list
 *  already holds the same rows in memory, complete and without a second call:
 *  that one is preferred, and the truncated text is the fallback only when the memory
 *  is not in the loaded set (different user, or row excluded by the filters). */
function fullTxt(v) {
  const hit = allMems.find(m => String(m.id) === String(v && v.id));
  return (hit && (hit.memory || hit.text)) || (v && v.testo) || '';
}

/** `regola` is a backend string: 'recenza', 'recenza (nessun consenso)'
 *  or 'consenso N/M'. It is translated into label + explanation; a value that
 *  is not recognized is shown as is instead of vanishing — a future rule must
 *  stay readable even by a dashboard that does not know it yet. */
function ruleText(regola) {
  const m = /^consenso\s+(\d+)\s*\/\s*(\d+)/.exec(regola || '');
  if (m) return {
    label: t('tab.memorie.conflicts.rule.consensus', { agree: m[1], total: m[2] }),
    why: t('tab.memorie.conflicts.why.consensus', { agree: m[1], total: m[2] }),
  };
  if (/^recenza\s*\(/.test(regola || '')) return {
    label: t('tab.memorie.conflicts.rule.recency_no_consensus'),
    why: t('tab.memorie.conflicts.why.recency_no_consensus'),
  };
  if (regola === 'recenza') return {
    label: t('tab.memorie.conflicts.rule.recency'),
    why: t('tab.memorie.conflicts.why.recency'),
  };
  return { label: String(regola || ''), why: '' };
}

/** A memory of the group. `keep` distinguishes the winner from the retired ones: it is the only
 *  visual difference that matters, and it is also in the badge text — a
 *  colored border alone says nothing to someone who cannot distinguish colors. */
function memRow(v, keep) {
  const when = v.valid_from
    ? t('tab.memorie.conflicts.valid_from', { date: d(v.valid_from, { dateStyle: 'medium' }) })
    : t('tab.memorie.conflicts.no_date');
  return `<li class="mm-cf-mem${keep ? ' mm-cf-mem--keep' : ''}">
      <div class="mm-cf-mem-head">
        <span class="mm-cf-badge">${escHtml(keep
          ? t('tab.memorie.conflicts.keep') : t('tab.memorie.conflicts.retire'))}</span>
        <span class="mm-cf-when">${escHtml(when)}</span>
        <span class="mm-id">#${escHtml(String(v.id || '').slice(0, 8))}</span>
      </div>
      <p class="mm-cf-text">${escHtml(fullTxt(v))}</p>
    </li>`;
}

/* Lists of memories are concatenated instead of interpolated. It is not a
 * stylism: ui-lint counts the unescaped interpolations inside a literal
 * that contains tags, and `${righe.map(...).join('')}` is indistinguishable — to a
 * regex — from API data pushed raw into the markup. Concatenating keeps the
 * count honest instead of raising the baseline with a false positive. */
function groupHtml(g) {
  const rule = ruleText(g.regola);
  const drop = g.ritirerebbe || [];
  // Separation needs the ids, which the pass returns only from the
  // 2026-08-01 version onward. Against an older backend the conflict is
  // still shown and only collapsing is offered, instead of making the
  // panel unusable because of a missing field.
  const hasIds = !!(g.terrebbe && g.terrebbe.id);
  const acts = (hasIds ? `<button type="button" class="btn btn-sm" data-action="cf-split"
        data-key="${escHtml(g.fact_key)}">${escHtml(t('tab.memorie.conflicts.split_action'))}</button>` : '')
    + `<button type="button" class="btn btn-danger btn-sm" data-action="cf-collapse"
        data-key="${escHtml(g.fact_key)}">${escHtml(t('tab.memorie.conflicts.collapse_action'))}</button>`;

  const head = `<article class="mm-cf-group">
      <div class="mm-cf-group-head">
        <span class="mm-cf-key">${escHtml(g.fact_key)}</span>
        <span class="mm-cf-live">${escHtml(t('tab.memorie.conflicts.live', { count: g.vivi }))}</span>
        <span class="mm-cf-rule">${escHtml(t('tab.memorie.conflicts.rule_label',
          { rule: rule.label }))}</span>
        <span class="mm-cf-acts">` + acts + `</span>
      </div>
      <ul class="mm-cf-mems">`;
  const rows = memRow(g.terrebbe || {}, true) + drop.map(v => memRow(v, false)).join('');
  return head + rows + `</ul></article>`;
}

function renderConflicts() {
  const el = root && root.querySelector('#mem-conflicts');
  if (!el) return;

  // Four states, each with its own dot and its own sentence. The "clean"
  // state is information in its own right — «I looked, there is nothing» —
  // and not an empty panel, which reads as a loading defect.
  let stato = 'wait', sub = t('tab.memorie.conflicts.loading');
  if (conflictsErr) { stato = 'err'; sub = t('tab.memorie.conflicts.error', { message: conflictsErr }); }
  else if (conflicts && conflicts.length) { stato = 'warn'; sub = t('tab.memorie.conflicts.summary', { count: conflicts.length }); }
  else if (conflicts) { stato = 'ok'; sub = t('tab.memorie.conflicts.clean'); }

  // With zero conflicts there is no body to open: the header already says everything, and
  // a disclosure that opens onto nothing is a command that lies.
  const apribile = !!(conflicts && conflicts.length) || !!conflictsErr;
  const head = `<button type="button" class="mm-cf-head" data-action="cf-toggle"
        aria-expanded="${conflictsOpen && apribile ? 'true' : 'false'}" aria-controls="mem-cf-body"
        ${apribile ? '' : 'disabled'}>
      <span class="mm-cf-dot mm-cf-dot--${escHtml(stato)}" aria-hidden="true"></span>
      <span class="mm-cf-title">${escHtml(t('tab.memorie.conflicts.title'))}</span>
      <span class="mm-cf-sub">${escHtml(sub)}</span>
    </button>`;

  let body = '';
  if (conflictsErr) {
    body = `<div class="mm-cf-errbox">
        <p>${escHtml(t('tab.memorie.conflicts.error_help'))}</p>
        <button type="button" class="btn btn-sm" data-action="cf-retry">${escHtml(t('tab.memorie.conflicts.retry'))}</button>
      </div>`;
  } else if (conflicts && conflicts.length) {
    // The explanation of the rule lives here and not under each group: before it was
    // repeated identically five times, and a long paragraph that repeats
    // stops being read — it becomes background, and with it the reason why
    // that value is winning. If different rules coexist, both are shown
    // once each, because the difference is precisely what is
    // informative: «here recency decided, there consensus».
    const spiegazioni = [...new Set(conflicts.map(g => ruleText(g.regola).why))];
    body = `<p class="mm-cf-intro">${escHtml(t('tab.memorie.conflicts.intro'))}</p>`
      + spiegazioni.map(w => `<p class="mm-cf-why">${escHtml(w)}</p>`).join('')
      + conflicts.map(groupHtml).join('');
  }

  el.innerHTML = head
    + `<div id="mem-cf-body" class="mm-cf-body"${conflictsOpen && apribile ? '' : ' hidden'}>`
    + body + `</div>`;
}

// ── collapse: «they are the same fact» ───────────────────────────────────────
/* It goes through a confirmation window and not a browser `confirm()` for a
 * precise reason: here the confirmation MUST show the memories that will be
 * retired, in full, and a native confirm() can contain only one line of
 * text. The button that executes is the only red one on the screen and says how many
 * memories it retires, not «OK». */
function openCollapseModal(key) {
  const g = (conflicts || []).find(x => x.fact_key === key);
  if (!g) return;
  const drop = g.ritirerebbe || [];
  const testa = `<h2 id="cf-collapse-title" class="mm-modal-title">${escHtml(
      t('tab.memorie.conflicts.collapse_title', { key: g.fact_key }))}</h2>
    <p class="mm-cf-modal-intro">${escHtml(t('tab.memorie.conflicts.collapse_intro'))}</p>
    <ul class="mm-cf-mems">`;
  const coda = `</ul>
    <div class="mm-cf-error" id="cf-err" hidden></div>
    <div class="mm-modal-actions">
      <button class="btn" data-action="cf-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn-danger" data-action="cf-collapse-do">${escHtml(
        t('tab.memorie.conflicts.collapse_confirm', { count: drop.length }))}</button>
    </div>`;
  const bk = modal(testa + memRow(g.terrebbe || {}, true)
    + drop.map(v => memRow(v, false)).join('') + coda);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cf-collapse-title');

  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'cf-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'cf-collapse-do') return;
    try {
      const res = await api('/v1/memories/supersede-sweep'
        + `?user_id=${encodeURIComponent(state.user)}&dry_run=false`
        + `&fact_key=${encodeURIComponent(g.fact_key)}`, { method: 'POST' });
      bk.remove();
      const ritirate = (res.applicati || []).reduce((s, a) => s + (a.ritirate || 0), 0);
      toast(t('tab.memorie.conflicts.collapse_done', { count: ritirate }));
      await load();
    } catch (err) { showModalError(bk, errMessage(err)); }
  });
}

// ── separate: «they are different facts» ───────────────────────────────────────
/* One field per memory, prefilled with the current key. Only what changed
 * is sent: whoever separates one IBAN out of three touches two rows and leaves the
 * third where it is, and resending the third too would be a useless write on a
 * piece of data that nobody decided to change.
 *
 * The slug is NOT validated here. The server already has the rule (`[a-z0-9][a-z0-9._-]*`)
 * and answers 422 explaining which key it rejected and why: duplicating that
 * check in the browser would mean maintaining two, and the day they
 * diverge the wrong one wins — the one the user sees. The server's message
 * is shown inside the window, which stays open with the values
 * typed, because a 422 is a correction to make, not an operation to
 * start over. */
function openSplitModal(key) {
  const g = (conflicts || []).find(x => x.fact_key === key);
  if (!g) return;
  const voci = [g.terrebbe, ...(g.ritirerebbe || [])].filter(v => v && v.id);

  const testa = `<h2 id="cf-split-title" class="mm-modal-title">${escHtml(
      t('tab.memorie.conflicts.split_title', { key: g.fact_key }))}</h2>
    <p class="mm-cf-modal-intro">${escHtml(t('tab.memorie.conflicts.split_intro'))}</p>
    <ul class="mm-cf-mems">`;
  const righe = voci.map(v => `<li class="mm-cf-mem">
      <p class="mm-cf-text">${escHtml(fullTxt(v))}</p>
      <label class="mm-cf-split-lab">
        <span>${escHtml(t('tab.memorie.conflicts.split_field'))}</span>
        <input class="mm-cf-key-in" data-id="${escHtml(v.id)}" value="${escHtml(g.fact_key)}"
               autocomplete="off" spellcheck="false"
               aria-label="${escHtml(t('tab.memorie.conflicts.split_field'))}">
      </label>
    </li>`).join('');
  const coda = `</ul>
    <p class="mm-cf-hint">${escHtml(t('tab.memorie.conflicts.split_hint'))}</p>
    <div class="mm-cf-error" id="cf-err" hidden></div>
    <div class="mm-modal-actions">
      <button class="btn" data-action="cf-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="cf-split-do">${escHtml(
        t('tab.memorie.conflicts.split_confirm'))}</button>
    </div>`;
  const bk = modal(testa + righe + coda);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cf-split-title');

  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'cf-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'cf-split-do') return;
    const assegnazioni = [...bk.querySelectorAll('.mm-cf-key-in')]
      .map(i => ({ id: i.dataset.id, fact_key: i.value.trim() }))
      .filter(a => a.fact_key && a.fact_key !== g.fact_key);
    if (!assegnazioni.length) {
      showModalError(bk, t('tab.memorie.conflicts.split_nothing'));
      return;
    }
    try {
      const res = await api('/v1/memories/fact-key', { body: { assegnazioni }, archive: state.user });
      bk.remove();
      toast(t('tab.memorie.conflicts.split_done', { count: res.riassegnate || assegnazioni.length }));
      await load();
    } catch (err) { showModalError(bk, errMessage(err)); }
  });
}

/** The error goes INSIDE the window, next to the fields that caused it. A
 *  toast disappears after three seconds and lives outside the modal: above a list of
 *  IBANs it is precisely the place where it won't be read. */
function showModalError(bk, message) {
  const box = bk.querySelector('#cf-err');
  if (!box) { toast(message); return; }
  box.textContent = message;
  box.hidden = false;
  box.scrollIntoView({ block: 'nearest' });
}

// ── category chips ────────────────────────────────────────────────────────
/* The chips carry the count, and it is the replacement for the design's "segmented L1
 * bar" (phase 8 of the plan downgrades it to «a row of counts per
 * category»): the row of counts and the row of filters would have been the same
 * row written twice.
 *
 * The categories are those of the data, not those of the design: the spec lists
 * «work, casa, homelab, finance, health, travel, coding», but `casa` and `travel`
 * do not exist in the archive and `commitment`, `preference`, `relationship`,
 * `legal`, `asset` do — 96 memories that a hardwired list would have hidden.
 *
 * The «uncategorized» chip is new compared to yesterday, and it is not a whim: 386
 * memories out of 771 have no category, i.e. the largest bucket of the archive
 * was reachable only from «All». */
function renderChips() {
  const el = root.querySelector('#mem-filters');
  if (!el) return;
  const counts = catCounts(l1);
  const noCat = l1.filter(m => !memCat(m)).length;

  const chip = (filter, label, count) => `
    <button type="button" class="mm-chip mm-chip--filter${currentFilter === filter ? ' active' : ''}"
        data-filter="${escHtml(filter)}" aria-pressed="${currentFilter === filter}">
      ${escHtml(label)}<span class="mm-chip-n">${escHtml(n(count))}</span>
    </button>`;

  el.innerHTML = chip('all', t('tab.memorie.filter_all'), l1.length)
    + counts.map(([c, k]) => chip(`cat:${c}`, c, k)).join('')
    + (noCat ? chip('nocat', t('tab.memorie.filter_nocat'), noCat) : '');
}

// ── lista ────────────────────────────────────────────────────────────────────
function applyFilter(mems) {
  if (currentFilter === 'nocat') return mems.filter(m => !memCat(m));
  if (currentFilter.startsWith('cat:')) {
    const val = currentFilter.slice(4);
    return mems.filter(m => memCat(m) === val);
  }
  return mems;
}

function renderMemories() {
  const list = root.querySelector('#mem-list');
  const filtered = applyFilter(viewSet);
  if (!filtered.length) {
    // Two distinct empty states: «no memories» is a fact about the archive,
    // «none with this filter» is a fact about the filter, and confusing them sends people
    // looking for a problem where there is none.
    const narrowed = currentFilter !== 'all' || viewSet !== l1;
    list.innerHTML = `<div class="empty">
      <div class="mm-empty-glyph" aria-hidden="true">${orb(64, { nohalo: true })}</div>
      <div>${escHtml(t(narrowed ? 'tab.memorie.empty_filtered' : 'tab.memorie.empty'))}</div>
      <div class="mm-empty-hint">${escHtml(t('tab.memorie.empty_hint'))}</div>
    </div>`;
    return;
  }

  // Rows in one card (DESIGN.md §4: «list rows instead of left-border
  // cards»): a dot, the text, mono meta, the actions.
  list.innerHTML = '<div class="mm-list">' + filtered.map(rowHtml).join('') + '</div>';
}

/** One memory: text, its source chip, badge and confidence, the conflict
 * line, and the actions (SPEC §166: Conferma, Correggi, Elimina, «usa il documento»). */
function rowHtml(m) {
  const text = m.memory || m.text || '';
  const cat = memCat(m);
  const score = typeof m.score === 'number' ? n(m.score, { maximumFractionDigits: 2 }) : '';
  const metaText = [cat || t('tab.memorie.nocat_short'), m.metadata?.project || '',
    dateOnly(m.created_at), score].filter(Boolean).join(' · ');
  const tagsHtml = memTags(m).map(x => `<span class="mm-tag">#${escHtml(x)}</span>`).join('');
  const chip = MR.sourceChip(m);
  const chipLabel = t(chip.key, chip.params);
  const chipHtml = chip.open
    ? `<button type="button" class="mm-src mm-src--${escHtml(chip.kind)}" data-action="src" data-id="${escHtml(m.id)}"
         title="${escHtml(t('tab.memorie.prov.open'))}">${escHtml(chipLabel)}</button>`
    : `<span class="mm-src mm-src--${escHtml(chip.kind)}">${escHtml(chipLabel)}</span>`;
  const b = MR.badge(m);
  const badgeHtml = b ? `<span class="mm-badge-st mm-badge-st--${escHtml(b)}">${escHtml(t(`tab.memorie.badge.${b}`))}</span>` : '';
  const pct = MR.confidencePct(m);
  const confHtml = pct ? `<span class="mm-conf">${escHtml(t('tab.memorie.confidence', { pct }))}</span>` : '';
  const cf = MR.conflictInfo(m);
  const cfHtml = cf ? `<p class="mm-cf-line">${escHtml(t(cf.page ? 'tab.memorie.conflict_line_page' : 'tab.memorie.conflict_line',
    { title: cf.title, page: cf.page, mine: cf.mine, theirs: cf.theirs }))}</p>` : '';
  const collText = MR.collisionText(m);
  const collHtml = collText ? `<p class="mm-cf-line">${escHtml(t('tab.memorie.collides_line', { text: collText }))}</p>` : '';
  const acts = MR.actions(m);
  const act = (a, ic, label, extra = '') => `<button type="button" class="mm-act${escHtml(extra)}" data-action="${escHtml(a)}" data-id="${escHtml(m.id)}"
          title="${escHtml(label)}" aria-label="${escHtml(label)}">${icon(ic, { size: 17 })}</button>`;
  return `<article class="mm-row" id="card-${escHtml(m.id)}">
      <span class="tdot" data-tone="${escHtml(catTone(cat))}" aria-hidden="true"></span>
      <div class="mm-row-main">
        <p class="mm-text">${escHtml(text)}</p>
        <div class="mm-row-prov">` + chipHtml + badgeHtml + confHtml + `</div>` + cfHtml + collHtml + `
        <div class="mm-row-meta"><span>${escHtml(metaText)}</span>${tagsHtml}</div>
      </div>
      <span class="mm-acts">`
    + (acts.useDocument ? act('usedoc', 'swap_horiz', t('tab.memorie.use_document')) : '')
    + (acts.confirm ? act('confirm', 'check', t('tab.memorie.confirm')) : '')
    + (acts.outdated ? act('outdated', 'history', t('tab.memorie.outdated')) : '')
    + act('edit', 'edit', t('tab.memorie.correct'))
    + act('del', 'delete', t('tab.memorie.delete'), ' mm-act--del') + `
      </span>
    </article>`;
}

/* A category's dot: a stable tone from its name (categories have no colour). */
function catTone(cat) {
  if (!cat) return '';
  let h = 0;
  for (const ch of String(cat)) h = (Math.imul(h, 31) + ch.codePointAt(0)) | 0;
  return ['lilac', 'amber', 'aqua', 'rose', 'ink'][Math.abs(h % 5)];
}

// ── ricerca ──────────────────────────────────────────────────────────────────
async function handleSearch(e) {
  const val = e.target.value.trim();
  if (!val) { viewSet = l1; renderMemories(); return; }
  try {
    // SPEC §166 «Cosa so di te su X»: each fact with its source, checked
    // against the documents on the same topic (on demand, never a sweep)
    const data = await api('/v1/memories/about', {
      body: { query: val, user_id: state.user, limit: 20, check: true }, abortKey: 'memsearch'
    });
    // The two synthesized layers are not results of equal rank: they are summaries
    // of what is being searched for and would come out first on almost every query,
    // pushing the atoms that really answer it out of the twenty rows.
    viewSet = (data.results || data || []).filter(m => {
      const tg = memTags(m);
      return !tg.includes('l2-scenario') && !tg.includes('l3-persona');
    });
    renderMemories();
  } catch (e2) {
    if (e2.name !== 'AbortError') toast(t('tab.memorie.error', { message: e2.message }));
  }
}

// ── event delegation ──────────────────────────────────────────────────────
function handleClick(e) {
  const ask = e.target.closest('[data-ask]');
  if (ask) { import('../dock.js').then(m => m.askDock(ask.dataset.ask)); return; }
  const lvl = e.target.closest('.mm-lvl[data-layer]');
  if (lvl) {
    // Re-clicking the open level closes it: it is the same discipline as the Journal
    // filters, and the only way back to "nothing open" without an extra
    // close command.
    openLayer = openLayer === lvl.dataset.layer ? null : lvl.dataset.layer;
    renderPyramid();
    renderLayerBody();
    return;
  }

  const chip = e.target.closest('.mm-chip--filter');
  if (chip) {
    currentFilter = chip.dataset.filter;
    renderChips();
    renderMemories();
    return;
  }

  if (e.target.closest('#mem-add')) { openAddModal(); return; }

  const btn = e.target.closest('[data-action]');
  if (!btn) return;
  // Conflicts before CRUD: `cf-collapse` and `del` are two different
  // destructive actions, and routing them through the same `if` branch is how one
  // day the wrong one gets executed.
  if (btn.dataset.action === 'cf-toggle') {
    conflictsOpen = !conflictsOpen;
    renderConflicts();
    return;
  }
  if (btn.dataset.action === 'cf-retry') { loadConflicts(); return; }
  if (btn.dataset.action === 'cf-collapse') { openCollapseModal(btn.dataset.key); return; }
  if (btn.dataset.action === 'cf-split') { openSplitModal(btn.dataset.key); return; }
  if (btn.dataset.action === 'rv-toggle') { reviewOpen = !reviewOpen; renderReview(); return; }
  if (btn.dataset.action === 'rv-retry') { loadReview(); return; }
  if (btn.dataset.action === 'st-toggle') { staleOpen = !staleOpen; renderStale(); return; }
  if (btn.dataset.action === 'st-retry') { loadStale(); return; }
  if (btn.dataset.action === 'st-yes') { answerStale(btn.dataset.id, 'yes'); return; }
  if (btn.dataset.action === 'st-no') { answerStale(btn.dataset.id, 'no'); return; }
  if (btn.dataset.action === 'st-later') { answerStale(btn.dataset.id, 'later'); return; }
  if (btn.dataset.action === 'pp-toggle') { proposalsOpen = !proposalsOpen; renderProposals(); return; }
  if (btn.dataset.action === 'pp-retry') { loadProposals(); return; }
  if (btn.dataset.action === 'pp-more') { loadProposals(true); return; }
  if (btn.dataset.action === 'pp-yes') { decideProposals([btn.dataset.id], 'confirm'); return; }
  if (btn.dataset.action === 'pp-no') { decideProposals([btn.dataset.id], 'reject'); return; }
  if (btn.dataset.action === 'pp-doc-yes') { decideDocument(btn.dataset.key, 'confirm'); return; }
  if (btn.dataset.action === 'pp-doc-no') { decideDocument(btn.dataset.key, 'reject'); return; }
  if (btn.dataset.action === 'src') { openProvenance(btn.dataset.id); return; }
  if (btn.dataset.action === 'confirm') { doConfirm(btn.dataset.id); return; }
  if (btn.dataset.action === 'outdated') { doOutdated(btn.dataset.id); return; }
  if (btn.dataset.action === 'usedoc') { openUseDocModal(btn.dataset.id); return; }
  if (btn.dataset.action === 'edit') { const m = findMem(btn.dataset.id); openEditModal(btn.dataset.id, m ? (m.memory || m.text || '') : ''); return; }
  if (btn.dataset.action === 'del') { doDelete(btn.dataset.id); return; }
}

// ── CRUD ─────────────────────────────────────────────────────────────────────
/* The form's categories are the install's own list (ERI_CATEGORIES, SPEC §950), not those present in the archive: here you choose what to
 * write, and offering as an option a category that an ingest invented once
 * would turn it into a convention. */
/* The list is the install's own (ERI_CATEGORIES, via GET /v1/capabilities; the five generic buckets without it). */
const categoryOptions = () => Caps.categories();

function openAddModal() {
  const bk = modal(`
    <h2 id="add-mem-title" class="mm-modal-title">${escHtml(t('tab.memorie.new_title'))}</h2>
    <textarea id="mm-add-text" rows="4" class="mm-modal-text"
              placeholder="${escHtml(t('tab.memorie.text_placeholder'))}"
              aria-label="${escHtml(t('tab.memorie.text_label'))}"></textarea>
    <div class="mm-modal-row">
      <select id="mm-add-cat" aria-label="${escHtml(t('tab.memorie.category_label'))}">
        <option value="">${escHtml(t('tab.memorie.category_none'))}</option>
        ${categoryOptions().map(c => `<option value="${escHtml(c)}">${escHtml(c)}</option>`).join('')}
      </select>
      <input id="mm-add-proj" placeholder="${escHtml(t('tab.memorie.project_placeholder'))}"
             aria-label="${escHtml(t('tab.memorie.project_label'))}">
    </div>
    <input id="mm-add-tags" class="mm-modal-full"
           placeholder="${escHtml(t('tab.memorie.tags_placeholder'))}"
           aria-label="${escHtml(t('tab.memorie.tags_label'))}">
    <div class="mm-modal-actions">
      <button class="btn" data-action="add-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="add-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'add-mem-title');
  setTimeout(() => bk.querySelector('#mm-add-text').focus(), 50);
  bk.addEventListener('click', async e2 => {
    if (e2.target.dataset.action === 'add-cancel') { bk.remove(); return; }
    if (e2.target.dataset.action === 'add-save') {
      const content = bk.querySelector('#mm-add-text').value.trim();
      if (!content) return;
      const category = bk.querySelector('#mm-add-cat').value || null;
      const project = bk.querySelector('#mm-add-proj').value.trim() || null;
      const tags = bk.querySelector('#mm-add-tags').value.split(',').map(x => x.trim()).filter(Boolean);
      try {
        await api('/v1/memories/', {
          body: { messages: [{ role: 'user', content }], user_id: state.user,
                  category, project, tags, metadata: { source: 'manual', source_ui: 'dashboard' } }
        });
        bk.remove();
        toast(t('tab.memorie.saved'));
        await load();
      } catch (err) { toast(t('tab.memorie.error', { message: errMessage(err) })); }
    }
  });
}

function openEditModal(id, text) {
  // `text` comes from a dataset: `getAttribute` has already decoded the entities,
  // so it is raw text and must be re-escaped to go back into the markup.
  const bk = modal(`
    <h2 id="edit-mem-title" class="mm-modal-title">${escHtml(t('tab.memorie.edit_title'))}</h2>
    <textarea id="edit-text" rows="5" class="mm-modal-text mm-modal-text--tall"
              aria-label="${escHtml(t('tab.memorie.text_label'))}">${escHtml(text)}</textarea>
    <div class="mm-modal-actions">
      <button class="btn" data-action="edit-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="edit-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'edit-mem-title');
  setTimeout(() => bk.querySelector('#edit-text').focus(), 50);
  bk.addEventListener('click', async e2 => {
    if (e2.target.dataset.action === 'edit-cancel') { bk.remove(); return; }
    if (e2.target.dataset.action === 'edit-save') {
      const content = bk.querySelector('#edit-text').value.trim();
      if (!content) return;
      try {
        // «Correggi»: the person wrote it, so it becomes stated and confirmed (SPEC §166)
        await api(`/v1/memories/${id}`, { method: 'PATCH', body: { memory: content, confirm: true }, archive: state.user });
        bk.remove();
        toast(t('tab.memorie.updated'));
        await load();
      } catch (err) { toast(t('tab.memorie.error', { message: errMessage(err) })); }
    }
  });
}

async function doDelete(id) {
  if (!confirm(t('tab.memorie.delete_confirm'))) return;
  try {
    await api(`/v1/memories/${id}`, { method: 'DELETE', archive: state.user });
    toast(t('tab.memorie.deleted'));
    await load();
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

// ── SPEC §166: provenance, «Da rivedere», review actions ────────────────────

function findMem(id) {
  const k = String(id);
  return [...viewSet, ...allMems, ...(review || [])].find(m => String(m.id) === k) || null;
}

async function loadReview() {
  review = null; reviewErr = null;
  renderReview();
  try {
    const data = await api(`/v1/memories/review?user_id=${encodeURIComponent(state.user)}`);
    review = MR.sortReview(data.results || []);
  } catch (e) {
    reviewErr = e.message;
  }
  renderReview();
}

function renderReview() {
  const el = root && root.querySelector('#mem-review');
  if (!el) return;
  const nConf = (review || []).filter(m => MR.provOf(m).status === 'conflict').length;
  let stato = 'wait', sub = t('tab.memorie.review.loading');
  if (reviewErr) { stato = 'err'; sub = t('tab.memorie.review.error', { message: reviewErr }); }
  else if (review && review.length) {
    stato = 'warn';
    sub = t('tab.memorie.review.summary', { count: review.length })
      + (nConf ? ' · ' + t('tab.memorie.review.conflicts', { count: nConf }) : '');
  } else if (review) { stato = 'ok'; sub = t('tab.memorie.review.clean'); }
  const apribile = !!(review && review.length) || !!reviewErr;
  const open = reviewOpen && apribile;
  const head = `<button type="button" class="mm-cf-head" data-action="rv-toggle"
        aria-expanded="${open ? 'true' : 'false'}" aria-controls="mem-rv-body" ${apribile ? '' : 'disabled'}>
      <span class="mm-cf-dot mm-cf-dot--${escHtml(stato)}" aria-hidden="true"></span>
      <span class="mm-cf-title">${escHtml(t('tab.memorie.review.title'))}</span>
      <span class="mm-cf-sub">${escHtml(sub)}</span>
    </button>`;
  let body = '';
  if (reviewErr) {
    body = `<div class="mm-cf-errbox"><button type="button" class="btn btn-sm" data-action="rv-retry">${escHtml(t('tab.memorie.conflicts.retry'))}</button></div>`;
  } else if (review && review.length) {
    body = `<p class="mm-cf-intro">${escHtml(t('tab.memorie.review.intro'))}</p>`
      + '<div class="mm-list">' + review.map(rowHtml).join('') + '</div>';
  }
  el.innerHTML = head + `<div id="mem-rv-body" class="mm-cf-body"${open ? '' : ' hidden'}>` + body + '</div>';
}

// ── B4: «is this still true?» ───────────────────────────────────────────────
async function loadStale() {
  stale = null; staleErr = null;
  renderStale();
  try {
    const data = await api(`/v1/memories/stale?user_id=${encodeURIComponent(state.user)}`);
    stale = MP.normalizeStale(data);
  } catch (e) {
    staleErr = e.message;
  }
  renderStale();
}

function renderStale() {
  const el = root && root.querySelector('#mem-stale');
  if (!el) return;
  const cards = stale ? stale.cards : [];
  let stato = 'wait', sub = t('tab.memorie.stale.loading');
  if (staleErr) { stato = 'err'; sub = t('tab.memorie.stale.error', { message: staleErr }); }
  else if (stale && cards.length) { stato = 'warn'; sub = t('tab.memorie.stale.summary', { count: stale.pending }); }
  else if (stale) { stato = 'ok'; sub = t('tab.memorie.stale.clean'); }
  const apribile = !!cards.length || !!staleErr;
  const open = staleOpen && apribile;
  const head = `<button type="button" class="mm-cf-head" data-action="st-toggle"
        aria-expanded="${open ? 'true' : 'false'}" aria-controls="mem-st-body" ${apribile ? '' : 'disabled'}>
      <span class="mm-cf-dot mm-cf-dot--${escHtml(stato)}" aria-hidden="true"></span>
      <span class="mm-cf-title">${escHtml(t('tab.memorie.stale.title'))}</span>
      <span class="mm-cf-sub">${escHtml(sub)}</span>
    </button>`;
  let body = '';
  if (staleErr) {
    body = `<div class="mm-cf-errbox"><button type="button" class="btn btn-sm" data-action="st-retry">${escHtml(t('tab.memorie.conflicts.retry'))}</button></div>`;
  } else if (cards.length) {
    body = `<p class="mm-cf-intro">${escHtml(t('tab.memorie.stale.intro'))}</p>` + cards.map(c => `<div class="mm-row">
      <div class="mm-text">${escHtml(c.memory)}</div>
      <div class="mm-meta">${escHtml(t('tab.memorie.stale.last_evidence', { date: c.last_evidence_at || '—' }))}</div>
      <div class="mm-actions">
        <button type="button" class="btn btn-sm btn--primary" data-action="st-yes" data-id="${escHtml(c.id)}">${escHtml(t('tab.memorie.stale.yes'))}</button>
        <button type="button" class="btn btn-sm" data-action="st-no" data-id="${escHtml(c.id)}">${escHtml(t('tab.memorie.stale.no'))}</button>
        <button type="button" class="btn btn-sm" data-action="st-later" data-id="${escHtml(c.id)}">${escHtml(t('tab.memorie.stale.later'))}</button>
      </div></div>`).join('');
  }
  el.innerHTML = head + `<div id="mem-st-body" class="mm-cf-body"${open ? '' : ' hidden'}>` + body + '</div>';
}

async function answerStale(id, answer) {
  try {
    await api(`/v1/memories/${encodeURIComponent(id)}/still-true`, { body: { answer }, archive: state.user });
    toast(t('tab.memorie.stale.done'));
    await load();
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

// ── B3: proposals from documents ─────────────────────────────────────────────
async function loadProposals(all = false) {
  proposals = null; proposalsErr = null;
  renderProposals();
  try {
    const data = await api(`/v1/memory-proposals/queue?user_id=${encodeURIComponent(state.user)}${all ? '&all=true' : ''}`);
    proposals = MP.normalizeQueue(data);
  } catch (e) {
    proposalsErr = e.message;
  }
  renderProposals();
}

function proposalRowHtml(p) {
  const about = MP.aboutOf(p);
  const aboutHtml = about ? escHtml(t('tab.memorie.proposals.about', { name: about })) + ' · ' : '';
  const quoteHtml = p.evidence ? `<blockquote class="mm-cf-text">${escHtml(p.evidence)}</blockquote>` : '';
  return `<div class="mm-row" data-prop="${escHtml(p.id)}">
    <div class="mm-text">${escHtml(p.fact)}</div>
    <div class="mm-meta">${aboutHtml}${escHtml(t(MP.reasonKey(p.reason)))}</div>
    ${quoteHtml}
    <div class="mm-actions">
      <button type="button" class="btn btn-sm btn--primary" data-action="pp-yes" data-id="${escHtml(p.id)}">${escHtml(t('tab.memorie.proposals.yes'))}</button>
      <button type="button" class="btn btn-sm" data-action="pp-no" data-id="${escHtml(p.id)}">${escHtml(t('tab.memorie.proposals.no'))}</button>
    </div></div>`;
}

function renderProposals() {
  const el = root && root.querySelector('#mem-proposals');
  if (!el) return;
  const q = proposals;
  const n = q ? q.documents.length : 0;
  let stato = 'wait', sub = t('tab.memorie.proposals.loading');
  if (proposalsErr) { stato = 'err'; sub = t('tab.memorie.proposals.error', { message: proposalsErr }); }
  else if (q && n) { stato = 'warn'; sub = t('tab.memorie.proposals.summary', { count: n, total: q.pendingDocuments }); }
  else if (q && q.pendingDocuments) { stato = 'ok'; sub = t('tab.memorie.proposals.budget_done', { daily: q.daily }); }
  else if (q) { stato = 'ok'; sub = t('tab.memorie.proposals.clean'); }
  const apribile = !!n || !!proposalsErr;
  const open = proposalsOpen && apribile;
  const head = `<button type="button" class="mm-cf-head" data-action="pp-toggle"
        aria-expanded="${open ? 'true' : 'false'}" aria-controls="mem-pp-body" ${apribile ? '' : 'disabled'}>
      <span class="mm-cf-dot mm-cf-dot--${escHtml(stato)}" aria-hidden="true"></span>
      <span class="mm-cf-title">${escHtml(t('tab.memorie.proposals.title'))}</span>
      <span class="mm-cf-sub">${escHtml(sub)}</span>
    </button>`;
  let body = '';
  if (proposalsErr) {
    body = `<div class="mm-cf-errbox"><button type="button" class="btn btn-sm" data-action="pp-retry">${escHtml(t('tab.memorie.conflicts.retry'))}</button></div>`;
  } else if (q && n) {
    const moreHtml = q.pendingDocuments > n
      ? `<button type="button" class="btn btn-sm" data-action="pp-more">${escHtml(t('tab.memorie.proposals.more'))}</button>` : '';
    body = `<p class="mm-cf-intro">${escHtml(t('tab.memorie.proposals.intro'))}</p>`
      + q.documents.map(d => {
        const key = String(d.doc_id || d.proposals[0].id);
        return `<div class="mm-list"><h3 class="mm-cf-title">${escHtml(d.title || t('tab.memorie.proposals.no_title'))}</h3>`
          + d.proposals.map(proposalRowHtml).join('')
          + `<div class="mm-actions">
              <button type="button" class="btn btn-sm btn--primary" data-action="pp-doc-yes" data-key="${escHtml(key)}">${escHtml(t('tab.memorie.proposals.doc_yes'))}</button>
              <button type="button" class="btn btn-sm" data-action="pp-doc-no" data-key="${escHtml(key)}">${escHtml(t('tab.memorie.proposals.doc_no'))}</button>
            </div></div>`;
      }).join('')
      + moreHtml;
  }
  el.innerHTML = head + `<div id="mem-pp-body" class="mm-cf-body"${open ? '' : ' hidden'}>` + body + '</div>';
}

async function decideProposals(ids, verb) {
  try {
    for (const id of ids) {
      await api(`/v1/memory-proposals/${encodeURIComponent(id)}/${verb}`, { method: 'POST', archive: state.user });
    }
    toast(t(verb === 'confirm' ? 'tab.memorie.proposals.confirmed' : 'tab.memorie.proposals.rejected'));
    if (proposals) proposals = MP.withoutProposals(proposals, ids);
    renderProposals();
    if (verb === 'confirm') await load();
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

async function decideDocument(key, verb) {
  const d = proposals && proposals.documents.find(x => String(x.doc_id || x.proposals[0].id) === String(key));
  if (!d) return;
  if (verb === 'confirm' && d.doc_id) {
    try {
      await api('/v1/memory-proposals/confirm-doc', { body: { user_id: state.user, doc_id: d.doc_id }, archive: state.user });
      toast(t('tab.memorie.proposals.confirmed'));
      proposals = MP.withoutProposals(proposals, d.proposals.map(p => p.id));
      renderProposals();
      await load();
    } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
    return;
  }
  await decideProposals(d.proposals.map(p => p.id), verb);
}

/** A memory changed in place: every list that shows it, without a reload. */
function replaceMem(id, next) {
  const k = String(id);
  const swap = list => list.map(m => (String(m.id) === k ? next : m));
  allMems = swap(allMems); l1 = swap(l1); viewSet = swap(viewSet);
  if (review) review = review.filter(m => String(m.id) !== k || MR.provOf(next).needs_review);
  renderMemories();
  renderReview();
}

async function doConfirm(id) {
  const m = findMem(id);
  try {
    const res = await api(`/v1/memories/${encodeURIComponent(id)}/confirm`, { method: 'POST', archive: state.user });
    toast(t('tab.memorie.confirmed'));
    if (m) replaceMem(id, res && res.provenance ? { ...m, provenance: res.provenance } : MR.afterConfirm(m));
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

// «Vecchio» (SPEC §220): retired, not deleted; it leaves the lists and «Da rivedere»
async function doOutdated(id) {
  try {
    await api(`/v1/memories/${encodeURIComponent(id)}/outdated`, { method: 'POST', archive: state.user });
    toast(t('tab.memorie.outdated_done'));
    await load();
  } catch (e) { toast(t('tab.memorie.error', { message: errMessage(e) })); }
}

function openUseDocModal(id) {
  const m = findMem(id);
  const cf = m && MR.conflictInfo(m);
  if (!cf) return;
  const bk = modal(`
    <h2 id="mm-ud-title" class="mm-modal-title">${escHtml(t('tab.memorie.use_document_title'))}</h2>
    <p class="mm-cf-modal-intro">${escHtml(t(cf.page ? 'tab.memorie.use_document_intro_page' : 'tab.memorie.use_document_intro',
      { title: cf.title, page: cf.page, mine: cf.mine, theirs: cf.theirs }))}</p>`
    + (cf.snippet ? `<p class="mm-cf-text mm-ud-snippet">${escHtml(cf.snippet)}</p>` : '') + `
    <div class="mm-cf-error" id="cf-err" hidden></div>
    <div class="mm-modal-actions">
      <button class="btn" data-action="ud-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="ud-do">${escHtml(t('tab.memorie.use_document'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'mm-ud-title');
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'ud-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'ud-do') return;
    try {
      const res = await api(`/v1/memories/${encodeURIComponent(id)}/use-document`,
        { body: { doc_id: cf.docId }, archive: state.user });
      bk.remove();
      toast(t('tab.memorie.updated'));
      replaceMem(id, { ...m, memory: res.memory || m.memory, provenance: { ...MR.provOf(m), kind: 'document',
        doc_id: cf.docId, title: cf.title, page: cf.page || undefined, conflicts: [], status: 'confirmed',
        confirmed_at: new Date().toISOString(), needs_review: false } });
    } catch (err) { showModalError(bk, errMessage(err)); }
  });
}

/** The source chip: the document at its page, or the conversation the fact came from. */
async function openProvenance(id) {
  const m = findMem(id);
  const open = m && MR.sourceChip(m).open;
  if (!open) return;
  if (open.conversation) {
    const chat = await import('./chat.js');
    chat.openLater?.({ conversation: open.conversation });
    const app = await import('../app.js');
    app.showTab('chat');
    return;
  }
  const doc = open.doc;
  const bk = modal('<h2 id="mm-src-h" class="mm-modal-title">' + escHtml(doc.title || doc.docId) + '</h2>'
    + '<div class="chat-src-doc" aria-busy="true">…</div>'
    + '<div class="mm-modal-actions"><button type="button" class="btn" data-close>' + escHtml(t('common.close')) + '</button></div>');
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'mm-src-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  const box = bk.querySelector('.chat-src-doc');
  try {
    // the RAG tab's own route (/rag/document): the chunks, the page and quote marked
    const q = new URLSearchParams({ doc_id: doc.docId, user_id: doc.userId || state.user });
    if (doc.source) q.set('source', doc.source);
    const r = await fetch(`${RAG}/document?` + q.toString());
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const res = await r.json();
    const chunks = Array.isArray(res?.chunks) ? res.chunks : [];
    if (!chunks.some(c => String(c?.text || '').trim())) box.textContent = t('tab.memorie.prov.doc_empty');
    else {
      const view = sourceDocHtml(chunks, { page: doc.page, quote: doc.quote });
      box.innerHTML = view.html;
      if (view.page) {
        const where = document.createElement('p');
        where.className = 'mm-cf-hint';
        where.textContent = t('tab.memorie.prov.page', { n: view.page });
        box.before(where);
      }
      const hit = box.querySelector('mark') || box.querySelector('.chat-src-chunk--hit');
      if (hit) requestAnimationFrame(() => hit.scrollIntoView({ block: 'center' }));
    }
  } catch (e) {
    box.textContent = t('tab.memorie.error', { message: errMessage(e) });
  }
  box.removeAttribute('aria-busy');
}
