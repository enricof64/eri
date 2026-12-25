// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), «Conti e ruoli» (docs/dev/eri-finance-cashflow.md 3.9, 24): every account has a job, and the job decides which money enters the
 * spendable amount, the projection and the alerts. An account may carry SEVERAL roles (tags). ERI suggests roles with its reasons and applies nothing until the
 * person confirms. Below, the review of transfers between the person's own accounts: the pairs ERI made when only one pairing was possible, the pairs the person
 * confirmed, and the ambiguous ones, listed with every option and none chosen.
 *
 * Writes are `role_set`, `role_clear`, `pair_confirm` and `pair_clear` through cash-write.js (prepare, then write); the page is read again after each one.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { rolesModel, pairsModel, periodModel, confidenceWord, toggleRole, ROLES } from './cash-model.js';
import { settled, missingHtml } from './cash-parts.js';
import { amtHtml, cardHtml, partMissingHtml } from './parts.js';
import { messageHtml } from './states.js';
import { planWrite } from './cash-write.js';

const ROLE_ICON = { income: 'trending_up', spending: 'swap_horiz', shared_household: 'home', side_activity: 'event', savings: 'lock', other: 'info' };
const eur = c => (c === null || c === undefined ? null : c / 100);

export function roleChipHtml(h, role) {
  return `<span class="fa-chip fa-chip-plain">${icon(ROLE_ICON[role] || 'info')}${escHtml(h.t(`finance.roles.role.${role}`))}</span>`;
}

async function loadAll({ client, signal }) {
  const [roles, accounts, transfers, period] = await Promise.all([
    settled(client.get('cashflow/roles', {}, { signal })),
    settled(client.get('accounts', {}, { signal })),
    settled(client.get('cashflow/transfers', {}, { signal })),
    settled(client.get('cashflow/period', {}, { signal })),
  ]);
  return { roles, accounts, transfers, period, msg: null, open: '' };
}

/* ═════════ accounts and roles ═════════ */

export function accountsCardHtml(h, data) {
  const title = h.t('finance.roles.accounts.title');
  if (!data.roles.ok) return cardHtml({ id: 'fa-roles-acc', title, bodyHtml: missingHtml(h, data.roles) });
  const m = rolesModel(data.roles.ok, data.accounts.ok);
  if (!m || !m.rows.length) return cardHtml({ id: 'fa-roles-acc', title, bodyHtml: partMissingHtml(h, 'finance.roles.accounts.empty') });
  const rows = m.rows.map(r => {
    const tags = r.roles.length ? r.roles.map(role => roleChipHtml(h, role)).join('') : `<span class="fa-muted">${escHtml(h.t(r.kind === 'suggested' ? 'finance.roles.accounts.suggested' : 'finance.roles.accounts.none'))}</span>`;
    const why = r.kind === 'confirmed' ? h.t('finance.roles.accounts.confirmed') : '';
    const editing = data.open === r.account;
    return `<li class="fa-acc-row"><div class="fa-acc-head"><div class="fa-occ-main"><b>${escHtml(r.name)}</b>${why ? `<span class="fa-muted">${escHtml(why)}</span>` : ''}</div>` +
      `<div class="fa-tagset">${String(tags)}</div>` +
      `<button type="button" class="fa-btn fa-btn-s" data-roles-act="edit" data-account="${escHtml(r.account)}" aria-expanded="${String(editing)}" aria-controls="fa-role-ed-${escHtml(r.account)}" aria-label="${escHtml(h.t('finance.roles.edit_for', { name: r.name }))}">${escHtml(h.t('finance.roles.edit'))}</button></div>` +
      (editing ? roleEditorHtml(h, r) : '') + `</li>`;
  }).join('');
  const bodyHtml = `<p class="fa-muted">${escHtml(h.t('finance.roles.accounts.sub'))}</p><ul class="fa-list fa-accs">${String(rows)}</ul><p class="fa-note">${escHtml(h.t('finance.roles.accounts.note'))}</p>`;
  return cardHtml({ id: 'fa-roles-acc', title, bodyHtml, cls: 'fa-span-2' });
}

function roleEditorHtml(h, r) {
  const start = r.roles.length ? r.roles : (r.suggested || []);
  const boxes = ROLES.map(role => `<label class="fa-check"><input type="checkbox" name="role" value="${escHtml(role)}"${String(start.includes(role) ? ' checked' : '')}> <span><b>${escHtml(h.t(`finance.roles.role.${role}`))}</b> <span class="fa-muted">${escHtml(h.t(`finance.roles.meaning.${role}`))}</span></span></label>`).join('');
  return `<form class="fa-form fa-role-ed" id="fa-role-ed-${escHtml(r.account)}" data-roles-form="${escHtml(r.account)}"><fieldset><legend class="fa-sr">${escHtml(h.t('finance.roles.edit_for', { name: r.name }))}</legend>${String(boxes)}</fieldset>` +
    `<p class="fa-muted">${escHtml(h.t('finance.roles.several'))}</p>` +
    `<div class="fa-actions"><button type="submit" class="fa-btn fa-btn-s fa-btn-primary">${escHtml(h.t('finance.roles.save'))}</button>` +
    (r.roles.length ? `<button type="button" class="fa-btn fa-btn-s" data-roles-act="clear" data-account="${escHtml(r.account)}">${escHtml(h.t('finance.roles.clear'))}</button>` : '') +
    `<button type="button" class="fa-btn fa-btn-s" data-roles-act="close">${escHtml(h.t('finance.roles.cancel'))}</button></div></form>`;
}

/* ═════════ guided setup: ERI's suggestions ═════════ */

export function suggestionsCardHtml(h, data) {
  const title = h.t('finance.roles.sug.title');
  if (!data.roles.ok) return cardHtml({ id: 'fa-roles-sug', title, bodyHtml: missingHtml(h, data.roles) });
  const m = rolesModel(data.roles.ok, data.accounts.ok);
  if (!m || !m.suggestions.length) return cardHtml({ id: 'fa-roles-sug', title, bodyHtml: partMissingHtml(h, 'finance.roles.sug.none') });
  const rows = m.suggestions.map(s => `<li class="fa-sug"><div class="fa-sug-h"><b>${escHtml(s.name)}</b><span class="fa-tagset">${String(s.roles.map(r => roleChipHtml(h, r)).join(''))}</span>` +
    `<span class="fa-chip fa-chip-${String(confidenceWord(s.confidence) === 'high' ? 'ok' : 'plain')}">${escHtml(h.t(`finance.roles.sug.conf.${confidenceWord(s.confidence)}`))}</span></div>` +
    (s.reasons.length ? `<p class="fa-muted">${escHtml(h.t('finance.roles.sug.why', { reasons: s.reasons.join('; ') }))}</p>` : '') +
    `<div class="fa-actions"><button type="button" class="fa-btn fa-btn-s fa-btn-primary" data-roles-act="confirm" data-account="${escHtml(s.account)}" data-roles="${escHtml(s.roles.join(','))}" aria-label="${escHtml(h.t('finance.roles.sug.confirm_for', { name: s.name }))}">${escHtml(h.t('finance.roles.sug.confirm'))}</button>` +
    `<button type="button" class="fa-btn fa-btn-s" data-roles-act="edit" data-account="${escHtml(s.account)}" aria-label="${escHtml(h.t('finance.roles.edit_for', { name: s.name }))}">${escHtml(h.t('finance.roles.sug.change'))}</button></div></li>`).join('');
  return cardHtml({ id: 'fa-roles-sug', title, toolsHtml: `<span class="fa-chip fa-chip-dim">${escHtml(h.t('finance.roles.sug.count', { count: m.suggestions.length }))}</span>`, bodyHtml: `<ul class="fa-list">${String(rows)}</ul><p class="fa-note">${escHtml(h.t('finance.roles.sug.note'))}</p>` });
}

/* ═════════ the pay period ═════════ */

export function periodCardHtml(h, part) {
  const title = h.t('finance.roles.period.title');
  if (!part.ok) return cardHtml({ id: 'fa-roles-period', title, bodyHtml: missingHtml(h, part) });
  const p = periodModel(part.ok);
  if (!p) return cardHtml({ id: 'fa-roles-period', title, bodyHtml: partMissingHtml(h, 'finance.roles.period.none') });
  const streams = p.streams.length ? `<ul class="fa-lines">${p.streams.map(s => `<li class="fa-line"><span>${escHtml(s.label || h.t('finance.cash.reg.unnamed'))}${s.primary ? ` <span class="fa-chip fa-chip-ok">${escHtml(h.t('finance.roles.period.primary'))}</span>` : ''}` +
    `<span class="fa-muted"> ${escHtml(s.next ? h.t('finance.roles.period.next', { date: h.f.day(s.next) }) : '')}</span></span><span>${String(amtHtml(h, eur(s.typical)))}</span></li>`).join('')}</ul>` : '';
  const bodyHtml = `<p>${escHtml(h.t('finance.roles.period.range', { start: h.f.day(p.start), end: h.f.day(p.end) }))}</p>` +
    `<p class="fa-muted">${escHtml(h.t(`finance.roles.period.basis.${['schedule', 'fallback', 'fixed'].includes(p.basis) ? p.basis : 'fallback'}`))}${p.daysLeft !== null ? ' · ' + escHtml(h.t('finance.roles.period.left', { count: p.daysLeft })) : ''}</p>${streams}`;
  return cardHtml({ id: 'fa-roles-period', title, bodyHtml });
}

/* ═════════ the review queue of own transfers ═════════ */

const shortId = id => String(id || '').slice(-6);

export function pairsCardHtml(h, part) {
  const title = h.t('finance.roles.pairs.title');
  if (!part.ok) return cardHtml({ id: 'fa-roles-pairs', title, bodyHtml: missingHtml(h, part) });
  const m = pairsModel(part.ok);
  if (!m || (!m.auto.length && !m.queue.length && !m.confirmed.length)) return cardHtml({ id: 'fa-roles-pairs', title, bodyHtml: partMissingHtml(h, 'finance.roles.pairs.empty') });
  const flow = p => `${escHtml(p.outName || h.t('finance.roles.pairs.account'))} → ${escHtml(p.inName || h.t('finance.roles.pairs.account'))}`;
  const clearBtn = (p, key) => `<button type="button" class="fa-btn fa-btn-s" data-roles-act="pair-clear" data-out="${escHtml(p.out)}" data-in="${escHtml(p.in)}">${escHtml(h.t(key))}</button>`;
  const queue = m.queue.map(q => `<li class="fa-queue"><div class="fa-queue-h"><b>${String(amtHtml(h, eur(q.amount)))}</b> <span class="fa-chip fa-chip-warn">${icon('warning')}${escHtml(h.t('finance.roles.pairs.ambiguous'))}</span></div>` +
    `<p class="fa-muted">${escHtml(h.t('finance.roles.pairs.ambiguous_note', { count: q.options.length }))}${q.truncated ? ' ' + escHtml(h.t('finance.roles.pairs.truncated')) : ''}</p>` +
    `<ol class="fa-options">${q.options.map((o, oi) => `<li class="fa-option"><span>${escHtml(h.t('finance.roles.pairs.option', { n: oi + 1 }))} · ${escHtml(h.t('finance.roles.pairs.days', { count: o.days === null ? 0 : o.days }))} ` +
      `<span class="fa-muted fa-ids">${escHtml(shortId(o.out))} → ${escHtml(shortId(o.in))}</span></span><span class="fa-actions">` +
      `<button type="button" class="fa-btn fa-btn-s fa-btn-primary" data-roles-act="pair-confirm" data-out="${escHtml(o.out)}" data-in="${escHtml(o.in)}" aria-label="${escHtml(h.t('finance.roles.pairs.confirm_option', { n: oi + 1 }))}">${escHtml(h.t('finance.roles.pairs.confirm'))}</button>` +
      `${clearBtn(o, 'finance.roles.pairs.refuse')}</span></li>`).join('')}</ol></li>`).join('');
  const auto = m.auto.map(p => `<li class="fa-occ"><div class="fa-occ-main"><span>${String(flow(p))}</span><span class="fa-muted">${String(amtHtml(h, eur(p.amount)))} · ${escHtml(h.f.day(p.outDay, 'short'))}${p.days ? ' · ' + escHtml(h.t('finance.roles.pairs.days', { count: p.days })) : ''}</span></div>` +
    `<div class="fa-occ-side"><span class="fa-chip fa-chip-ok">${icon('check')}${escHtml(h.t('finance.roles.pairs.auto'))}</span>${String(clearBtn(p, 'finance.roles.pairs.not_pair'))}</div></li>`).join('');
  const done = m.confirmed.map(p => `<li class="fa-occ"><div class="fa-occ-main"><span>${String(flow(p))}</span><span class="fa-muted">${String(amtHtml(h, eur(p.amount)))} · ${escHtml(h.f.day(p.outDay, 'short'))}</span></div>` +
    `<div class="fa-occ-side"><span class="fa-chip fa-chip-ok">${icon('check')}${escHtml(h.t('finance.roles.pairs.confirmed'))}</span>${String(clearBtn(p, 'finance.roles.pairs.undo'))}</div></li>`).join('');
  const bodyHtml = `<p class="fa-muted">${escHtml(h.t('finance.roles.pairs.sub'))}</p>` +
    (queue ? `<h3 class="fa-h3">${escHtml(h.t('finance.roles.pairs.queue', { count: m.queue.length }))}</h3><ul class="fa-list">${String(queue)}</ul>` : '') +
    (auto ? `<h3 class="fa-h3">${escHtml(h.t('finance.roles.pairs.auto_h'))}</h3><ul class="fa-list fa-occs">${String(auto)}</ul>` : '') +
    (done ? `<h3 class="fa-h3">${escHtml(h.t('finance.roles.pairs.confirmed_h'))}</h3><ul class="fa-list fa-occs">${String(done)}</ul>` : '') +
    `<p class="fa-note">${escHtml(h.t('finance.roles.pairs.note'))}</p>`;
  return cardHtml({ id: 'fa-roles-pairs', title, bodyHtml, cls: 'fa-span-2' });
}

/* ═════════ the screen ═════════ */

export const roles = {
  async load(ctx) {
    if (ctx.prefs.person === 'family') return { family: true };
    if (ctx.caps.cashflow !== true) return { off: true };
    const data = await loadAll(ctx);
    if (data.roles.error === 'disabled' && data.transfers.error === 'disabled') return { off: true };
    return data;
  },

  render(data, ctx) {
    const { h } = ctx;
    const back = `<p class="fa-back"><a class="fa-link" href="${escHtml(h.href('flows', 'month'))}">← ${escHtml(h.t('finance.roles.back'))}</a> · <a class="fa-link" href="${escHtml(h.href('activity'))}">${escHtml(h.t('finance.app.nav.activity'))}</a></p>`;
    if (data.family) return back + messageHtml(h, { kind: 'info', title: h.t('finance.cash.family.title'), body: h.t('finance.cash.family.body') });
    if (data.off) return back + messageHtml(h, { kind: 'empty', title: h.t('finance.cash.off.title'), body: h.t('finance.cash.off.body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
    const msg = `<p class="fa-live-msg" id="fa-cash-msg" role="status" aria-live="polite"${data.msg ? ` data-kind="${escHtml(data.msg.kind)}"` : ''}>${data.msg ? escHtml(h.t(data.msg.key)) : ''}</p>`;
    return `${String(back)}<p class="fa-muted">${escHtml(h.t('finance.roles.intro'))}</p>${String(msg)}<div class="fa-grid-ov">${String(suggestionsCardHtml(h, data))}${String(periodCardHtml(h, data.period))}${String(accountsCardHtml(h, data))}${String(pairsCardHtml(h, data.transfers))}</div>`;
  },

  after(el, data, ctx) {
    if (data.family || data.off) return;
    const done = async (res, cardId) => {
      data.msg = res.ok ? { kind: 'ok', key: 'finance.cash.msg.done' } : { kind: 'error', key: `finance.cash.msg.fail.${res.failure}` };
      const next = await loadAll(ctx);
      Object.assign(data, next, { msg: data.msg, open: res.ok ? '' : data.open });
      ctx.rerender();
      const head = ctx.main.querySelector(`#${cardId}-h`);
      if (head) { head.setAttribute('tabindex', '-1'); head.focus({ preventScroll: true }); }
    };
    const busy = () => { el.querySelectorAll('button').forEach(b => { b.disabled = true; }); const live = el.querySelector('#fa-cash-msg'); if (live) live.textContent = ctx.h.t('finance.cash.msg.working'); };
    const pairArgs = b => ({ out_tx: b.dataset.out, in_tx: b.dataset.in });

    el.querySelectorAll('[data-roles-act="edit"]').forEach(b => b.addEventListener('click', () => {
      data.open = b.dataset.account;
      ctx.rerender();
      const f = ctx.main.querySelector('[data-roles-form] input'); if (f) f.focus();
    }));
    el.querySelectorAll('[data-roles-act="close"]').forEach(b => b.addEventListener('click', () => {
      const was = data.open;
      data.open = '';
      ctx.rerender();
      const back = ctx.main.querySelector(`[data-roles-act="edit"][data-account="${was}"]`); if (back) back.focus();
    }));
    el.querySelectorAll('[data-roles-act="confirm"]').forEach(b => b.addEventListener('click', async () => {
      busy();
      await done(await planWrite(ctx.client, 'role_set', { account: b.dataset.account, roles: String(b.dataset.roles).split(',').filter(Boolean) }), 'fa-roles-sug');
    }));
    el.querySelectorAll('[data-roles-act="clear"]').forEach(b => b.addEventListener('click', async () => {
      busy();
      await done(await planWrite(ctx.client, 'role_clear', { account: b.dataset.account }), 'fa-roles-acc');
    }));
    el.querySelectorAll('[data-roles-form]').forEach(form => form.addEventListener('submit', async e => {
      e.preventDefault();
      const picked = toggleRole([...form.querySelectorAll('input[name="role"]')].filter(i => i.checked).map(i => i.value), '', true);
      if (!picked.length) { data.msg = { kind: 'error', key: 'finance.roles.pick_role' }; ctx.rerender(); return; }
      busy();
      await done(await planWrite(ctx.client, 'role_set', { account: form.dataset.rolesForm, roles: picked }), 'fa-roles-acc');
    }));
    el.querySelectorAll('[data-roles-act="pair-confirm"]').forEach(b => b.addEventListener('click', async () => { busy(); await done(await planWrite(ctx.client, 'pair_confirm', pairArgs(b)), 'fa-roles-pairs'); }));
    el.querySelectorAll('[data-roles-act="pair-clear"]').forEach(b => b.addEventListener('click', async () => { busy(); await done(await planWrite(ctx.client, 'pair_clear', pairArgs(b)), 'fa-roles-pairs'); }));
  },
};
