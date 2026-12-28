// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), «Settings»: the person's own two switches, «Budget e cassa» (`cashflow_enabled`) and «Pianificazione» (`enabled`),
 * read from and written to `native/plan/setting`. A switch shows only when the server offers that layer; otherwise one plain line says why.
 * Turning a switch off hides the pages again and deletes nothing. The cash-flow layer rides on the plan, so turning it on turns the plan on too.
 */
import { escHtml } from '../finance/esc.js';
import { messageHtml } from './states.js';
import { settled, missingHtml, field } from './cash-parts.js';
import { cardHtml } from './parts.js';
import { settingWrite } from './cash-write.js';
import { sourceModel, sourceCardHtml, wireSource } from './view-portfolio-source.js';
import { classifyModel, classifyCardHtml, wireClassify } from './view-classify.js';

/** The two switches of a `native/plan/setting` read, or null when the server has no plan. */
export function switchesModel(setting) {
  if (!setting || typeof setting !== 'object' || setting.available !== true) return null;
  const cashflowOffered = !!(setting.features && setting.features.cashflow === true);
  return { plan: setting.enabled === true, cashflow: setting.cashflow_enabled === true && setting.enabled === true, cashflowOffered };
}

/** The body of `PUT native/plan/setting` for what the form says: the cash-flow layer needs the plan, so it forces it on. */
export function switchesPatch(plan, cashflow, offered) {
  const cf = offered && cashflow === true;
  return offered ? { enabled: plan === true || cf, cashflow_enabled: cf } : { enabled: plan === true };
}

export function switchesCardHtml(h, part, msg) {
  const title = h.t('finance.set.title');
  if (!part || !part.ok) return cardHtml({ id: 'fa-set', title, bodyHtml: part ? missingHtml(h, part) : '' });
  const m = switchesModel(part.ok);
  if (!m) return messageHtml(h, { kind: 'empty', title: h.t('finance.set.na.title'), body: h.t('finance.set.na.body') });
  const live = `<p class="fa-live-msg" id="fa-set-msg" role="status" aria-live="polite"${msg ? ` data-kind="${escHtml(msg.kind)}"` : ''}>${msg ? escHtml(h.t(msg.key)) : ''}</p>`;
  const cash = m.cashflowOffered
    ? `<label class="fa-check"><input type="checkbox" name="cashflow"${m.cashflow ? ' checked' : ''}> ${escHtml(h.t('finance.set.cashflow.name'))}</label><p class="fa-muted">${escHtml(h.t('finance.set.cashflow.sub'))}</p>`
    : `<p class="fa-muted" id="fa-set-cashflow-na">${escHtml(h.t('finance.set.cashflow.name'))}: ${escHtml(h.t('finance.set.cashflow.na'))}</p>`;
  const bodyHtml = `<form class="fa-form" data-set-form="layers">` +
    `<label class="fa-check"><input type="checkbox" name="plan"${m.plan ? ' checked' : ''}> ${escHtml(h.t('finance.set.plan.name'))}</label><p class="fa-muted">${escHtml(h.t('finance.set.plan.sub'))}</p>` +
    `${String(cash)}<div class="fa-fields"><button type="submit" class="fa-btn fa-btn-primary">${escHtml(h.t('finance.set.save'))}</button></div></form>` +
    `<p class="fa-note">${escHtml(h.t('finance.set.note'))}</p>${String(live)}`;
  return cardHtml({ id: 'fa-set', title, bodyHtml });
}

export const settings = {
  async load(ctx) {
    if (ctx.prefs.person === 'family') return { family: true };
    return { setting: await settled(ctx.client.get('native/plan/setting', {}, { signal: ctx.signal })), msg: null,
      classify: await settled(ctx.client.get('books/classification', {}, { signal: ctx.signal })), clsMsg: null,
      portfolio: await settled(ctx.client.get('native/portfolio/status', {}, { signal: ctx.signal })), srcMsg: null };
  },

  render(data, ctx) {
    const { h } = ctx;
    if (data.family) return messageHtml(h, { kind: 'info', title: h.t('finance.set.family.title'), body: h.t('finance.set.family.body') });
    const cls = classifyModel(data.classify && data.classify.ok);
    return `<p class="fa-muted">${escHtml(h.t('finance.set.intro'))}</p><div class="fa-grid-ov">${String(switchesCardHtml(h, data.setting, data.msg))}` +
      (cls ? classifyCardHtml(h, cls, data.clsMsg) : '') + sourceCardHtml(h, sourceModel(data.portfolio && data.portfolio.ok), data.srcMsg) + '</div>';
  },

  after(el, data, ctx) {
    if (data.family) return;
    const card = el.querySelector ? el.querySelector('#fa-cls') : null;
    if (card) {
      wireClassify(card, ctx.client, {
        say: (kind, key) => { data.clsMsg = { kind, key }; },
        reload: async () => { data.classify = await settled(ctx.client.get('books/classification', {}, { signal: ctx.signal })); ctx.rerender(); },
      });
    }
    const src = el.querySelector ? el.querySelector('#fa-src') : null;
    const sm = sourceModel(data.portfolio && data.portfolio.ok);
    if (src && sm) {
      wireSource(src, sm, {
        client: ctx.client,
        say: (kind, key) => { data.srcMsg = { kind, key }; },
        reload: async () => { data.portfolio = await settled(ctx.client.get('native/portfolio/status', {}, { signal: ctx.signal })); ctx.rerender(); },
      });
    }
    const form = el.querySelector('[data-set-form="layers"]');
    if (!form) return;
    form.addEventListener('submit', async e => {
      e.preventDefault();
      const offered = !!(data.setting.ok && data.setting.ok.features && data.setting.ok.features.cashflow === true);
      const patch = switchesPatch(field(form, 'plan'), field(form, 'cashflow'), offered);
      form.querySelectorAll('button').forEach(b => { b.disabled = true; });
      const res = await settingWrite(ctx.client, patch);
      data.msg = res.ok ? { kind: 'ok', key: 'finance.cash.msg.saved' } : { kind: 'error', key: `finance.cash.msg.fail.${res.failure}` };
      data.setting = await settled(ctx.client.get('native/plan/setting', {}, { signal: ctx.signal }));
      ctx.rerender();
      const head = ctx.main.querySelector('#fa-set-h');
      if (head) { head.setAttribute('tabindex', '-1'); head.focus({ preventScroll: true }); }
    });
  },
};
