// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { catalog } from './_finance-h.mjs';
import { PERIODS, NW_VIEWS, ALLOC_DIMS } from '../js/finance/contract.js';

const dir = new URL('../js/finance/', import.meta.url);
// contract.js / client.js hold the server's error CODES (`finance.view_disabled`…), which are not catalog keys: only the files that call t() are scanned.
const SRC = ['screens.js', 'plan-screens.js', 'page.js', 'data-tab.js', 'split-tab.js'].map(f => readFileSync(new URL(f, dir), 'utf8')).join('\n')
  + readFileSync(new URL('../js/tabs/finanza.js', import.meta.url), 'utf8');

test('every literal finance.* key used in the code exists in English AND Italian', () => {
  const en = catalog('en'), it = catalog('it');
  const used = new Set([...SRC.matchAll(/'(finance\.[A-Za-z0-9_.]*[A-Za-z0-9_])'/g)].map(m => m[1]));
  assert.ok(used.size > 80, 'found ' + used.size);
  for (const k of used) { assert.ok(k in en, 'en: ' + k); assert.ok(k in it, 'it: ' + k); }
});

test('the dynamic key families are complete in both languages', () => {
  const families = {
    'finance.period.': PERIODS, 'finance.period.short.': PERIODS, 'finance.nwshort.': NW_VIEWS, 'finance.nw.': NW_VIEWS, 'finance.alloc.dim.': ALLOC_DIMS,
    'finance.inv.tab.': ['positions', 'performance', 'lots', 'movements', 'dividends'],
    'finance.attention.kind.': ['stale_prices', 'frozen_account', 'consent_expiring', 'anomaly', 'missing_price', 'negative_cash'],
    'finance.severity.': ['alert', 'warn', 'info'],
    'finance.budget.view.': ['overview', 'categories', 'flows', 'recurring', 'limits', 'month', 'transfers', 'subscriptions', 'afford'],
    'finance.plan.wf.': ['income', 'fixed', 'recurring', 'variable', 'invested', 'remaining', 'deficit'],
    'finance.plan.kind.': ['fixed', 'flexible', 'system'],
    'finance.plan.rollover.': ['carry', 'cap'],
    'finance.plan.af.verdict.': ['room', 'tight', 'buffer', 'no', 'unknown'],
    'finance.plan.af.term.': ['L', 'I', 'B', 'R', 'E', 'V', 'C', 'safe', 'X', 'after'],
    'finance.plan.sub.cad.': ['weekly', 'biweekly', 'monthly', 'quarterly', 'semiannual', 'annual'],
    'finance.plan.sub.state.': ['paused', 'ended', 'maybe'],
    'finance.plan.sub.ev.': ['price_up', 'price_down', 'late', 'ended_candidate', 'renewal', 'trial_to_paid', 'overlap'],
    'finance.cadence.': ['weekly', 'monthly', 'quarterly', 'yearly'],
    'finance.nav.': ['today', 'portfolio', 'budget', 'household', 'data', 'assets'],
    'finance.as.cat.': ['real_estate', 'vehicle', 'watch', 'precious_metal', 'art', 'collection', 'jewellery', 'business', 'other'],
    'finance.split.bucket.': ['groceries', 'home', 'utilities', 'transport', 'leisure', 'other'],
    'finance.split.kind.': ['equal', 'income-proportional', 'by-category'],
    'finance.data.kind.': ['bank', 'savings', 'cash'],
    'finance.movement.': ['buy', 'sell', 'dividend', 'deposit', 'withdrawal', 'fee', 'interest', 'tax', 'transfer'],
  };
  for (const lang of ['en', 'it']) {
    const c = catalog(lang);
    for (const [prefix, ids] of Object.entries(families)) for (const id of ids) assert.ok(`${prefix}${id}` in c, `${lang}: ${prefix}${id}`);
    for (const s of ['disabled', 'not_linked', 'no_bank', 'unavailable', 'provider', 'timeout', 'not_found', 'empty', 'error']) {
      assert.ok(`finance.state.${s}.title` in c && `finance.state.${s}.body` in c, `${lang}: state ${s}`);
    }
  }
});

test('the two catalogs have the same keys and the same placeholders', () => {
  const en = catalog('en'), it = catalog('it');
  assert.deepEqual(Object.keys(en).sort(), Object.keys(it).sort());
  const ph = s => [...String(s).matchAll(/\{(\w+)\}/g)].map(m => m[1]).sort().join(',');
  for (const k of Object.keys(en)) assert.equal(ph(it[k]), ph(en[k]), 'placeholders of ' + k);
});

test('no string is hard-coded in the screens: every visible text goes through t()', () => {
  // text nodes between tags that contain letters and are not an interpolation: a cheap tripwire for a forgotten literal
  const screens = readFileSync(new URL('screens.js', dir), 'utf8');
  const stray = [...screens.matchAll(/>([A-Za-z][A-Za-z ]{3,})</g)].map(m => m[1]);
  assert.deepEqual(stray, []);
  const plan = readFileSync(new URL('plan-screens.js', dir), 'utf8') + readFileSync(new URL('plan-charts.js', dir), 'utf8');
  assert.deepEqual([...plan.matchAll(/>([A-Za-z][A-Za-z ]{3,})</g)].map(m => m[1]), []);
});
