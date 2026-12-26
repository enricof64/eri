// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the agents' mailboxes: which agent mailboxes the person may see, a timeline of what each agent did with the
 * mail it received (replied, drafted, filed, proposed, set aside, what a dry run would have done), one entry in full with the mail it
 * answered as plain text, and the replies waiting for the owner's approval. A RECORD, not a mailbox: nothing here composes, deletes or
 * moves anything. The only buttons that act are Approve and Reject on a reply that is still waiting, and they call the existing owner
 * routes behind a second confirmation.
 *
 * It reads the three existing GETs (`/v1/mail/agents`, its `timeline`, one `entries/{id}`), so it needs no server switch: an install with
 * no agent mailbox answers 404 `mail.no_agents`, which is the empty state here. Mail text is untrusted: it is escaped, shown as text only
 * and the server has already reduced links to «[link: host]». «Hide» masks addresses, domains, reasons and every mail text BEFORE markup.
 *
 * Pure builders first, then the controller (events on its own host, so leaving the page removes them), talking only to `source`.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { messageHtml, skeletonHtml, errorHtml, errorKind } from './states.js';
import * as A from '../mail/agents-model.js';

const MASK = '••••••';

function whenOf(ts, ctx) { return A.whenLabel(ts, ctx.now || new Date(), ctx.lang || 'en'); }
function didText(h, e) { return A.didParts(e).map(p => h.t(`mail.app.ag.${p.key}`, p.vars)).join(' · '); }

/** One agent in the list: name, kind, mode, what it handled, when it last did something, how many replies wait. */
function agentHtml(h, a, st, ctx) {
  const on = a.id === st.agent;
  const counts = A.countFacts(a).map(c => h.t('mail.app.ag.count', { n: c.n, what: h.t(`mail.app.ag.outcome.${c.outcome}`) })).join(' · ') || h.t('mail.app.ag.nothing_yet');
  const last = a.last_ts ? h.t('mail.app.ag.last', { when: whenOf(a.last_ts, ctx) }) : h.t('mail.app.ag.never');
  const addrHtml = a.address ? `<span class="ma-muted">${escHtml(ctx.hidden ? MASK : a.address)}</span>` : '';
  const unreadHtml = Number(a.unread) > 0 ? `<span class="ma-tag">${escHtml(h.t('mail.app.ag.unread', { n: Number(a.unread) }))}</span>` : '';
  const pendHtml = a.pending ? `<span class="ma-tag ma-tag-warn">${escHtml(h.t('mail.app.ag.pending_n', { n: Number(a.pending) }))}</span>` : '';
  const modeKey = A.modeKey(a);
  return `<li><button type="button" class="ma-agb-agent" data-agb="agent" data-id="${escHtml(a.id)}" aria-pressed="${String(on)}">` +
    `<span class="ma-agb-name">${icon('smart_toy')}<b>${escHtml(a.label || a.id)}</b></span>${addrHtml}` +
    `<span class="ma-agb-tags"><span class="ma-tag">${escHtml(h.t(`mail.app.ag.kind.${A.kindKey(a)}`))}</span><span class="ma-tag" title="${escHtml(h.t(`mail.app.ag.mode_hint.${modeKey}`))}">${escHtml(h.t(`mail.app.ag.mode.${modeKey}`))}</span>${unreadHtml}${pendHtml}</span>` +
    `<span class="ma-muted">${escHtml(last)}</span><span class="ma-muted">${escHtml(counts)}</span></button></li>`;
}

/** The strip above a list that shows an agent's mailbox: it says it is read only and gives the way back. */
export function agentBannerHtml(h, account) {
  return `<p class="ma-banner ma-agb-banner" role="status">${icon('smart_toy')}<span>${escHtml(h.t('mail.app.ag.banner', { name: account.label || account.address || account.id }))}</span>` +
    `<button type="button" class="ma-btn" data-act="reset-filters">${escHtml(h.t('mail.app.ag.back'))}</button></p>`;
}

function chipsHtml(h, st) {
  const btnsHtml = A.FILTERS.map(f => `<button type="button" class="ma-pill" data-agb="filter" data-value="${escHtml(f)}" aria-pressed="${String(f === st.filter)}">${escHtml(h.t(`mail.app.ag.filter.${f || 'all'}`))}</button>`).join('');
  return `<div class="ma-agb-chips" role="group" aria-label="${escHtml(h.t('mail.app.ag.filter_label'))}">${btnsHtml}</div>`;
}

function mailHtml(h, e, ctx) {
  const m = e.message || {};
  if (!m.available) return `<div class="ma-agb-mail"><h4>${escHtml(h.t('mail.app.ag.mail'))}</h4><p class="ma-muted">${escHtml(h.t(m.gone ? 'mail.app.ag.mail_gone' : 'mail.app.ag.mail_none'))}</p></div>`;
  const headsHtml = [['from', m.from], ['to', m.to], ['subject', m.subject], ['date', m.date]].filter(([, v]) => v)
    .map(([k, v]) => `<p><b>${escHtml(h.t(`mail.app.ag.f.${k}`))}:</b> ${escHtml(ctx.hidden && k !== 'date' ? MASK : v)}</p>`).join('');
  const attHtml = (m.attachments || []).length ? `<p class="ma-muted">${escHtml(h.t('mail.app.ag.attachments', { names: ctx.hidden ? MASK : m.attachments.join(', ') }))}</p>` : '';
  return `<div class="ma-agb-mail"><h4>${escHtml(h.t('mail.app.ag.mail'))}</h4><p class="ma-muted" role="note">${escHtml(h.t('mail.app.ag.mail_untrusted'))}</p>${headsHtml}` +
    `<pre class="ma-text">${escHtml(ctx.hidden ? MASK : (m.text || ''))}</pre>${attHtml}</div>`;
}

function entryDetailHtml(h, r, ctx) {
  if (r.loading) { const skelHtml = skeletonHtml(h, 3); return `<div class="ma-agb-detail">${skelHtml}</div>`; }
  if (r.error || !r.data) return `<div class="ma-agb-detail"><p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t('mail.app.agents.err'))}</span></p></div>`;
  const e = r.data;
  const factsHtml = [['time', whenOf(e.ts, ctx)], ['from', ctx.hidden ? '' : e.from_domain], ['kind', e.category], ['mode', e.reply_mode], ['actions', (e.actions || []).join(', ')],
    ['tools', (e.tools || []).join(', ')], ['denied', e.tools_denied ? String(e.tools_denied) : ''], ['reason', ctx.hidden ? '' : e.reason], ['task', e.task], ['warning', e.warning], ['error', e.error]]
    .filter(([, v]) => v !== '' && v !== null && v !== undefined)
    .map(([k, v]) => `<dt>${escHtml(h.t(`mail.app.ag.f.${k}`))}</dt><dd>${escHtml(v)}</dd>`).join('');
  const sumHtml = e.summary ? `<h4>${escHtml(h.t('mail.app.ag.summary'))}</h4><p>${escHtml(ctx.hidden ? MASK : e.summary)}</p><p class="ma-muted">${escHtml(h.t('mail.app.ag.summary_note'))}</p>`
    : (e.texts_kept ? '' : `<p class="ma-muted">${escHtml(h.t('mail.app.ag.texts_not_kept'))}</p>`);
  const stateKey = e.draft ? `mail.app.ag.did.draft.${e.draft.state}` : '';
  const replyHtml = e.reply_text ? `<h4>${escHtml(h.t('mail.app.ag.reply'))}${stateKey ? ` (${escHtml(h.t(stateKey))})` : ''}</h4><pre class="ma-text">${escHtml(ctx.hidden ? MASK : e.reply_text)}</pre>` : '';
  let btnsHtml = '';
  if (A.canDecide(e)) {
    btnsHtml = r.confirm
      ? `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t('mail.app.ag.approve_ask'))}</span></p><div class="ma-prop-btns"><button type="button" class="ma-btn ma-primary" data-agb="approve-yes"${r.busy ? ' aria-disabled="true"' : ''}>${escHtml(h.t('mail.app.ag.approve_yes'))}</button><button type="button" class="ma-btn ma-ghost" data-agb="approve-no">${escHtml(h.t('mail.app.cancel'))}</button></div>`
      : `<div class="ma-prop-btns"><button type="button" class="ma-btn ma-primary" data-agb="approve">${escHtml(h.t('mail.app.ag.approve'))}</button><button type="button" class="ma-btn" data-agb="reject"${r.busy ? ' aria-disabled="true"' : ''}>${escHtml(h.t('mail.app.ag.reject'))}</button></div>`;
  } else if (e.drafted && e.draft && e.draft.state === 'pending') btnsHtml = `<p class="ma-muted">${escHtml(h.t('mail.app.ag.can_not'))}</p>`;
  const propHtml = e.proposed ? `<p class="ma-muted">${escHtml(h.t('mail.app.ag.proposed_note'))}</p>` : '';
  const mailBlockHtml = mailHtml(h, e, ctx);
  const tagHtml = e.shadow ? ` <span class="ma-tag">${escHtml(h.t('mail.app.ag.shadow_tag'))}</span>` : '';
  return `<div class="ma-agb-detail"><p><b>${escHtml(didText(h, e))}</b>${tagHtml}</p><dl class="ma-agb-facts">${factsHtml}</dl>${sumHtml}${replyHtml}${btnsHtml}${propHtml}${mailBlockHtml}` +
    `<div class="ma-prop-btns"><button type="button" class="ma-btn ma-ghost" data-agb="close">${escHtml(h.t('mail.app.agents.drafts.close'))}</button></div></div>`;
}

function eventHtml(h, it, st, ctx) {
  const o = A.outcomeOf(it), meta = A.OUTCOME[o];
  const open = st.open && st.open.id === it.id;
  const bits = [ctx.hidden ? '' : it.from_domain, it.category && it.category !== 'trigger' ? h.t('mail.app.ag.kind_of', { k: it.category }) : '', ctx.hidden ? '' : it.reason].filter(Boolean).join(' · ');
  const needHtml = it.pending ? `<span class="ma-tag ma-tag-warn">${escHtml(h.t('mail.app.ag.needs_you'))}</span>` : '';
  return `<li><button type="button" class="ma-agb-ev ma-tone-${escHtml(meta.tone)}" data-agb="entry" data-id="${escHtml(it.id)}" aria-expanded="${String(!!open)}">` +
    `<span class="ma-muted">${escHtml(whenOf(it.ts, ctx))}</span><span class="ma-agb-out">${icon(meta.icon)}<span>${escHtml(h.t(`mail.app.ag.filter.${o}`))}</span></span>` +
    `<span>${escHtml(didText(h, it))}</span><span class="ma-muted">${escHtml(bits)}</span>${needHtml}</button>${open ? entryDetailHtml(h, st.open, ctx) : ''}</li>`;
}

function timelineHtml(h, st, ctx) {
  const a = st.agents.find(x => x.id === st.agent);
  const dryHtml = a && a.mode !== 'live' ? `<p class="ma-muted" role="note">${escHtml(h.t('mail.app.ag.dry_note'))}</p>` : '';
  let bodyHtml;
  if (st.listLoading && !st.items.length) bodyHtml = skeletonHtml(h, 4);
  else if (st.listError) bodyHtml = `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t('mail.app.agents.err'))}</span></p>`;
  else if (!st.items.length) bodyHtml = `<p class="ma-muted">${escHtml(h.t(st.filter ? 'mail.app.ag.empty_filter' : 'mail.app.ag.empty'))}</p>`;
  else {
    bodyHtml = A.byDay(st.items).map(day => {
      const rowsHtml = day.items.map(it => eventHtml(h, it, st, ctx)).join('');
      return `<h3 class="ma-agb-day">${escHtml(day.day)}</h3><ol class="ma-agb-tl">${rowsHtml}</ol>`;
    }).join('');
  }
  const openHtml = ctx.canOpen && ctx.canOpen(a) ? `<div class="ma-prop-btns"><button type="button" class="ma-btn" data-agb="open-box">${icon('open_in_new')}<span>${escHtml(h.t('mail.app.ag.open_mailbox'))}</span></button></div>` : '';
  const moreHtml = st.next ? `<button type="button" class="ma-btn ma-more" data-agb="more"${st.listLoading ? ' aria-disabled="true"' : ''}>${escHtml(h.t('mail.app.ag.more'))}</button>` : '';
  const chipRowHtml = chipsHtml(h, st);
  return `<section class="ma-agb-main" aria-label="${escHtml(h.t('mail.app.ag.timeline'))}">${openHtml}${chipRowHtml}${dryHtml}${bodyHtml}${moreHtml}</section>`;
}

function queueHtml(h, st, ctx) {
  if (!st.queue.length) return `<section class="ma-card"><h3>${escHtml(h.t('mail.app.ag.queue.title'))}</h3><p class="ma-muted">${escHtml(h.t('mail.app.ag.queue.none'))}</p></section>`;
  const rowsHtml = st.queue.map(d => `<li class="ma-prop"><div class="ma-prop-main"><b>${escHtml(d.agentLabel)}</b> <span class="ma-tag">${escHtml(ctx.hidden ? MASK : h.t('mail.app.agents.drafts.from', { domain: d.from_domain || '?' }))}</span> <span class="ma-muted">${escHtml(whenOf(d.ts, ctx))}</span></div>` +
    `<div class="ma-prop-btns"><button type="button" class="ma-btn" data-agb="queue" data-agent="${escHtml(d.agent)}" data-id="${escHtml(d.id)}">${escHtml(h.t('mail.app.ag.queue.open'))}</button></div></li>`).join('');
  return `<section class="ma-card"><h3>${escHtml(h.t('mail.app.ag.queue.title'))}</h3><ul class="ma-props">${rowsHtml}</ul></section>`;
}

/** The whole page. `st`: see `createAgentBoxes`. `ctx`: `{ hidden, now, lang, canOpen(agent) }`. */
export function agentBoxesHtml(h, st, ctx = {}) {
  const headHtml = `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.ag.title'))}</h2></div><p class="ma-muted">${escHtml(h.t('mail.app.ag.intro'))}</p>`;
  let bodyHtml;
  if (st.error) bodyHtml = errorHtml(h, st.error);
  else if (st.loading) bodyHtml = skeletonHtml(h, 4);
  else if (!st.agents.length) bodyHtml = messageHtml(h, { kind: 'empty', title: h.t('mail.app.ag.none_title'), body: h.t('mail.app.ag.none_body') });
  else {
    const listHtml = st.agents.map(a => agentHtml(h, a, st, ctx)).join('');
    const queueBlockHtml = queueHtml(h, st, ctx), tlHtml = timelineHtml(h, st, ctx);
    bodyHtml = queueBlockHtml + `<div class="ma-agb-body"><nav class="ma-agb-side" aria-label="${escHtml(h.t('mail.app.ag.agents'))}"><ul>${listHtml}</ul></nav>${tlHtml}</div>`;
  }
  return `<div class="ma-agents ma-agb">${headHtml}${bodyHtml}</div>`;
}

/** Controller. `d`: `{ source, h, win, hidden(), toast(text), lang }`. */
export function createAgentBoxes(host, d) {
  const { source, h } = d;
  const st = { loading: true, error: '', agents: [], agent: '', filter: '', items: [], next: null, listLoading: false, listError: false, open: null, queue: [] };
  let alive = true, gen = 0;
  const boxOf = a => (a && d.accounts ? d.accounts().find(x => x.id === a.account && x.owner_kind === 'agent') : null) || null;
  const ctx = () => ({ hidden: d.hidden(), now: new Date(), lang: d.lang || 'en', canOpen: a => !!d.openMailbox && !!boxOf(a) });
  const paint = () => { if (alive) host.innerHTML = agentBoxesHtml(h, st, ctx()); };
  const gone = e => !!e && (e.status === 404 || /no_agents/.test(String(e.code || e.message || '')));

  async function loadQueue() {
    st.queue = [];
    for (const a of st.agents.filter(x => x.pending > 0)) {
      try {
        const tl = await source.agents.timeline(a.id, { outcome: 'pending', limit: 20 });
        for (const it of (tl.items || [])) if (it.pending && it.drafted) st.queue.push({ id: it.id, agent: a.id, agentLabel: a.label || a.id, ts: it.ts, from_domain: it.from_domain });
      } catch { /* the queue is a convenience: the timeline filter «needs approval» shows the same */ }
    }
  }

  async function loadTimeline(append = false) {
    if (!st.agent) return;
    const my = ++gen;
    st.listLoading = true; st.listError = false; if (!append) st.items = [];
    paint();
    try {
      const r = await source.agents.timeline(st.agent, { outcome: st.filter || undefined, before: append ? st.next : undefined, limit: 50 });
      if (my !== gen) return;
      const items = r.items || [];
      st.items = append ? [...st.items, ...items.filter(i => !st.items.some(x => x.id === i.id))] : items;
      st.next = r.next_before || null;
    } catch { if (my === gen) st.listError = true; }
    if (my === gen) { st.listLoading = false; paint(); }
  }

  async function show() {
    st.loading = true; st.error = ''; paint();
    try {
      const r = await source.agents.list();
      const accts = d.accounts ? d.accounts() : [];
      st.agents = (r.agents || []).map(a => ({ ...a, unread: (accts.find(x => x.id === a.account) || {}).unread || 0 }));   // the count of a mailbox the person can open, when the server gives one
      if (!st.agents.some(a => a.id === st.agent)) st.agent = (st.agents[0] || {}).id || '';
    } catch (e) { st.agents = []; if (!gone(e)) st.error = errorKind(e); }
    st.loading = false; paint();
    if (st.agent && !st.error) { await Promise.all([loadTimeline(), loadQueue().then(paint)]); }
  }

  async function openEntry(agent, id) {
    if (st.open && st.open.id === id) { st.open = null; paint(); return; }
    if (agent !== st.agent) { st.agent = agent; st.filter = ''; st.items = []; await loadTimeline(); }
    st.open = { id, agent, loading: true, confirm: false, busy: false }; paint();
    try { const data = await source.agents.entry(agent, id); if (st.open && st.open.id === id) st.open = { ...st.open, loading: false, data }; }
    catch { if (st.open && st.open.id === id) st.open = { ...st.open, loading: false, error: true }; }
    paint();
  }

  async function decide(action) {
    const r = st.open, draft = r && r.data && r.data.draft;
    if (!draft || !A.canDecide(r.data) || r.busy) return;
    r.busy = true; paint();
    try { await source.agents.decide(draft.id, action); d.toast(h.t(action === 'approve' ? 'mail.app.ag.done_approve' : 'mail.app.ag.done_reject')); }
    catch { d.toast(h.t('mail.app.ag.failed')); }
    st.open = null;
    await show();
  }

  host.addEventListener('click', e => {
    const el = e.target.closest('button');
    if (!el || !el.dataset.agb || el.getAttribute('aria-disabled') === 'true') return;
    const a = el.dataset.agb;
    if (a === 'agent') { st.agent = el.dataset.id; st.filter = ''; st.open = null; loadTimeline(); }
    else if (a === 'filter') { st.filter = el.dataset.value; st.open = null; loadTimeline(); }
    else if (a === 'more') loadTimeline(true);
    else if (a === 'open-box') { const box = boxOf(st.agents.find(x => x.id === st.agent)); if (box && d.openMailbox) d.openMailbox(box.id); }
    else if (a === 'entry') openEntry(st.agent, el.dataset.id);
    else if (a === 'queue') openEntry(el.dataset.agent, el.dataset.id);
    else if (a === 'close') { st.open = null; paint(); }
    else if (a === 'approve') { if (st.open) { st.open.confirm = true; paint(); } }
    else if (a === 'approve-no') { if (st.open) { st.open.confirm = false; paint(); } }
    else if (a === 'approve-yes') decide('approve');
    else if (a === 'reject') decide('reject');
  });

  return { show, repaint: paint, destroy() { alive = false; host.innerHTML = ''; }, state: st };
}
