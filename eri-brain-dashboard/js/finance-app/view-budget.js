// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), «Budget e cassa»: ONE zone with two tabs (docs/dev/eri-finance-cashflow.md 0.1). The first tab, «Questo mese»
 * (this file), answers «how do I split this month?»: the two figures of the spendable amount, each computed once on the server
 * (`cashflow/spendable`), the split by envelope next to it, and the regularity of the recurring costs. The second tab («Cassa e anno») is
 * `view-cash.js`. The third, «Flussi», is the classic history view and stays where it was.
 *
 * Read only here. Whatever the server does not send (a part still switched off, a figure without data) says so in place: never a zero.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { routeHref } from './router.js';
import { spendableModel, monthBar, envelopeSplit, regularityModel, REG_CLASSES } from './cash-model.js';
import { amtHtml, cardHtml, barHtml, partMissingHtml, basisHtml } from './parts.js';
import { messageHtml } from './states.js';
import { tableHtml } from './chart.js';
import { loadCash, cashHtml, cashAfter } from './view-cash.js';

const kindOf = e => (e && e.kind) || 'error';
export const settled = async p => { try { return { ok: await p }; } catch (e) { if (e && e.name === 'AbortError') throw e; return { error: kindOf(e) }; } };

/** The quiet line of a part that failed: switched off for this person, or a real error (retry is the page's). */
export function missingHtml(h, part) {
  return partMissingHtml(h, part && part.error && (part.error === 'disabled' || part.error === 'not_found' || part.error === 'unavailable') ? 'finance.cash.part_off' : 'finance.cash.part_error');
}

/** The tabs of the zone as links (back button and bookmarks work); «Flussi» goes to the classic history view. */
export function tabsHtml(h, current, asOf = '') {
  const link = (id, label, href) => `<a class="fa-tab" href="${escHtml(href)}"${current === id ? ' aria-current="page"' : ''}>${escHtml(label)}</a>`;
  const when = asOf ? `<span class="fa-muted fa-asof">${escHtml(h.t('finance.cash.as_of', { date: h.f.day(asOf) }))}</span>` : '';
  return `<div class="fa-tabrow"><nav class="fa-tabs" aria-label="${escHtml(h.t('finance.cash.tabs_label'))}">` +
    link('month', h.t('finance.cash.tab.month'), routeHref('flows', 'month')) + link('cash', h.t('finance.cash.tab.cash'), routeHref('flows', 'cash')) +
    link('flows', h.t('finance.cash.tab.flows'), routeHref('legacy')) + `</nav>${when}</div>`;
}

const termLabel = (h, key) => h.t(`finance.cash.until.term.${key}`);

function lockHtml(h) { return `<span class="fa-lock" title="${escHtml(h.t('finance.cash.month.locked'))}">${icon('lock')}<span class="fa-sr">${escHtml(h.t('finance.cash.month.locked'))}</span></span>`; }

function noteListHtml(h, m) {
  const bits = [...m.notes.map(n => String(n)), ...m.stale.map(s => h.t('finance.cash.stale', { what: String(s) }))];
  return bits.length ? `<ul class="fa-notes">${bits.map(b => `<li>${escHtml(b)}</li>`).join('')}</ul>` : '';
}

/** «Spendibile nel mese»: the income-based plan, line by line, with a bar that is only the picture of the lines. */
export function monthCardHtml(h, m, sp) {
  if (!sp || !sp.ok) return cardHtml({ id: 'fa-cash-month', title: h.t('finance.cash.month.title'), bodyHtml: sp ? missingHtml(h, sp) : '' });
  const mod = m;
  if (!mod || !mod.month) return cardHtml({ id: 'fa-cash-month', title: h.t('finance.cash.month.title'), bodyHtml: partMissingHtml(h, 'finance.cash.month.missing') });
  const mo = mod.month;
  const segs = monthBar(mo);
  const barHtmlStr = segs.length ? `<div class="fa-split" role="img" aria-label="${escHtml(h.t('finance.cash.month.bar'))}">${segs.map((s, i) => `<i class="${s.key === 'spendable' ? 'fa-seg-free' : `fa-seg-${(i % 5) + 1}`}" style="flex:${Number((s.share * 100).toFixed(2))}"></i>`).join('')}</div>` : '';
  const rows = [`<li class="fa-line"><span>${escHtml(h.t('finance.cash.month.line.income'))}</span><span>${String(amtHtml(h, mo.income / 100))}</span></li>`]
    .concat(mo.lines.filter(l => l.cents > 0).map(l => `<li class="fa-line fa-locked"><span>${String(lockHtml(h))}${escHtml(h.t(`finance.cash.month.line.${l.key}`))}</span><span>${String(amtHtml(h, -l.cents / 100))}</span></li>`)).join('');
  const dash = h.f.money(null);
  const big = mo.spendable === null ? `<span class="fa-big">${escHtml(dash)}</span>` : `<span class="fa-big">${String(amtHtml(h, mo.spendable / 100))}</span>`;
  const bodyHtml = `<div class="fa-hero"><div>${String(big)}</div><span class="fa-chip">${escHtml(h.t('finance.cash.month.chip'))}</span></div>` +
    `<p class="fa-muted">${escHtml(h.t('finance.cash.month.formula'))}</p>${String(barHtmlStr)}<ul class="fa-lines">${String(rows)}</ul>` +
    `<p class="fa-note">${escHtml(h.t('finance.cash.month.locked_note'))}</p>${String(noteListHtml(h, mod))}`;
  return cardHtml({ id: 'fa-cash-month', title: h.t('finance.cash.month.title'), toolsHtml: `<span class="fa-chip fa-chip-dim">${escHtml(h.t('finance.cash.estimate'))}</span>`, bodyHtml, cls: 'fa-hero-card' });
}

/** «Disponibile fino alla paga»: the cash-based figure, the daily allowance and the arithmetic from the balance. */
export function untilCardHtml(h, m, sp) {
  if (!sp || !sp.ok || !m) return cardHtml({ id: 'fa-cash-until', title: h.t('finance.cash.until.title'), bodyHtml: sp ? missingHtml(h, sp) : '' });
  const u = m.until;
  if (!u || u.safe === null) return cardHtml({ id: 'fa-cash-until', title: h.t('finance.cash.until.title'), bodyHtml: partMissingHtml(h, 'finance.cash.until.missing') });
  const per = m.period;
  const left = per ? per.daysLeft : null;
  const allowance = u.allowance !== null && left ? `<div class="fa-sub-fig"><span class="fa-mid">${String(amtHtml(h, u.allowance / 100))}</span><span class="fa-muted">${escHtml(h.t('finance.cash.until.per_day', { count: left }))}</span></div>` : '';
  const used = u.periodUsedBp !== null ? h.f.pct(u.periodUsedBp / 10000, { digits: 0, signed: false }) : '';
  const usedHtml = u.periodUsedBp !== null ? `<div class="fa-prog"><span class="fa-muted">${escHtml(h.t('finance.cash.until.period_used', { pct: used }))}</span>${String(barHtml(u.periodUsedBp / 10000))}</div>` : '';
  const shortHtml = u.shortfall ? `<p class="fa-banner fa-banner-warn" role="status">${icon('warning')}<span>${escHtml(h.t('finance.cash.until.shortfall'))}</span></p>` : '';
  const rows = [];
  if (m.balance !== null) rows.push([h.t('finance.cash.until.balance'), m.balance / 100, false]);
  for (const t of m.taken) rows.push([termLabel(h, t.key), -t.cents / 100, false]);
  rows.push([h.t('finance.cash.until.result'), u.safe / 100, true]);
  const tbl = `<table class="fa-sumtable"><caption class="fa-sr">${escHtml(h.t('finance.cash.until.table'))}</caption><tbody>${rows.map(([l, v, strong]) => `<tr${strong ? ' class="fa-total"' : ''}><th scope="row">${escHtml(l)}</th><td class="fa-num">${String(amtHtml(h, v))}</td></tr>`).join('')}</tbody></table>`;
  const aside = m.setAside !== null && m.setAside > 0 ? `<p><span class="fa-chip">${escHtml(h.t('finance.cash.until.set_aside', { amount: h.f.money(m.setAside / 100) }))}</span></p>` : '';
  const pace = u.pace && u.pace.usual !== null ? `<p class="fa-muted">${escHtml(h.t('finance.cash.until.pace', { usual: h.f.money(u.pace.usual / 100), diff: h.f.money(u.pace.leftOrShort === null ? null : u.pace.leftOrShort / 100, { signed: true }) }))}</p>` : '';
  const bodyHtml = `<div class="fa-hero"><div><span class="fa-big">${String(amtHtml(h, u.safe / 100))}</span></div>${String(allowance)}</div>${shortHtml}${usedHtml}${String(tbl)}${String(aside)}${String(pace)}` +
    `<p class="fa-note"><b>${escHtml(h.t('finance.cash.why.q'))}</b> ${escHtml(h.t('finance.cash.why.a'))}</p>`;
  return cardHtml({ id: 'fa-cash-until', title: h.t('finance.cash.until.title'), toolsHtml: `<span class="fa-chip fa-chip-dim">${escHtml(h.t('finance.cash.estimate'))}</span>`, bodyHtml });
}

/** The split of the month by envelope, next to the spendable amount; the amounts are set in the classic Budget view (one editor). */
export function splitCardHtml(h, split, envPart) {
  const title = h.t('finance.cash.split.title');
  if (!envPart || !envPart.ok) return cardHtml({ id: 'fa-cash-split', title, bodyHtml: envPart ? missingHtml(h, envPart) : '' });
  if (!split || !split.rows.length) return cardHtml({ id: 'fa-cash-split', title, bodyHtml: partMissingHtml(h, 'finance.cash.split.empty') });
  const status = split.remainder === null ? '' : split.over
    ? `<span class="fa-chip fa-chip-warn">${icon('warning')}${escHtml(h.t('finance.cash.split.over', { amount: h.f.money(-split.remainder / 100) }))}</span>`
    : `<span class="fa-chip">${escHtml(h.t('finance.cash.split.under', { amount: h.f.money(split.remainder / 100) }))}</span>`;
  const rowsHtml = split.rows.map(r => {
    const ratio = r.ratio === null ? 0 : Math.min(1, r.ratio);
    const over = r.ratio !== null && r.ratio > 1;
    return `<li class="fa-env"><span class="fa-env-n">${escHtml(r.name)}</span>${String(barHtml(ratio, over ? 'fa-bar-over' : ''))}` +
      `<span class="fa-env-v fa-num">${String(amtHtml(h, r.spent === null ? null : r.spent / 100))} <span class="fa-muted">/ ${String(amtHtml(h, r.target === null ? null : r.target / 100))}</span>${over ? ` <span class="fa-chip fa-chip-warn">${escHtml(h.t('finance.cash.split.over_limit'))}</span>` : ''}</span></li>`;
  }).join('');
  const table = tableHtml({ summary: h.t('finance.cash.split.table'), caption: h.t('finance.cash.split.caption'),
    columns: [h.t('finance.cash.split.col.env'), h.t('finance.cash.split.col.limit'), h.t('finance.cash.split.col.spent'), h.t('finance.cash.split.col.left')],
    rows: split.rows.map(r => [r.name, h.f.money(r.target === null ? null : r.target / 100), h.f.money(r.spent === null ? null : r.spent / 100), h.f.money(r.available === null ? null : r.available / 100)]) });
  const bodyHtml = `<div class="fa-split-h"><span class="fa-muted">${escHtml(h.t('finance.cash.split.assigned', { amount: h.f.money(split.assigned / 100) }))}</span>${String(status)}</div>` +
    (split.over ? `<p class="fa-banner fa-banner-warn" role="status">${icon('warning')}<span>${escHtml(h.t('finance.cash.split.over_note'))}</span></p>` : '') +
    `<ul class="fa-envs">${rowsHtml}</ul>${String(table)}` +
    `<p class="fa-note">${escHtml(h.t('finance.cash.split.note'))} <a class="fa-link" href="${escHtml(routeHref('legacy'))}">${escHtml(h.t('finance.cash.split.open'))}</a></p>`;
  return cardHtml({ id: 'fa-cash-split', title, bodyHtml });
}

/** Regularity of the recurring costs: how many items per class, and the evidence of each one that is not regular. */
export function regularityCardHtml(h, reg, part) {
  const title = h.t('finance.cash.reg.title');
  if (!part || !part.ok) return cardHtml({ id: 'fa-cash-reg', title, bodyHtml: part ? missingHtml(h, part) : '' });
  if (!reg || !reg.total) return cardHtml({ id: 'fa-cash-reg', title, bodyHtml: partMissingHtml(h, 'finance.cash.reg.none') });
  const IC = { regular: 'check_circle', drifting: 'trending_up', irregular_timing: 'schedule', at_risk: 'warning', new: 'info', stopped: 'history' };
  const counts = REG_CLASSES.filter(c => reg.counts[c]).map(c => `<li class="fa-line"><span class="fa-chip fa-chip-${c === 'at_risk' ? 'warn' : 'plain'}">${icon(IC[c])}${escHtml(h.t(`finance.cash.reg.class.${c}`))}</span><span class="fa-num">${Number(reg.counts[c])}</span></li>`).join('');
  const facts = reg.items.filter(i => i.cls !== 'regular' && i.cls !== 'new').map(i => {
    const bits = [];
    if (i.driftBp !== null && i.driftBp !== 0 && (i.cls === 'drifting')) bits.push(h.t('finance.cash.reg.drift', { pct: h.f.pct(i.driftBp / 10000, { digits: 1 }) }));
    if (i.late) bits.push(h.t('finance.cash.reg.late', { count: i.late }));
    if (i.missing) bits.push(h.t('finance.cash.reg.missing', { count: i.missing }));
    return `<li><b>${escHtml(i.label || h.t('finance.cash.reg.unnamed'))}</b> <span class="fa-muted">${escHtml(h.t(`finance.cash.reg.class.${i.cls}`))}${bits.length ? ' · ' + escHtml(bits.join(', ')) : ''}</span></li>`;
  }).join('');
  const bodyHtml = `<p class="fa-muted">${escHtml(h.t('finance.cash.reg.sub', { count: reg.total }))}</p><ul class="fa-lines">${String(counts)}</ul>` +
    (facts ? `<ul class="fa-facts">${String(facts)}</ul>` : '') + `<p class="fa-note">${escHtml(h.t('finance.cash.reg.note'))}</p>`;
  return cardHtml({ id: 'fa-cash-reg', title, bodyHtml });
}

/* ═════════ the screen ═════════ */

export const flows = {
  async load(ctx) {
    const { client, route, prefs, signal, caps } = ctx;
    if (prefs.person === 'family') return { family: true };
    if (caps.cashflow !== true) return { off: true };
    const tab = route.id === 'cash' ? 'cash' : 'month';
    if (tab === 'cash') return { tab, ...(await loadCash(ctx)) };
    const [spendable, envelopes, recurring, occurrences] = await Promise.all([
      settled(client.get('cashflow/spendable', {}, { signal })),
      settled(client.get('envelopes', {}, { signal })),
      settled(client.get('cashflow/recurring', {}, { signal })),
      settled(client.get('cashflow/occurrences', {}, { signal })),
    ]);
    // nothing at all answered with the layer's own "off" word: the zone is not turned on for this person
    if (spendable.error === 'disabled' && recurring.error === 'disabled' && occurrences.error === 'disabled') return { off: true };
    return { tab, spendable, envelopes, recurring, occurrences };
  },

  render(data, ctx) {
    const { h } = ctx;
    if (data.family) return messageHtml(h, { kind: 'info', title: h.t('finance.cash.family.title'), body: h.t('finance.cash.family.body') });
    if (data.off) return messageHtml(h, { kind: 'empty', title: h.t('finance.cash.off.title'), body: h.t('finance.cash.off.body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
    if (data.tab === 'cash') return `${tabsHtml(h, 'cash', data.asOf)}${cashHtml(data, ctx)}`;
    const m = data.spendable.ok ? spendableModel(data.spendable.ok) : null;
    const split = data.envelopes.ok ? envelopeSplit(data.envelopes.ok, m && m.month) : null;
    const reg = data.recurring.ok ? regularityModel(data.recurring.ok, data.occurrences.ok) : null;
    const basis = data.spendable.ok && data.spendable.ok.basis ? `<p class="fa-basis">${escHtml(data.spendable.ok.basis)}</p>` : '';
    return `${String(tabsHtml(h, 'month', m && m.asOf))}<div class="fa-grid-ov">${String(monthCardHtml(h, m, data.spendable))}${String(untilCardHtml(h, m, data.spendable))}` +
      `${splitCardHtml(h, split, data.envelopes)}${regularityCardHtml(h, reg, data.recurring)}</div>${basis}`;
  },

  after(el, data, ctx) {
    if (data.tab === 'cash' && !data.off && !data.family) cashAfter(el, data, ctx);
  },
};

export { basisHtml };
