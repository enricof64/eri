// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), «Attività» (docs/dev/eri-finance-cashflow.md 23, CF15): the books of a side activity such as a let property or a freelance job. Its own income, costs,
 * net and tax reserve per month; its reserves and its forecast; its categories, assignment rules and tax rule; and the report per role of the person's accounts. It never enters the
 * spendable amount and moves no money.
 *
 * Writes are `activity_create`, `activity_category_set`, `activity_rule_set`, `activity_rule_clear` and `activity_tax_set` through cash-write.js (prepare, then write); the page is read
 * again after each one. Every figure is what the server answered: a figure it did not give is a dash.
 */
import { escHtml } from '../finance/esc.js';
import { settled, missingHtml, field, toCents } from './cash-parts.js';
import { amtHtml, cardHtml, partMissingHtml } from './parts.js';
import { messageHtml } from './states.js';
import { tableHtml } from './chart.js';
import { planWrite } from './cash-write.js';
import { routeHref } from './router.js';
import { KINDS, CATEGORY_KINDS, TAX_METHODS, activitiesModel, ledgerModel, planModel, roleReportModel, ruleConditions, toBasisPoints, bpText } from './activity-model.js';

const eur = c => (c === null || c === undefined ? null : c / 100);
const opt = (v, label, sel) => `<option value="${escHtml(v)}"${sel ? ' selected' : ''}>${escHtml(label)}</option>`;

async function loadAll({ client, signal, route }, keep = {}) {
  const list = await settled(client.get('cashflow/activities', {}, { signal }));
  const model = list.ok ? activitiesModel(list.ok) : null;
  const wanted = Number(route && route.id) || keep.id || 0;
  const cur = model && (model.find(a => a.id === wanted) || model[0]) || null;
  const [ledger, plan, report] = await Promise.all([
    cur ? settled(client.get(`cashflow/activities/${cur.id}/ledger`, { months: 12 }, { signal })) : { error: 'none' },
    cur ? settled(client.get(`cashflow/activities/${cur.id}/plan`, { months: 12 }, { signal })) : { error: 'none' },
    settled(client.get('cashflow/role-report', {}, { signal })),
  ]);
  return { list, model, cur, ledger, plan, report, msg: null };
}

/* ═════════ the list, and the form that starts one ═════════ */

export function chooserHtml(h, data) {
  const title = h.t('finance.activity.list.title');
  if (!data.list.ok) return cardHtml({ id: 'fa-act-list', title, bodyHtml: missingHtml(h, data.list) });
  const links = (data.model || []).map(a => `<li><a class="fa-link" href="${escHtml(routeHref('activity', String(a.id)))}"${data.cur && data.cur.id === a.id ? ' aria-current="page"' : ''}>${escHtml(a.label)}</a> ` +
    `<span class="fa-chip fa-chip-plain">${escHtml(h.t(`finance.activity.kind.${a.kind}`))}</span></li>`).join('');
  const form = `<form class="fa-form" data-act-form="create"><label class="fa-lbl" for="fa-act-label">${escHtml(h.t('finance.activity.create.label'))}</label>` +
    `<input id="fa-act-label" name="label" class="fa-field" maxlength="80" autocomplete="off" required>` +
    `<label class="fa-lbl" for="fa-act-kind">${escHtml(h.t('finance.activity.create.kind'))}</label><select id="fa-act-kind" name="kind" class="fa-field">${KINDS.map(k => opt(k, h.t(`finance.activity.kind.${k}`), k === 'rental')).join('')}</select>` +
    `<div class="fa-actions"><button type="submit" class="fa-btn fa-btn-s fa-btn-primary">${escHtml(h.t('finance.activity.create.save'))}</button></div></form>`;
  const body = (links ? `<ul class="fa-list">${String(links)}</ul>` : partMissingHtml(h, 'finance.activity.list.empty')) + form + `<p class="fa-note">${escHtml(h.t('finance.activity.create.note'))}</p>`;
  return cardHtml({ id: 'fa-act-list', title, bodyHtml: body });
}

/* ═════════ the ledger ═════════ */

export function ledgerHtml(h, data) {
  const title = h.t('finance.activity.ledger.title');
  if (!data.ledger.ok) return cardHtml({ id: 'fa-act-ledger', title, bodyHtml: missingHtml(h, data.ledger), cls: 'fa-span-2' });
  const m = ledgerModel(data.ledger.ok);
  if (!m || !m.months.length) return cardHtml({ id: 'fa-act-ledger', title, bodyHtml: partMissingHtml(h, 'finance.activity.ledger.empty') + (m && !m.accounts ? `<p class="fa-note">${escHtml(h.t('finance.activity.ledger.no_account'))}</p>` : ''), cls: 'fa-span-2' });
  const f = v => (v === null ? '—' : h.f.money(eur(v)));
  const y = m.years[m.years.length - 1];
  const head = y ? `<ul class="fa-lines"><li class="fa-line"><span>${escHtml(h.t('finance.activity.ledger.year', { year: y.year }))}</span><span>${String(amtHtml(h, eur(y.net)))}</span></li></ul>` : '';
  const table = tableHtml({ summary: h.t('finance.activity.ledger.table'), caption: h.t('finance.activity.ledger.title'),
    columns: [h.t('finance.activity.col.month'), h.t('finance.activity.col.income'), h.t('finance.activity.col.cost'), h.t('finance.activity.col.net'), h.t('finance.activity.col.tax')],
    rows: m.months.map(r => [r.month, f(r.income), f(r.cost), f(r.net), f(r.tax)]) });
  const notes = m.notes.length ? `<p class="fa-note">${escHtml(h.t('finance.activity.ledger.basis'))}</p>` : '';
  return cardHtml({ id: 'fa-act-ledger', title, bodyHtml: head + table + notes + `<p class="fa-note">${escHtml(h.t('finance.activity.ledger.note'))}</p>`, cls: 'fa-span-2' });
}

/* ═════════ reserves and forecast ═════════ */

export function planHtml(h, data) {
  const title = h.t('finance.activity.plan.title');
  if (!data.plan.ok) return cardHtml({ id: 'fa-act-plan', title, bodyHtml: missingHtml(h, data.plan) });
  const p = planModel(data.plan.ok);
  if (!p) return cardHtml({ id: 'fa-act-plan', title, bodyHtml: partMissingHtml(h, 'finance.activity.plan.empty') });
  const line = (key, v) => `<li class="fa-line"><span>${escHtml(h.t(key))}</span><span>${String(amtHtml(h, eur(v)))}</span></li>`;
  const lumpy = p.categories.filter(c => c.lumpy).map(c => `<li class="fa-line"><span>${escHtml(c.key)}</span><span>${String(amtHtml(h, eur(c.perMonth)))} <span class="fa-muted">${escHtml(h.t('finance.activity.plan.per_month'))}</span></span></li>`).join('');
  const last = p.months[p.months.length - 1];
  const body = `<ul class="fa-lines">${String(line('finance.activity.plan.avg_net', p.avgNet))}${String(line('finance.activity.plan.tax_month', p.taxPerMonth))}${String(line('finance.activity.plan.reserves', p.setAside))}${String(line('finance.activity.plan.sweepable', p.sweepable))}` +
    (last && last.free !== null ? line('finance.activity.plan.free', last.free) : '') + `</ul>` +
    (lumpy ? `<h3 class="fa-h3">${escHtml(h.t('finance.activity.plan.lumpy'))}</h3><ul class="fa-lines">${String(lumpy)}</ul>` : '') +
    (p.notes.length ? `<p class="fa-note">${escHtml(h.t('finance.activity.plan.thin'))}</p>` : '') + `<p class="fa-note">${escHtml(h.t('finance.activity.plan.note'))}</p>`;
  return cardHtml({ id: 'fa-act-plan', title, bodyHtml: body });
}

/* ═════════ the tax rule, the categories, the rules ═════════ */

export function taxHtml(h, a) {
  const methods = TAX_METHODS.filter(m => m !== 'computed').map(m => opt(m, h.t(`finance.activity.tax.method.${m}`), a.tax.method === m)).join('');
  const body = `<p class="fa-muted">${escHtml(h.t('finance.activity.tax.sub'))}</p><form class="fa-form" data-act-form="tax"><label class="fa-lbl" for="fa-act-tm">${escHtml(h.t('finance.activity.tax.how'))}</label>` +
    `<select id="fa-act-tm" name="method" class="fa-field">${String(methods)}</select>` +
    `<label class="fa-lbl" for="fa-act-rate">${escHtml(h.t('finance.activity.tax.rate'))}</label><input id="fa-act-rate" name="rate" class="fa-field" inputmode="decimal" autocomplete="off" value="${escHtml(a.tax.rateBp ? bpText(a.tax.rateBp) : '')}">` +
    `<label class="fa-lbl" for="fa-act-amt">${escHtml(h.t('finance.activity.tax.amount'))}</label><input id="fa-act-amt" name="amount" class="fa-field" inputmode="decimal" autocomplete="off" value="${escHtml(a.tax.amountCents ? (a.tax.amountCents / 100).toFixed(2) : '')}">` +
    `<div class="fa-actions"><button type="submit" class="fa-btn fa-btn-s fa-btn-primary">${escHtml(h.t('finance.activity.tax.save'))}</button></div></form><p class="fa-note">${escHtml(h.t('finance.activity.tax.note'))}</p>`;
  return cardHtml({ id: 'fa-act-tax', title: h.t('finance.activity.tax.title'), bodyHtml: body });
}

export function categoriesHtml(h, a) {
  const rows = a.categories.map(c => `<li class="fa-line"><span>${escHtml(c.key)}</span><span class="fa-chip fa-chip-plain">${escHtml(h.t(`finance.activity.catkind.${c.kind}`))}</span></li>`).join('');
  const form = `<form class="fa-form" data-act-form="category"><label class="fa-lbl" for="fa-act-ck">${escHtml(h.t('finance.activity.cat.key'))}</label><input id="fa-act-ck" name="key" class="fa-field" maxlength="40" autocomplete="off" required>` +
    `<label class="fa-lbl" for="fa-act-cd">${escHtml(h.t('finance.activity.cat.kind'))}</label><select id="fa-act-cd" name="kind" class="fa-field">${CATEGORY_KINDS.map(k => opt(k, h.t(`finance.activity.catkind.${k}`), k === 'cost')).join('')}</select>` +
    `<div class="fa-actions"><button type="submit" class="fa-btn fa-btn-s fa-btn-primary">${escHtml(h.t('finance.activity.cat.save'))}</button></div></form>`;
  return cardHtml({ id: 'fa-act-cats', title: h.t('finance.activity.cat.title'), bodyHtml: (rows ? `<ul class="fa-lines">${String(rows)}</ul>` : partMissingHtml(h, 'finance.activity.cat.empty')) + form });
}

export function rulesHtml(h, a) {
  const rows = a.rules.map(r => `<li class="fa-line"><span>${escHtml(h.t(`finance.activity.rule.field.${r.text.field}`))}${r.text.value ? ' ' + escHtml(r.text.value) : ''} → ${escHtml(r.category || h.t('finance.activity.rule.no_category'))}</span>` +
    `<button type="button" class="fa-btn fa-btn-s" data-act-del="${escHtml(String(r.id))}" aria-label="${escHtml(h.t('finance.activity.rule.delete_for', { text: r.text.value || '' }))}">${escHtml(h.t('finance.activity.rule.delete'))}</button></li>`).join('');
  const cats = [opt('', h.t('finance.activity.rule.no_category'), true)].concat(a.categories.map(c => opt(c.key, c.key, false))).join('');
  const form = `<form class="fa-form" data-act-form="rule"><label class="fa-lbl" for="fa-act-rf">${escHtml(h.t('finance.activity.rule.when'))}</label>` +
    `<select id="fa-act-rf" name="field" class="fa-field">${String(opt('merchant', h.t('finance.activity.rule.field.merchant'), true))}${String(opt('contains', h.t('finance.activity.rule.field.contains'), false))}</select>` +
    `<label class="fa-lbl" for="fa-act-rv">${escHtml(h.t('finance.activity.rule.value'))}</label><input id="fa-act-rv" name="value" class="fa-field" maxlength="80" autocomplete="off" required>` +
    `<label class="fa-lbl" for="fa-act-rc">${escHtml(h.t('finance.activity.rule.category'))}</label><select id="fa-act-rc" name="category" class="fa-field">${String(cats)}</select>` +
    `<div class="fa-actions"><button type="submit" class="fa-btn fa-btn-s fa-btn-primary">${escHtml(h.t('finance.activity.rule.save'))}</button></div></form>`;
  return cardHtml({ id: 'fa-act-rules', title: h.t('finance.activity.rule.title'), bodyHtml: `<p class="fa-muted">${escHtml(h.t('finance.activity.rule.sub'))}</p>` + (rows ? `<ul class="fa-lines">${String(rows)}</ul>` : partMissingHtml(h, 'finance.activity.rule.empty')) + form });
}

/* ═════════ the report per role ═════════ */

export function reportHtml(h, data) {
  const title = h.t('finance.activity.report.title');
  if (!data.report.ok) return cardHtml({ id: 'fa-act-report', title, bodyHtml: missingHtml(h, data.report), cls: 'fa-span-2' });
  const r = roleReportModel(data.report.ok);
  if (!r || !r.roles.length) return cardHtml({ id: 'fa-act-report', title, bodyHtml: partMissingHtml(h, 'finance.activity.report.empty'), cls: 'fa-span-2' });
  const f = v => h.f.money(eur(v));
  const table = tableHtml({ summary: h.t('finance.activity.report.table', { month: r.month }), caption: title,
    columns: [h.t('finance.activity.col.role'), h.t('finance.activity.col.in'), h.t('finance.activity.col.out'), h.t('finance.activity.col.net')],
    rows: r.roles.map(x => [h.t(`finance.roles.role.${x.role}`), f(x.in), f(x.out), f(x.net)]) });
  return cardHtml({ id: 'fa-act-report', title, bodyHtml: `<p class="fa-muted">${escHtml(h.t('finance.activity.report.sub', { month: r.month }))}</p>${String(table)}` +
    (r.notes.length ? `<p class="fa-note">${escHtml(h.t('finance.activity.report.several'))}</p>` : '') + `<p class="fa-note">${escHtml(h.t('finance.activity.report.note'))}</p>`, cls: 'fa-span-2' });
}

/* ═════════ the screen ═════════ */

export const activity = {
  async load(ctx) {
    if (ctx.prefs.person === 'family') return { family: true };
    if (ctx.caps.cashflow !== true) return { off: true };
    const data = await loadAll(ctx);
    if (data.list.error === 'disabled') return { off: true };
    return data;
  },

  render(data, ctx) {
    const { h } = ctx;
    const back = `<p class="fa-back"><a class="fa-link" href="${escHtml(h.href('flows', 'month'))}">← ${escHtml(h.t('finance.activity.back'))}</a></p>`;
    if (data.family) return back + messageHtml(h, { kind: 'info', title: h.t('finance.cash.family.title'), body: h.t('finance.cash.family.body') });
    if (data.off) return back + messageHtml(h, { kind: 'empty', title: h.t('finance.cash.off.title'), body: h.t('finance.cash.off.body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
    const msg = `<p class="fa-live-msg" id="fa-cash-msg" role="status" aria-live="polite"${data.msg ? ` data-kind="${escHtml(data.msg.kind)}"` : ''}>${data.msg ? escHtml(h.t(data.msg.key)) : ''}</p>`;
    const detailHtml = data.cur ? `${String(ledgerHtml(h, data))}${String(planHtml(h, data))}${String(taxHtml(h, data.cur))}${String(categoriesHtml(h, data.cur))}${String(rulesHtml(h, data.cur))}` : '';
    const titleHtml = data.cur ? `<h2 class="fa-h2">${escHtml(data.cur.label)}</h2>` : '';
    return `${String(back)}<p class="fa-muted">${escHtml(h.t('finance.activity.intro'))}</p>${String(msg)}<div class="fa-grid-ov">${String(chooserHtml(h, data))}${titleHtml}${detailHtml}${String(reportHtml(h, data))}</div>`;
  },

  after(el, data, ctx) {
    if (data.family || data.off) return;
    const done = async res => {
      const msg = res.ok ? { kind: 'ok', key: 'finance.cash.msg.done' } : { kind: 'error', key: `finance.cash.msg.fail.${res.failure}` };
      Object.assign(data, await loadAll(ctx, { id: data.cur && data.cur.id }), { msg });
      ctx.rerender();
    };
    const busy = () => { el.querySelectorAll('button').forEach(b => { b.disabled = true; }); const live = el.querySelector('#fa-cash-msg'); if (live) live.textContent = ctx.h.t('finance.cash.msg.working'); };
    const bad = key => { data.msg = { kind: 'error', key }; ctx.rerender(); };
    const id = () => data.cur && data.cur.id;
    const on = (name, fn) => el.querySelectorAll(`[data-act-form="${name}"]`).forEach(form => form.addEventListener('submit', async e => { e.preventDefault(); await fn(form); }));

    on('create', async form => {
      const label = field(form, 'label').trim();
      if (!label) return bad('finance.activity.err.label');
      busy();
      await done(await planWrite(ctx.client, 'activity_create', { label, kind: field(form, 'kind') || 'other' }));
    });
    on('category', async form => {
      const key = field(form, 'key').trim();
      if (!/^[A-Za-z0-9_.-]{1,40}$/.test(key)) return bad('finance.activity.err.key');
      busy();
      await done(await planWrite(ctx.client, 'activity_category_set', { activity: id(), key, kind: field(form, 'kind') }));
    });
    on('rule', async form => {
      const conditions = ruleConditions(field(form, 'field'), field(form, 'value'));
      if (!conditions) return bad('finance.activity.err.rule');
      busy();
      await done(await planWrite(ctx.client, 'activity_rule_set', { activity: id(), category_key: field(form, 'category'), conditions }));
    });
    on('tax', async form => {
      const method = field(form, 'method');
      const args = { activity: id(), method };
      if (method === 'percent_of_net') { const bp = toBasisPoints(field(form, 'rate')); if (bp === null) return bad('finance.activity.err.rate'); args.rate_bp = bp; }
      if (method === 'fixed_per_period') { const c = toCents(field(form, 'amount')); if (!c) return bad('finance.activity.err.amount'); args.amount_cents = c; }
      busy();
      await done(await planWrite(ctx.client, 'activity_tax_set', args));
    });
    el.querySelectorAll('[data-act-del]').forEach(b => b.addEventListener('click', async () => {
      busy();
      await done(await planWrite(ctx.client, 'activity_rule_clear', { activity: id(), rule: Number(b.dataset.actDel) }));
    }));
  },
};
