// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the Agents page: what the mail agents did and what they PROPOSE, per mailbox. Triage suggestions, senders worth
 * screening, replies an agent wrote and is waiting on, and what the person decided (ids only). Agents only propose: this page never sends,
 * moves or deletes anything by itself. Approving an agent's reply is the existing owner route, behind a second confirmation; a screening
 * rule is created switched off and previewed in Settings before it can run.
 *
 * Pure builders first, then the controller (events on its own host element, so leaving the page removes them), talking only to `source`.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { messageHtml, skeletonHtml, errorHtml, errorKind } from './states.js';
import { explainHtml, verdictLabel } from './explain.js';
import { whenLabel, canDecide } from '../mail/agents-model.js';
import { cleanText } from '../mail/safe-text.js';

const MASK = '••••••';
const SHORT = s => String(s || '').slice(0, 8);

function explainSlot(h, st, key, ctx) {
  return st.explain && st.explain.key === key ? explainHtml(h, st.explain, ctx) : '';
}

function triageItemHtml(h, t, st, ctx) {
  const key = `message:${t.id}`;
  const who = ctx.hidden ? MASK : h.t('mail.app.agents.sug.from', { name: cleanText(t.from_name) || '?', domain: t.domain || '?' });
  const pct = Math.round(Math.max(0, Math.min(1, Number(t.confidence) || 0)) * 100);
  const layer = h.t(Number(t.layer) === 1 ? 'mail.app.agents.sug.layer_1' : 'mail.app.agents.sug.layer_2');
  const slotHtml = explainSlot(h, st, key, ctx);
  return `<li class="ma-prop" data-prop="${escHtml(key)}"><div class="ma-prop-main"><b>${escHtml(verdictLabel(h, t.label))}</b> <span class="ma-tag">${escHtml(h.t('mail.app.agents.sug.confidence', { pct }))}</span> <span class="ma-tag">${escHtml(layer)}</span>` +
    `<p>${escHtml(who)}</p><p class="ma-muted">${escHtml(ctx.hidden ? MASK : t.reason)}</p></div>` +
    `<div class="ma-prop-btns"><button type="button" class="ma-btn" data-ag="explain" data-kind="message" data-id="${escHtml(t.id)}">${icon('help')}<span>${escHtml(h.t('mail.app.agents.act.explain'))}</span></button>` +
    `<button type="button" class="ma-btn" data-ag="decide" data-kind="triage" data-id="${escHtml(t.id)}" data-decision="accepted">${escHtml(h.t('mail.app.agents.act.reviewed'))}</button>` +
    `<button type="button" class="ma-btn ma-ghost" data-ag="decide" data-kind="triage" data-id="${escHtml(t.id)}" data-decision="dismissed">${escHtml(h.t('mail.app.agents.act.dismiss'))}</button></div>${slotHtml}</li>`;
}

function screenItemHtml(h, s, st, ctx) {
  const key = `screen:${s.id}`;
  const slotHtml = explainSlot(h, st, key, ctx);
  return `<li class="ma-prop" data-prop="${escHtml(key)}"><div class="ma-prop-main"><b>${escHtml(ctx.hidden ? MASK : cleanText(s.name || s.sender))}</b> <span class="ma-muted">${escHtml(ctx.hidden ? '' : s.sender)}</span>` +
    `<p>${escHtml(h.t('mail.app.agents.scr.line', { n: Number(s.count) || 0, label: verdictLabel(h, s.label) }))}</p><p class="ma-muted">${escHtml(h.t('mail.app.agents.scr.note'))}</p></div>` +
    `<div class="ma-prop-btns"><button type="button" class="ma-btn ma-primary" data-ag="screen-create" data-id="${escHtml(s.id)}">${escHtml(h.t('mail.app.agents.scr.create'))}</button>` +
    `<button type="button" class="ma-btn" data-ag="explain" data-kind="screen" data-id="${escHtml(s.id)}">${icon('help')}<span>${escHtml(h.t('mail.app.agents.act.explain'))}</span></button>` +
    `<button type="button" class="ma-btn ma-ghost" data-ag="decide" data-kind="screen" data-id="${escHtml(s.id)}" data-decision="dismissed">${escHtml(h.t('mail.app.agents.act.dismiss'))}</button></div>${slotHtml}</li>`;
}

function reviewHtml(h, r, ctx) {
  if (r.loading) { const skelHtml = skeletonHtml(h, 3); return `<div class="ma-review">${skelHtml}</div>`; }
  if (r.error || !r.data) return `<div class="ma-review"><p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t('mail.app.agents.err'))}</span></p></div>`;
  const e = r.data, m = e.message || {};
  const msgHtml = m.available ? `<h4>${escHtml(h.t('mail.app.agents.drafts.mail_text'))}</h4><pre class="ma-text">${escHtml(ctx.hidden ? MASK : (m.text || ''))}</pre>` : `<p class="ma-muted">${escHtml(h.t('mail.app.agents.drafts.gone'))}</p>`;
  const replyHtml = e.reply_text ? `<h4>${escHtml(h.t('mail.app.agents.drafts.reply_text'))}</h4><pre class="ma-text">${escHtml(ctx.hidden ? MASK : e.reply_text)}</pre>` : '';
  let btnsHtml;
  if (!canDecide(e)) btnsHtml = `<p class="ma-muted">${escHtml(h.t('mail.app.agents.drafts.cannot'))}</p>`;
  else if (r.confirm) btnsHtml = `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t('mail.app.agents.drafts.confirm'))}</span></p><button type="button" class="ma-btn ma-primary" data-ag="approve-yes">${escHtml(h.t('mail.app.agents.drafts.confirm_yes'))}</button> <button type="button" class="ma-btn ma-ghost" data-ag="approve-no">${escHtml(h.t('mail.app.cancel'))}</button>`;
  else btnsHtml = `<button type="button" class="ma-btn ma-primary" data-ag="approve">${escHtml(h.t('mail.app.agents.drafts.approve'))}</button> <button type="button" class="ma-btn" data-ag="reject">${escHtml(h.t('mail.app.agents.drafts.reject'))}</button>`;
  return `<div class="ma-review">${msgHtml}${replyHtml}<div class="ma-prop-btns">${btnsHtml}<button type="button" class="ma-btn ma-ghost" data-ag="review-close">${escHtml(h.t('mail.app.agents.drafts.close'))}</button></div></div>`;
}

function draftItemHtml(h, d, st, ctx) {
  const open = st.review && st.review.id === d.id;
  const when = whenLabel(d.ts, ctx.now || new Date(), ctx.lang || 'en');
  return `<li class="ma-prop" data-prop="draft:${escHtml(d.id)}"><div class="ma-prop-main"><b>${escHtml(d.agentLabel)}</b> <span class="ma-tag">${escHtml(ctx.hidden ? MASK : h.t('mail.app.agents.drafts.from', { domain: d.from_domain || '?' }))}</span> <span class="ma-muted">${escHtml(when)}</span></div>` +
    `<div class="ma-prop-btns"><button type="button" class="ma-btn" data-ag="review" data-agent="${escHtml(d.agent)}" data-id="${escHtml(d.id)}" aria-expanded="${String(!!open)}">${escHtml(h.t('mail.app.agents.drafts.review'))}</button></div>${open ? reviewHtml(h, st.review, ctx) : ''}</li>`;
}

function auditHtml(h, a, ctx) {
  if (!a) return '';
  const rows = (a.items || []).map(x => `<li>${escHtml(h.t('mail.app.agents.audit.row', { kind: h.t(`mail.app.agents.audit.kind.${x.kind === 'screen' ? 'screen' : 'triage'}`), id: ctx.hidden ? MASK : SHORT(x.target), decision: h.t(`mail.app.agents.audit.decision.${x.decision === 'accepted' ? 'accepted' : 'dismissed'}`) }))} <span class="ma-muted">${escHtml(whenLabel(x.ts, ctx.now || new Date(), ctx.lang || 'en'))}</span></li>`).join('');
  return `<section class="ma-card"><h3>${escHtml(h.t('mail.app.agents.audit.title'))}</h3>${rows ? `<ul class="ma-audit">${rows}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.agents.audit.none'))}</p>`}<p class="ma-muted">${escHtml(h.t('mail.app.agents.audit.note'))}</p></section>`;
}

/** The whole page. `st`: see `createAgents`. `ctx`: `{ hidden, now, lang }`. */
export function agentsPageHtml(h, st, ctx = {}) {
  const boxes = st.boxes || [];
  const headHtml = `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.agents.title'))}</h2></div><p class="ma-muted">${escHtml(h.t('mail.app.agents.intro'))}</p>`;
  if (!boxes.length) return headHtml + messageHtml(h, { kind: 'empty', title: h.t('mail.app.agents.no_mailbox'), body: '' });
  const pickHtml = `<label class="ma-field"><span>${escHtml(h.t('mail.app.agents.mailbox'))}</span><select data-ag-mailbox>${boxes.map(a => `<option value="${escHtml(a.id)}"${a.id === st.mailbox ? ' selected' : ''}>${escHtml(ctx.hidden ? MASK : a.label)}</option>`).join('')}</select></label>` +
    `<button type="button" class="ma-btn" data-ag="scan"${st.scanning ? ' aria-disabled="true"' : ''}>${icon('auto_awesome')}<span>${escHtml(h.t(st.scanning ? 'mail.app.agents.scanning' : 'mail.app.agents.scan'))}</span></button>`;
  const noteHtml = st.scanNote ? `<p class="ma-banner" role="status">${icon('info')}<span>${escHtml(st.scanNote)}</span></p>` : '';
  let bodyHtml;
  if (st.error) bodyHtml = errorHtml(h, st.error);
  else if (st.loading) bodyHtml = skeletonHtml(h, 4);
  else {
    const p = st.props || { triage: [], screens: [], kept: true };
    const keptNote = p.kept === false ? `<p class="ma-banner" role="status">${icon('info')}<span>${escHtml(h.t('mail.app.agents.kept_off'))}</span></p>` : '';
    const triRowsHtml = p.triage.map(t => triageItemHtml(h, t, st, ctx)).join('');
    const scrRowsHtml = p.screens.map(s => screenItemHtml(h, s, st, ctx)).join('');
    const draftRowsHtml = st.drafts.map(d => draftItemHtml(h, d, st, ctx)).join('');
    const triHtml = p.triage.length ? `<ul class="ma-props">${triRowsHtml}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.agents.sug.none'))}</p>`;
    const scrHtml = p.screens.length ? `<ul class="ma-props">${scrRowsHtml}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.agents.scr.none'))}</p>`;
    const draftsHtml = st.draftsState === 'skip' ? '' : st.draftsState === 'off' ? `<p class="ma-muted">${escHtml(h.t('mail.app.agents.drafts.unavailable'))}</p>`
      : (st.drafts.length ? `<ul class="ma-props">${draftRowsHtml}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.agents.drafts.none'))}</p>`);
    bodyHtml = keptNote + `<section class="ma-card"><h3>${escHtml(h.t('mail.app.agents.sug.title'))}</h3>${triHtml}</section>` +
      `<section class="ma-card"><h3>${escHtml(h.t('mail.app.agents.scr.title'))}</h3>${scrHtml}</section>` +
      (st.draftsState === 'skip' ? '' : `<section class="ma-card"><h3>${escHtml(h.t('mail.app.agents.drafts.title'))}</h3>${draftsHtml}</section>`) + auditHtml(h, st.audit, ctx);
  }
  return `<div class="ma-agents">${headHtml}<div class="ma-agents-bar">${pickHtml}</div>${noteHtml}${bodyHtml}</div>`;
}

/** Controller. `d`: `{ source, h, win, accounts(), hidden(), toast(text), lang }`. */
export function createAgents(host, d) {
  const { source, h } = d;
  const st = { boxes: [], mailbox: '', loading: true, error: '', props: null, audit: null, drafts: [], draftsState: 'loading', review: null, explain: null, scanning: false, scanNote: '' };
  let alive = true;
  const ctx = () => ({ hidden: d.hidden(), now: new Date(), lang: d.lang || 'en' });
  const paint = () => { if (alive) host.innerHTML = agentsPageHtml(h, st, ctx()); };
  const fail = e => { d.toast(h.t('mail.app.agents.err')); return e; };

  async function loadBox() {
    st.loading = true; st.error = ''; paint();
    try {
      const [props, audit] = await Promise.all([source.ai.proposals(st.mailbox), source.ai.audit(st.mailbox)]);
      st.props = { triage: props.triage || [], screens: props.screens || [], kept: props.kept !== false }; st.audit = audit;
    } catch (e) { st.error = errorKind(e); }
    st.loading = false; paint();
  }

  async function loadDrafts() {
    st.draftsState = 'loading'; st.drafts = [];
    if (d.noDrafts) { st.draftsState = 'skip'; return; }       // the agents' mailboxes section above already carries the approval queue
    if (!source.agents) { st.draftsState = 'off'; return; }
    try {
      const list = (await source.agents.list()).agents || [];
      for (const a of list.filter(x => x.pending > 0)) {
        const tl = await source.agents.pending(a.id);
        for (const it of (tl.items || [])) if (it.pending && it.drafted) st.drafts.push({ id: it.id, agent: a.id, agentLabel: a.label || a.id, ts: it.ts, from_domain: it.from_domain, category: it.category });
      }
      st.draftsState = 'ok';
    } catch (e) { st.draftsState = e && e.status === 404 ? 'ok' : 'off'; if (e && e.status === 404) st.drafts = []; }
  }

  async function show() {
    st.boxes = d.accounts().filter(a => a.owner_kind !== 'agent');
    if (!st.mailbox || !st.boxes.some(a => a.id === st.mailbox)) st.mailbox = (st.boxes[0] || {}).id || '';
    if (!st.mailbox) { st.loading = false; paint(); return; }
    await Promise.all([loadBox(), loadDrafts().then(paint)]);
  }

  async function scan() {
    if (st.scanning) return;
    st.scanning = true; st.scanNote = ''; paint();
    try {
      const l = await source.list({ folder: 'inbox', account: st.mailbox, accounts: d.accounts() });
      const ids = (l.items || []).map(x => x.id).filter(Boolean).slice(0, 25);
      if (ids.length) {
        const r = await source.ai.refresh(st.mailbox, ids);
        st.scanNote = r.state === 'skipped' ? h.t('mail.app.agents.scan_off') : (h.t('mail.app.agents.scan_done', { n: r.scanned || 0 }) + (r.stopped === 'budget' ? ' ' + h.t('mail.app.agents.scan_stopped_budget') : r.stopped === 'cap' ? ' ' + h.t('mail.app.agents.scan_stopped_cap') : ''));
      }
    } catch (e) { fail(e); }
    st.scanning = false;
    await loadBox();
  }

  async function decide(kind, id, decision) {
    try { await source.ai.decide(st.mailbox, { kind, target: id, decision }); if (st.explain && st.explain.key === `${kind === 'triage' ? 'message' : 'screen'}:${id}`) st.explain = null; await loadBox(); }
    catch (e) { fail(e); }
  }

  async function createRule(id) {
    const s = (st.props.screens || []).find(x => x.id === id);
    if (!s) return;
    try {
      await source.rules.save(st.mailbox, s.rule, '');
      await source.ai.decide(st.mailbox, { kind: 'screen', target: id, decision: 'accepted' });
      d.toast(h.t('mail.app.agents.scr.created'));
      await loadBox();
    } catch (e) { d.toast(h.t('mail.app.agents.scr.failed')); }
  }

  async function explain(kind, id) {
    const key = `${kind}:${id}`;
    if (st.explain && st.explain.key === key) { st.explain = null; paint(); return; }
    st.explain = { key, loading: true }; paint();
    try { const data = await source.ai.explain(st.mailbox, { kind, id }); if (st.explain && st.explain.key === key) st.explain = { key, data }; }
    catch { if (st.explain && st.explain.key === key) st.explain = { key, error: true }; }
    paint();
  }

  async function review(agent, id) {
    if (st.review && st.review.id === id) { st.review = null; paint(); return; }
    st.review = { agent, id, loading: true, confirm: false }; paint();
    try { const data = await source.agents.entry(agent, id); if (st.review && st.review.id === id) st.review = { ...st.review, loading: false, data }; }
    catch { if (st.review && st.review.id === id) st.review = { ...st.review, loading: false, error: true }; }
    paint();
  }

  async function draftDecision(action) {
    const r = st.review;
    const draft = r && r.data && r.data.draft;
    if (!draft || !canDecide(r.data)) return;
    try { await source.agents.decide(draft.id, action); d.toast(h.t(action === 'approve' ? 'mail.app.agents.drafts.sent' : 'mail.app.agents.drafts.rejected')); }
    catch { d.toast(h.t('mail.app.agents.drafts.failed')); }
    st.review = null;
    await loadDrafts(); paint();
  }

  host.addEventListener('click', e => {
    const el = e.target.closest('button');
    if (!el || !el.dataset.ag || el.getAttribute('aria-disabled') === 'true') return;
    const a = el.dataset.ag;
    if (a === 'scan') scan();
    else if (a === 'explain') explain(el.dataset.kind, el.dataset.id);
    else if (a === 'decide') decide(el.dataset.kind, el.dataset.id, el.dataset.decision);
    else if (a === 'screen-create') createRule(el.dataset.id);
    else if (a === 'review') review(el.dataset.agent, el.dataset.id);
    else if (a === 'review-close') { st.review = null; paint(); }
    else if (a === 'approve') { if (st.review) { st.review.confirm = true; paint(); } }
    else if (a === 'approve-no') { if (st.review) { st.review.confirm = false; paint(); } }
    else if (a === 'approve-yes') draftDecision('approve');
    else if (a === 'reject') draftDecision('reject');
  });
  host.addEventListener('click', e => { if (e.target.closest('[data-ex="close"]')) { st.explain = null; paint(); } });
  host.addEventListener('change', e => {
    if (e.target.matches('[data-ag-mailbox]')) { st.mailbox = e.target.value; st.explain = null; st.scanNote = ''; loadBox(); }
  });

  return { show, repaint: paint, destroy() { alive = false; host.innerHTML = ''; }, state: st };
}
