// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "To tidy" section (SPEC §999.5): the decision cards (one at a time, one question, one tap) and the weekly
 * «sistemiamo» session (a few minutes, a timer, one step at a time). The server decides and validates everything again; this file
 * asks and says why it failed. Every interpolation goes through escHtml; labels through t(). File and folder names are content:
 * never t(), always escHtml.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as F from './filing-model.js';
import { policyUrl } from './organisation-model.js';

async function api(url, opts = {}) {
  try {
    const r = await fetch(url, { ...opts, headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}) } });
    const body = await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, body, code: body?.error?.code || '' };
  } catch { return { ok: false, status: 0, body: null, code: '' }; }
}

export function mountTidy(host) {
  const S = { warned: false, dead: false, cards: [], counts: {}, view: null, picking: false, policies: {}, query: '', anyway: false, session: null, waiting: {}, minutes: 5, tick: null, seconds: 0, busy: false };

  const fail = r => toast(t(F.errorKey(r.status, r.code)));
  const btn = (act, label, extraHtml = '') => `<button type="button" data-act="${escHtml(act)}"${extraHtml}>${escHtml(t(label))}</button>`;

  async function load() {
    host.innerHTML = `<div class="ef-empty">${escHtml(t('tab.files.loading'))}</div>`;
    const [c, s] = await Promise.all([api(F.CARDS_URL), api(F.SESSION_URL)]);
    if (S.dead) return;
    if (!c.ok) { host.innerHTML = `<div class="ef-empty">${escHtml(t(F.errorKey(c.status, c.code)))}</div>`; return; }
    S.cards = (c.body.cards || []).map(F.cardView).filter(Boolean);
    S.counts = c.body.counts || {};
    S.waiting = s.ok ? (s.body.waiting || {}) : {};
    S.minutes = s.ok ? (s.body.minutes || 5) : 5;
    S.session = s.ok && s.body.session ? F.stepView(s.body.session) : null;
    S.view = S.cards[0] || null; S.picking = false; S.anyway = false; S.warned = false;
    render();
  }

  // ---- cards --------------------------------------------------------------------------------------------------------------

  async function answerCard(action, pick = null) {
    const v = S.view;
    if (!v || S.busy) return;
    S.busy = true;
    const r = await api(F.cardUrl(v.id, action), { method: 'POST', body: JSON.stringify(F.cardBody(v, action, pick, S.anyway)) });
    S.busy = false;
    if (S.dead) return;
    if (r.ok) { toast(t(action === 'approve' || action === 'other' ? 'tab.files.tidy_moved' : 'tab.files.tidy_ok')); load(); return; }
    fail(r);
    if (r.code === 'filing.sensitive_shared') { S.anyway = false; S.warned = true; render(); return; }
    if (['filing.bad_nonce', 'filing.not_open', 'filing.no_such_card', 'filing.folder_gone'].includes(r.code)) load();
  }

  async function openPicker() {
    const v = S.view;
    const spaces = [...new Set([v.space, ...v.others.map(o => o.space), ...v.anyway.map(o => o.space)].filter(Boolean))];
    const got = await Promise.all(spaces.filter(s => !S.policies[s]).map(async s => [s, await api(policyUrl(s))]));
    if (S.dead) return;
    for (const [s, r] of got) if (r.ok && r.body?.policy) S.policies[s] = r.body.policy;
    S.picking = true; S.query = '';
    render();
  }

  function cardHtml() {
    const v = S.view;
    if (!v) return `<div class="ef-empty">${escHtml(t('tab.files.tidy_no_cards'))}</div>`;
    const moreHtml = S.cards.length > 1 ? `<p class="ef-note">${escHtml(t('tab.files.tidy_more', { n: S.cards.length - 1 }))}</p>` : '';
    const warnHtml = v.warning || S.warned ? `<p class="ef-note ef-warn" role="alert">${escHtml(v.warning || t('tab.files.tidy_sensitive'))}</p>` : '';
    const reasonHtml = v.reason ? `<p class="ef-note">${escHtml(v.reason)}</p>` : '';
    const where = v.keepFirst && v.anyway.length ? v.anyway[0] : null;
    const target = where ? where.path : v.path;
    const anyHtml = where || S.warned ? `<label class="ef-acts"><input type="checkbox" data-anyway${S.anyway ? ' checked' : ''}> ${escHtml(t('tab.files.tidy_anyway'))}</label>` : '';
    const keepHtml = btn('keep', 'tab.files.tidy_keep_here');
    const anywayBtnHtml = where ? btn('approve-anyway', 'tab.files.tidy_yes_anyway', S.anyway ? '' : ' disabled') : '';
    const yesHtml = v.keepFirst ? `${keepHtml}${anywayBtnHtml}` : btn('approve', 'tab.files.tidy_yes');
    const elsewhereHtml = btn('other', 'tab.files.tidy_elsewhere');
    const neverHtml = v.keepFirst ? '' : btn('keep', 'tab.files.tidy_never');
    const laterHtml = btn('later', 'tab.files.tidy_later');
    const pickedHtml = S.picking ? pickerHtml() : '';
    return `<div class="ef-card" data-card="${escHtml(v.id)}">
      <h2 class="ef-name">${escHtml(v.name)}</h2>
      <p class="ef-big"><span aria-hidden="true">→</span> ${escHtml(target)}</p>
      ${warnHtml}${reasonHtml}${anyHtml}
      <div class="ef-acts">${yesHtml}${elsewhereHtml}${neverHtml}${laterHtml}</div>
      ${pickedHtml}${moreHtml}</div>`;
  }

  function pickerHtml() {
    const v = S.view;
    const spaces = S.policies;
    const suggested = [...v.others, ...v.anyway];
    const seen = new Set();
    const sugHtml = suggested.filter(o => !seen.has(o.uid) && seen.add(o.uid)).map(o => `<button type="button" data-pick="${escHtml(o.uid)}" data-space="${escHtml(o.space)}">${escHtml(o.path)}</button>`).join('');
    const found = F.folderChoices(spaces, S.query).map(o => `<li><button type="button" data-pick="${escHtml(o.uid)}" data-space="${escHtml(o.space)}">${escHtml(o.path)}</button></li>`).join('');
    return `<div class="ef-pick"><div class="ef-acts">${sugHtml}</div>
      <input type="search" data-q value="${escHtml(S.query)}" placeholder="${escHtml(t('tab.files.tidy_search_ph'))}" aria-label="${escHtml(t('tab.files.tidy_search'))}">
      <ul class="ef-list">${found || `<li class="ef-empty">${escHtml(t('tab.files.tidy_no_folder'))}</li>`}</ul></div>`;
  }

  // ---- the session --------------------------------------------------------------------------------------------------------

  function stopTick() { if (S.tick) { clearInterval(S.tick); S.tick = null; } }
  function startTick() {
    stopTick();
    S.tick = setInterval(() => {
      S.seconds = Math.max(0, S.seconds - 1);
      const el = host.querySelector('[data-clock]');
      if (el) el.textContent = F.clock(S.seconds);
      if (S.seconds === 0) stopTick();
    }, 1000);
  }

  function setSession(step) {
    S.session = step ? F.stepView(step) : null;
    S.seconds = S.session && !S.session.closed ? S.session.seconds : 0;
    if (S.seconds) startTick(); else stopTick();
  }

  async function startSession() {
    const r = await api(F.SESSION_START_URL, { method: 'POST', body: '{}' });
    if (S.dead) return;
    if (!r.ok) { fail(r); return; }
    S.anyway = false;
    setSession(r.body.session);
    render();
  }

  async function answerStep(action) {
    const v = S.session;
    if (!v || v.closed || S.busy) return;
    S.busy = true;
    const sid = v.session;
    const r = await api(F.sessionAnswerUrl(sid), { method: 'POST', body: JSON.stringify(F.answerBody(v, action, S.anyway)) });
    S.busy = false;
    if (S.dead) return;
    if (!r.ok) { fail(r); if (r.status === 404) load(); return; }
    const key = F.outcomeKey(r.body);
    if (key) toast(t(key));
    S.anyway = false;
    if (action === 'stop') { stopTick(); S.session = null; load(); return; }
    setSession(r.body.session);
    render();
  }

  function itemsHtml(v) {
    return `<ul class="ef-list">${v.items.map(i => `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(i.name)}</span>${i.to ? ` <span aria-hidden="true">→</span> <span>${escHtml(i.to)}</span>` : ''}</div></li>`).join('')}</ul>`;
  }

  function stepHtml() {
    const v = S.session;
    if (!v) {
      const w = S.waiting, n = (w.cards || 0) + (w.rules || 0) + (w.audit || 0) + (w.backlog || 0);
      const startBtnHtml = btn('start', 'tab.files.tidy_start');
      const startHtml = n ? `<div class="ef-acts">${startBtnHtml}</div>` : '';
      return `<h2>${escHtml(t('tab.files.tidy_session'))}</h2><p class="ef-note">${escHtml(t(n ? 'tab.files.tidy_session_intro' : 'tab.files.tidy_session_none', { m: S.minutes }))}</p>${startHtml}`;
    }
    const closeHtml = btn('close', 'tab.files.tidy_close');
    if (v.closed) return `<h2>${escHtml(t('tab.files.tidy_session'))}</h2><p class="ef-big">${escHtml(v.message)}</p><div class="ef-acts">${closeHtml}</div>`;
    const clockHtml = `<p class="ef-note" aria-live="off"><span data-clock>${escHtml(F.clock(S.seconds))}</span></p>`;
    const warn = F.needsAnyway(v);
    const anyHtml = warn ? `<p class="ef-note ef-warn" role="alert">${escHtml(t('tab.files.tidy_sensitive'))}</p><label class="ef-acts"><input type="checkbox" data-anyway${S.anyway ? ' checked' : ''}> ${escHtml(t('tab.files.tidy_anyway'))}</label>` : '';
    const lead = {
      card: t('tab.files.tidy_step_card'), group: t('tab.files.tidy_step_group', { n: v.items.length }), backlog: t('tab.files.tidy_step_backlog'),
      rule: t('tab.files.tidy_step_rule', { domain: v.domain || v.correspondent, type: v.docType }), audit: t('tab.files.tidy_step_audit'),
    }[v.kind] || t('tab.files.tidy_step_unknown');
    const folderHtml = v.folder ? `<p class="ef-big"><span aria-hidden="true">→</span> ${escHtml(v.space ? `${v.space} / ${v.folder}` : v.folder)}</p>` : '';
    const reasonHtml = v.reason && !warn ? `<p class="ef-note">${escHtml(v.reason)}</p>` : '';
    const stopHtml = btn('step-stop', 'tab.files.tidy_stop');
    const label = { yes: 'tab.files.tidy_yes', no: 'tab.files.tidy_no', skip: 'tab.files.tidy_skip' };
    const disabled = warn && !S.anyway ? ' disabled' : '';
    const actsHtml = v.actions.map(a => btn(`step-${a}`, label[a], a === 'yes' ? disabled : '')).join('');
    return `<h2>${escHtml(t('tab.files.tidy_session'))}</h2>${clockHtml}<p>${escHtml(lead)}</p>${v.items.length ? itemsHtml(v) : ''}${folderHtml}${reasonHtml}${anyHtml}
      <div class="ef-acts">${actsHtml}${stopHtml}</div>`;
  }

  function render() {
    const counts = S.counts || {};
    const headHtml = `<p class="ef-note">${escHtml(t('tab.files.tidy_intro'))}</p>`;
    host.innerHTML = `${headHtml}${cardHtml()}<hr>${stepHtml()}`;
    if (counts.later) host.insertAdjacentHTML('beforeend', `<p class="ef-note">${escHtml(t('tab.files.tidy_waiting', { n: counts.later }))}</p>`);
    host.onclick = e => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.pick) { answerCard('other', { space: b.dataset.space, uid: b.dataset.pick }); return; }
      switch (b.dataset.act) {
        case 'approve': answerCard('approve'); break;
        case 'approve-anyway': answerCard('other', { space: S.view.anyway[0].space, uid: S.view.anyway[0].uid }); break;
        case 'keep': case 'later': answerCard(b.dataset.act); break;
        case 'other': openPicker(); break;
        case 'start': startSession(); break;
        case 'close': stopTick(); S.session = null; load(); break;
        case 'step-yes': answerStep('yes'); break;
        case 'step-no': answerStep('no'); break;
        case 'step-skip': answerStep('skip'); break;
        case 'step-stop': answerStep('stop'); break;
        default: break;
      }
    };
    host.onchange = e => { if (e.target.closest('input[data-anyway]')) { S.anyway = e.target.checked; render(); } };
    host.oninput = e => { const q = e.target.closest('input[data-q]'); if (q) { S.query = q.value; const pos = q.selectionStart; render(); const nq = host.querySelector('input[data-q]'); if (nq) { nq.focus(); nq.setSelectionRange(pos, pos); } } };
  }

  load();
  return { destroy() { S.dead = true; stopTick(); host.onclick = null; host.onchange = null; host.oninput = null; } };
}
