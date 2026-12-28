// SPDX-License-Identifier: MPL-2.0
/**
 * Proposals about people (roadmap C3) on the screens: the block on a contact's page (opt this contact in, its proposals, the
 * settings) and the list on Today. Nothing is ever sent from here: a proposal is dismissed or put off, and that is all.
 *
 * `personHtml`, `settingsHtml` and `todayHtml` are pure (tested with the real catalogs); `mountPerson` and `mountToday` are the
 * thin controllers. A server that does not have the feature (or a work space) makes the block disappear instead of failing.
 */
import { escHtml } from './views.js';
import * as P from './proactive.js';

// `extra` is attributes the callers built from escaped values (data-id, disabled): concatenated, never interpolated into markup.
const btn = (cls, act, label, extra = '') => '<button type="button" class="' + escHtml(cls) + '" data-prop="' + escHtml(act) + '" ' + extra + '>' + escHtml(label) + '</button>';
const kindLabel = (h, k) => h.t(`tab.crm.prop_kind_${k}`, null, k);

function dayText(h, iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
  return m ? h.d(new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])), { dateStyle: 'medium', timeZone: 'UTC' }) : '';
}

/** One proposal: what kind, when, how it was answered, and (only while it waits) the two answers. */
function rowHtml(h, r, withName) {
  const open = r.state === P.OPEN_STATE;
  const whoHtml = withName ? `<strong>${escHtml(r.name)}</strong> ` : '';
  const laterHtml = btn('cr-btn cr-btn--sm', 'later', h.t('tab.crm.prop_later'), `data-id="${escHtml(r.id)}"`);
  const dismissHtml = btn('cr-btn cr-btn--sm', 'dismiss', h.t('tab.crm.prop_dismiss'), `data-id="${escHtml(r.id)}"`);
  const actsHtml = open ? `<span class="cr-rel-acts">${laterHtml} ${dismissHtml}</span>` : '';
  return `<li class="cr-rel-item"><span>${whoHtml}<span class="cr-chip">${escHtml(kindLabel(h, r.kind))}</span>
    <span class="cr-hint">${escHtml(dayText(h, r.day))} · ${escHtml(h.t(`tab.crm.prop_state_${r.state}`, null, r.state))}</span></span>${actsHtml}</li>`;
}

const kindBoxesHtml = (h, on) => P.KINDS.map((k) => {
  const checked = on.includes(k);
  return `<label class="cr-merge-opt"><input type="checkbox" name="kind-${escHtml(k)}" value="${escHtml(k)}"${checked ? ' checked' : ''}>
  <span>${escHtml(kindLabel(h, k))}</span></label>`;
}).join('');

/** The settings of the whole feature: quiet hours, the daily ceiling, how early a birthday is proposed, and the off switch. */
export function settingsHtml(h, v) {
  const p = v.prefs;
  const lim = p.limits || {};
  const mx = lim.max_per_day || { min: 1, max: 2 };
  const ld = lim.birthday_lead_days || { min: 1, max: 14 };
  const saveHtml = btn('cr-btn cr-btn--pri', 'save-settings', h.t('tab.crm.pim_save'), 'data-submit');
  const offHtml = btn('cr-btn', 'turn-off', h.t('tab.crm.prop_turn_off'));
  return `<details class="cr-pim-more" id="cr-prop-set"><summary>${escHtml(h.t('tab.crm.prop_settings'))}</summary>
    <form class="cr-pim-form" data-prop-form="settings" aria-label="${escHtml(h.t('tab.crm.prop_settings'))}">
      <label>${escHtml(h.t('tab.crm.prop_quiet_start'))}<input type="time" name="quiet_start" value="${escHtml(p.quiet_start)}" required></label>
      <label>${escHtml(h.t('tab.crm.prop_quiet_end'))}<input type="time" name="quiet_end" value="${escHtml(p.quiet_end)}" required></label>
      <label>${escHtml(h.t('tab.crm.prop_max_day'))}<input type="number" name="max_per_day" min="${escHtml(mx.min)}" max="${escHtml(mx.max)}" value="${escHtml(p.max_per_day)}" required></label>
      <label>${escHtml(h.t('tab.crm.prop_lead'))}<input type="number" name="birthday_lead_days" min="${escHtml(ld.min)}" max="${escHtml(ld.max)}" value="${escHtml(p.birthday_lead_days)}" required></label>
      <div class="cr-pim-formacts">${saveHtml} ${offHtml}</div></form></details>`;
}

/** The block of a contact's page. `v`: {prefs, rows (all), id, error, busy}. */
export function personHtml(h, v) {
  const errHtml = v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : '';
  const wrap = (innerHtml) => `<section class="cr-block cr-pim" id="cr-prop" aria-labelledby="cr-prop-h"><div class="cr-pim-head"><h3 class="cr-label" id="cr-prop-h">${escHtml(h.t('tab.crm.prop_title'))}</h3></div>
    <p class="cr-hint">${escHtml(h.t('tab.crm.prop_hint'))}</p>${innerHtml}${errHtml}</section>`;
  if (!v.prefs.enabled) {
    const onHtml = btn('cr-btn cr-btn--pri', 'turn-on', h.t('tab.crm.prop_turn_on'), v.busy ? 'disabled' : '');
    return wrap(`<p>${escHtml(h.t('tab.crm.prop_off'))}</p>${onHtml}`);
  }
  const lim = P.cadenceLimits(v.prefs);
  const boxesHtml = kindBoxesHtml(h, (P.entryFor(v.prefs, v.id) || { kinds: P.KINDS }).kinds);
  const mine = P.entryFor(v.prefs, v.id);
  const saveHtml = btn('cr-btn cr-btn--pri', 'save-person', h.t(mine ? 'tab.crm.pim_save' : 'tab.crm.prop_opt_in'), `data-submit${v.busy ? ' disabled' : ''}`);
  const outHtml = mine ? btn('cr-btn', 'opt-out', h.t('tab.crm.prop_opt_out'), v.busy ? 'disabled' : '') : '';
  const formHtml = `<form class="cr-pim-form" data-prop-form="person" aria-label="${escHtml(h.t('tab.crm.prop_form'))}">
      <label>${escHtml(h.t('tab.crm.prop_cadence'))}<input type="number" name="cadence" min="${escHtml(lim.min)}" max="${escHtml(lim.max)}" value="${escHtml(mine ? mine.cadence : lim.def)}" required></label>
      <fieldset class="cr-merge-grp"><legend>${escHtml(h.t('tab.crm.prop_kinds'))}</legend>${boxesHtml}</fieldset>
      <div class="cr-pim-formacts">${saveHtml} ${outHtml}</div></form>`;
  const mineRows = P.forPerson(v.rows, v.id);
  const rowsHtml = mineRows.map((r) => rowHtml(h, r, false)).join('');
  const listHtml = mine ? (mineRows.length ? `<ul class="cr-rel-list">${rowsHtml}</ul>` : `<p class="cr-none">${escHtml(h.t('tab.crm.prop_none'))}</p>`) : '';
  const setHtml = settingsHtml(h, v);
  return wrap(`${listHtml}${formHtml}${setHtml}`);
}

/** The list on Today. `v`: {rows: todayRows(), error}. Empty when there is nothing to answer. */
export function todayHtml(h, v) {
  if (!v.rows.length && !v.error) return '';
  const rowsHtml = v.rows.map((r) => rowHtml(h, r, true)).join('');
  const errHtml = v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : '';
  return `<article class="card oggi-card" aria-labelledby="oggi-prop-h"><div class="oggi-card-h"><span class="oggi-card-t oggi-card-t--static" id="oggi-prop-h">${escHtml(h.t('tab.crm.prop_today_title'))}</span>
    <span class="oggi-card-m">${escHtml(h.n(v.rows.length))}</span></div>
    <div class="oggi-card-b"><p class="cr-hint">${escHtml(h.t('tab.crm.prop_today_hint'))}</p>
    <ul class="cr-rel-list">${rowsHtml}</ul>${errHtml}</div></article>`;
}

function formValues(host, name) {
  const f = host.querySelector(`[data-prop-form="${name}"]`);
  const o = { kinds: [] };
  if (!f) return o;
  for (const el of f.querySelectorAll('input[name]')) {
    if (el.type === 'checkbox') { if (el.checked) o.kinds.push(el.value); } else o[el.name] = el.value;
  }
  return o;
}

/** The text of a failure: a refusal worth saying in words, else the server's own message. */
const errText = (h, err) => { const k = P.errorKey(err); return k ? h.t(k) : h.err(err); };

/**
 * The block on a contact's page.
 * @param host  the element that holds it; stays empty (hidden) while the feature is absent
 * @param o     {source, h, id, isCurrent}
 */
export function mountPerson(host, o) {
  const { source: src, h, id } = o;
  const st = { prefs: null, rows: [], error: '', busy: false };
  const alive = () => (o.isCurrent ? o.isCurrent() : true);
  const draw = () => { host.hidden = !st.prefs; host.innerHTML = st.prefs ? personHtml(h, { prefs: st.prefs, rows: st.rows, id, error: st.error, busy: st.busy }) : ''; };
  async function load() {
    try {
      const [prefs, props] = await Promise.all([src.proactivePrefs(), src.proactiveProposals()]);
      if (!alive()) return;
      st.prefs = prefs; st.rows = props.proposals || []; st.error = '';
    } catch (e) {
      if (!alive()) return;
      st.prefs = P.absent(e) ? null : st.prefs; st.error = P.absent(e) ? '' : errText(h, e);
    }
    draw();
  }
  async function write(fn) {
    st.busy = true; draw();
    try { st.prefs = await fn(); st.error = ''; } catch (e) { st.error = errText(h, e); }
    st.busy = false; draw();
  }
  const onClick = async (e) => {
    const b = e.target.closest('[data-prop]');
    if (!b || !host.contains(b)) return;
    const a = b.dataset.prop;
    if (a === 'turn-on') { await write(() => src.putProactivePrefs({ enabled: true })); return; }
    if (a === 'turn-off') { await write(() => src.putProactivePrefs({ enabled: false })); return; }
    if (a === 'save-person') {
      e.preventDefault();
      const body = P.optInBody(id, formValues(host, 'person'), st.prefs);
      if (!body) { st.error = h.t('tab.crm.prop_need_kind'); draw(); return; }
      await write(() => src.putProactivePrefs(body)); return;
    }
    if (a === 'opt-out') { await write(() => src.putProactivePrefs(P.optOutBody(id))); return; }
    if (a === 'save-settings') {
      e.preventDefault();
      const body = P.settingsBody(formValues(host, 'settings'), st.prefs);
      if (!body) { st.error = h.t('tab.crm.prop_bad_settings'); draw(); return; }
      await write(() => src.putProactivePrefs(body)); return;
    }
    if (a === 'later' || a === 'dismiss') {
      try { await (a === 'later' ? src.snoozeProposal(b.dataset.id, P.SNOOZE_DAYS) : src.dismissProposal(b.dataset.id)); st.error = ''; } catch (err) { st.error = errText(h, err); }
      await load();
    }
  };
  const onSubmit = (e) => { const f = e.target.closest('[data-prop-form]'); if (f) { e.preventDefault(); const sub = f.querySelector('[data-submit]'); if (sub) sub.click(); } };
  host.hidden = true;
  host.addEventListener('click', onClick);
  host.addEventListener('submit', onSubmit);
  load();
  return { reload: load, destroy() { host.removeEventListener('click', onClick); host.removeEventListener('submit', onSubmit); } };
}

/**
 * The list on Today.
 * @param o  {source, h, people: [{id,name}], today (YYYY-MM-DD), open?()}
 */
export function mountToday(host, o) {
  const { source: src, h } = o;
  const st = { rows: [], error: '' };
  const draw = () => { const html = todayHtml(h, st); host.hidden = !html; host.innerHTML = html; };
  async function load() {
    try {
      const prefs = await src.proactivePrefs();
      if (!prefs.enabled) { st.rows = []; st.error = ''; draw(); return; }
      const r = await src.proactiveProposals();
      st.rows = P.todayRows(r.proposals || [], o.people, o.today); st.error = '';
    } catch (e) { st.rows = []; st.error = P.absent(e) ? '' : errText(h, e); }
    draw();
  }
  const onClick = async (e) => {
    const b = e.target.closest('[data-prop]');
    if (!b || !host.contains(b)) return;
    try { await (b.dataset.prop === 'later' ? src.snoozeProposal(b.dataset.id, P.SNOOZE_DAYS) : src.dismissProposal(b.dataset.id)); } catch (err) { st.error = errText(h, err); }
    await load();
  };
  host.hidden = true;
  host.addEventListener('click', onClick);
  load();
  return { reload: load, destroy() { host.removeEventListener('click', onClick); } };
}
