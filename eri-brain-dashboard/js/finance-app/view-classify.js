// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the «Categories» panel of Settings: what a run of the person's own rules (and, when the operator allows it, of what they
 * categorised by hand before) suggests, with Accept / Dismiss and a category field (typing another category is a manual correction), and the list of
 * categories that were applied by themselves, each with Keep / Undo. Reads `books/classification`; every edit is the two steps of the books
 * routes (`books/prepare` freezes a revision, `books/write` applies it; a manual category goes through `plan/prepare` + `plan/write`).
 * The panel stays out of the page while the books are off (the read answers 404): nothing is shown that cannot work.
 */
import { escHtml } from '../finance/esc.js';
import { cardHtml } from './parts.js';
import { writeFailure } from './cash-write.js';

export const BOOKS_OPS = ['classify_run', 'suggestion_accept', 'suggestion_reject', 'auto_undo', 'auto_keep'];
const RUN_DAYS = 90;

/** What the panel needs of a `books/classification` read, or null when there is nothing to show (books off, rules off, malformed). */
export function classifyModel(read) {
  if (!read || typeof read !== 'object' || read.rules_on !== true) return null;
  const queue = Array.isArray(read.queue) ? read.queue.filter(r => r && typeof r.tx_id === 'string') : [];
  const auto = Array.isArray(read.auto_applied) ? read.auto_applied.filter(r => r && typeof r.tx_id === 'string') : [];
  const learning = read.learning && read.learning.on === true;
  return { queue, auto, learning };
}

/** Prepare then write a books op; `{ ok: true }` or `{ ok: false, failure }`. A manual category is the plan's `category_set`. */
export async function booksWrite(client, operation, args) {
  const manual = operation === 'category_set';
  if (!manual && !BOOKS_OPS.includes(operation)) return { ok: false, failure: 'invalid' };
  const [pre, wr] = manual ? ['plan/prepare', 'plan/write'] : ['books/prepare', 'books/write'];
  try {
    const prep = await client.post(pre, { operation, args });
    await client.post(wr, { operation, args: { ...args, rev: prep && prep.rev } });
    return { ok: true };
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    return { ok: false, failure: writeFailure(e) };
  }
}

function rowLabel(h, r) {
  const day = r.day ? h.f.day(r.day) : '';
  const who = r.merchant ? r.merchant : h.t('finance.cls.unknown');
  const amount = Number.isFinite(r.cents) ? ' <span class="fa-muted">' + escHtml(h.f.money(r.cents / 100)) + '</span>' : '';
  return '<span>' + escHtml(day) + '</span> <strong>' + escHtml(who) + '</strong>' + amount;
}

const btn = (h, attr, tx, key) => '<button type="button" class="fa-btn" ' + attr + '="' + escHtml(tx) + '">' + escHtml(h.t(key)) + '</button>';

export function classifyCardHtml(h, model, msg) {
  const kind = msg ? ' data-kind="' + escHtml(msg.kind) + '"' : '';
  const live = '<p class="fa-live-msg" id="fa-cls-msg" role="status" aria-live="polite"' + kind + '>' + (msg ? escHtml(h.t(msg.key)) : '') + '</p>';
  const learn = model.learning ? '<p class="fa-muted">' + escHtml(h.t('finance.cls.learning_on')) + '</p>' : '';
  const run = '<div class="fa-fields"><button type="button" class="fa-btn fa-btn-primary" data-cls-run>' + escHtml(h.t('finance.cls.run')) + '</button></div>';
  let queue = '<p class="fa-muted">' + escHtml(h.t('finance.cls.queue_empty')) + '</p>';
  if (model.queue.length) {
    queue = '<h3>' + escHtml(h.t('finance.cls.queue')) + '</h3><ul class="fa-list">' + model.queue.map(r => {
      const cid = 'fa-cls-c-' + r.tx_id;
      return '<li class="fa-row" data-cls-tx="' + escHtml(r.tx_id) + '"><div>' + rowLabel(h, r) + '<br><span class="fa-muted">' + escHtml(r.rationale || '') + '</span></div>' +
        '<label class="fa-sr" for="' + escHtml(cid) + '">' + escHtml(h.t('finance.cls.category')) + '</label>' +
        '<input class="fa-field" id="' + escHtml(cid) + '" name="category" maxlength="60" value="' + escHtml(r.category) + '" data-suggested="' + escHtml(r.category) + '">' +
        btn(h, 'data-cls-accept', r.tx_id, 'finance.cls.accept') + btn(h, 'data-cls-dismiss', r.tx_id, 'finance.cls.dismiss') + '</li>';
    }).join('') + '</ul>';
  }
  let auto = '';
  if (model.auto.length) {
    auto = '<h3>' + escHtml(h.t('finance.cls.auto')) + '</h3><ul class="fa-list">' + model.auto.map(r =>
      '<li class="fa-row" data-cls-auto="' + escHtml(r.tx_id) + '"><div>' + rowLabel(h, r) + ' <span>' + escHtml(r.category) + '</span></div>' +
      btn(h, 'data-cls-keep', r.tx_id, 'finance.cls.keep') + btn(h, 'data-cls-undo', r.tx_id, 'finance.cls.undo') + '</li>').join('') + '</ul>';
  }
  const body = '<p class="fa-muted">' + escHtml(h.t('finance.cls.intro')) + '</p>' + learn + run + queue + auto + live;
  return cardHtml({ id: 'fa-cls', title: h.t('finance.cls.title'), bodyHtml: body });
}

/** Wires the buttons; `reload()` re-reads the classification and re-renders, `say(kind, key)` shows the live message. */
export function wireClassify(el, client, { reload, say }) {
  const done = async (res, okKey) => { say(res.ok ? 'ok' : 'error', res.ok ? okKey : `finance.cash.msg.fail.${res.failure}`); await reload(); };
  const on = (sel, fn) => el.querySelectorAll(sel).forEach(b => b.addEventListener('click', async () => {
    el.querySelectorAll('button').forEach(x => { x.disabled = true; });
    await fn(b);
  }));
  on('[data-cls-run]', async () => done(await booksWrite(client, 'classify_run', { days: RUN_DAYS, use_model: false }), 'finance.cls.msg.run'));
  on('[data-cls-accept]', async b => {
    const tx = b.dataset.clsAccept;
    const input = el.querySelector(`[data-cls-tx="${tx}"] [name="category"]`);
    const typed = input ? String(input.value || '').trim() : '';
    if (input && typed && typed !== input.dataset.suggested) {
      const res = await booksWrite(client, 'category_set', { tx_id: tx, category: typed, always: false });
      if (res.ok) await booksWrite(client, 'suggestion_reject', { tx_id: tx });
      return done(res, 'finance.cls.msg.set');
    }
    return done(await booksWrite(client, 'suggestion_accept', { tx_id: tx }), 'finance.cls.msg.set');
  });
  on('[data-cls-dismiss]', async b => done(await booksWrite(client, 'suggestion_reject', { tx_id: b.dataset.clsDismiss }), 'finance.cls.msg.dismissed'));
  on('[data-cls-keep]', async b => done(await booksWrite(client, 'auto_keep', { tx_id: b.dataset.clsKeep }), 'finance.cls.msg.kept'));
  on('[data-cls-undo]', async b => done(await booksWrite(client, 'auto_undo', { tx_id: b.dataset.clsUndo }), 'finance.cls.msg.undone'));
}
