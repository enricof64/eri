// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the chat's model selector helpers (js/chat/models.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/chat/models.js';

const REGISTRY = {
  results: [
    { id: 'local-a', label: 'Local A', provider: 'llamaswap', paid: false, available: true },
    { id: 'anthropic/model-x', label: 'Model X', paid: true, available: true,
      cost: { input_per_mtok: 3, output_per_mtok: 15, currency: 'USD' }, cost_note: 'Billed by the provider.' },
    { id: 'openai/model-y', label: 'Model Y', paid: true, available: false, reason: 'budget used up' },
    { id: 'local-a', label: 'dup' },
    { label: 'no id' },
  ],
  defaults: { chat: 'local-a' },
};

test('options: Automatic first, then the registry rows once each', () => {
  const o = M.chatModelOptions(REGISTRY);
  assert.deepEqual(o.map(x => x.key), ['', 'local-a', 'anthropic/model-x', 'openai/model-y']);
  assert.equal(o[0].auto, true);
  assert.equal(o[2].paid, true);
  assert.equal(o[2].costNote, 'Billed by the provider.');
  assert.equal(o[3].available, false);
  assert.equal(o[3].reason, 'budget used up');
  assert.deepEqual(M.chatModelOptions(null).map(x => x.key), ['']);
  assert.deepEqual(M.chatModelOptions([{ id: 'z' }]).map(x => x.key), ['', 'z']);
});

test('pickOption falls back to Automatic for unknown or unavailable models', () => {
  const o = M.chatModelOptions(REGISTRY);
  assert.equal(M.pickOption(o, 'anthropic/model-x').key, 'anthropic/model-x');
  assert.equal(M.pickOption(o, 'openai/model-y').key, '');
  assert.equal(M.pickOption(o, 'gone').key, '');
});

test('the turn model: explicit choice > reasoning toggle > none', () => {
  assert.equal(M.turnModel('anthropic/model-x', true, 'eri-high'), 'anthropic/model-x');
  assert.equal(M.turnModel('', true, 'eri-high'), 'eri-high');
  assert.equal(M.turnModel('', false, 'eri-high'), '');
  assert.equal(M.turnModel('', true, ''), '');
});

test('paid confirmation once per conversation', () => {
  const o = M.chatModelOptions(REGISTRY);
  const paid = M.pickOption(o, 'anthropic/model-x');
  const free = M.pickOption(o, 'local-a');
  assert.equal(M.needsPaidConfirm(free, 'c1', []), false);
  assert.equal(M.needsPaidConfirm(paid, 'c1', []), true);
  let list = M.rememberConfirmed([], 'c1');
  assert.equal(M.needsPaidConfirm(paid, 'c1', list), false);
  assert.equal(M.needsPaidConfirm(paid, 'c2', list), true);
  // a chat not created yet always asks
  assert.equal(M.needsPaidConfirm(paid, '', list), true);
  list = M.rememberConfirmed(list, 'c1');
  assert.deepEqual(list, ['c1']);
  assert.deepEqual(M.parseConfirmed(JSON.stringify(list)), ['c1']);
  assert.deepEqual(M.parseConfirmed('not json'), []);
  assert.deepEqual(M.parseConfirmed('{"a":1}'), []);
  const many = Array.from({ length: M.MAX_CONFIRMED + 5 }, (_, i) => `c${i}`).reduce(M.rememberConfirmed, []);
  assert.equal(many.length, M.MAX_CONFIRMED);
});

test('cost of a paid turn and conversation total', () => {
  assert.deepEqual(M.paidCost({ paid: { model: 'anthropic/model-x', input: 1000, output: 200, cost: 0.006, currency: 'USD' } }),
    { model: 'anthropic/model-x', amount: 0.006, currency: 'USD', input: 1000, output: 200 });
  assert.equal(M.paidCost({ total: 3 }), null);
  assert.equal(M.paidCost(null), null);
  assert.equal(M.paidCost({ paid: { cost: null } }), null);
  assert.deepEqual(M.usageTotal({ total: { amount: 0.12, currency: 'EUR' } }), { amount: 0.12, currency: 'EUR' });
  assert.equal(M.usageTotal({}), null);
});

test('money formatting keeps small amounts readable', () => {
  assert.equal(M.fmtMoney(0.012, 'USD', 'en'), '$0.012');
  assert.equal(M.fmtMoney(12.5, 'USD', 'en'), '$12.50');
  assert.match(M.fmtMoney(0.012, 'USD', 'it'), /^0,012\s?\$$/);
  assert.equal(M.fmtMoney(1, 'bogus', 'en'), '$1.00');
  assert.deepEqual(M.costPerMtok({ input_per_mtok: 3, output_per_mtok: 15, currency: 'USD' }, 'en'), { input: '$3.00', output: '$15.00' });
  assert.equal(M.costPerMtok(null, 'en'), null);
  assert.equal(M.costPerMtok({}, 'en'), null);
});

test('chatModelOptions: cloud models carry vendor and whose key (SPEC §73)', () => {
  const o = M.chatModelOptions([{ id: 'p1/claude-x', paid: true, cloud: true, vendor: 'anthropic', key: 'space' },
    { id: 'eri-high', paid: false }]);
  assert.equal(o[1].cloud, true);
  assert.equal(o[1].vendor, 'anthropic');
  assert.equal(o[1].spaceKey, true);
  assert.equal(o[2].cloud, false);
});

test('modelLocation: the one rule behind the picker tag (SERVER/LOCAL/API)', () => {
  assert.equal(M.modelLocation(false, false), M.LOCATION.SERVER);
  assert.equal(M.modelLocation(true, false), M.LOCATION.API);
  assert.equal(M.modelLocation(false, true), M.LOCATION.API);
  assert.equal(M.modelLocation(true, true), M.LOCATION.API);
});

test('chatModelOptions: each row carries its location tag', () => {
  const o = M.chatModelOptions([{ id: 'local-a', paid: false }, { id: 'p1/claude-x', paid: true, cloud: true }]);
  assert.equal(o[1].location, M.LOCATION.SERVER);
  assert.equal(o[2].location, M.LOCATION.API);
});

// ── the price line of the picker (per million tokens) ──
const TT = (k, p) => ({
  'tab.chat.models.price': `${p && p.input} / ${p && p.output} per M`,
  'tab.chat.models.price_free': 'free',
  'tab.chat.models.price_aria': `${p && p.input} input, ${p && p.output} output per million tokens`,
  'tab.chat.models.price_cache': `cache read ${p && p.price}`,
}[k]);

test('fmtPrice: whole amounts bare, others two to four decimals, locale and currency aware', () => {
  assert.equal(M.fmtPrice(2, 'USD', 'en'), '$2');
  assert.equal(M.fmtPrice(0.1, 'USD', 'en'), '$0.10');
  assert.equal(M.fmtPrice(0.075, 'USD', 'en'), '$0.075');
  assert.equal(M.fmtPrice(0.1, 'USD', 'it').replace(/\s/g, ' '), '0,10 $');
  assert.equal(M.fmtPrice(2.5, 'EUR', 'it').replace(/\s/g, ' '), '2,50 €');
  assert.equal(M.fmtPrice(2, 'USD', 'en', 'name'), '2 US dollars');
});

test('priceLine: API model with a price, input / output, cache read only in the title', () => {
  const o = { paid: true, cost: { input_per_mtok: 2, output_per_mtok: 10, cache_read_per_mtok: 0.2, currency: 'USD' } };
  const p = M.priceLine(o, 'en', TT);
  assert.equal(p.text, '$2 / $10 per M');
  assert.ok(!p.text.includes('cache'));
  assert.equal(p.aria, '2 US dollars input, 10 US dollars output per million tokens');
  assert.ok(p.title.includes('cache read $0.20'));
  assert.equal(M.priceLine({ paid: true, cost: { input_per_mtok: 0.6, output_per_mtok: 2.5, currency: 'EUR' } }, 'it', TT).text
    .replace(/\s/g, ' '), '0,60 € / 2,50 € per M');
});

test('priceLine: local models are free, unknown price is silent (never 0)', () => {
  assert.equal(M.priceLine({ paid: false, location: 'server' }, 'en', TT).text, 'free');
  assert.equal(M.priceLine({ auto: true, paid: false }, 'en', TT).text, 'free');
  assert.equal(M.priceLine({ paid: true, cost: null }, 'en', TT), null);
  assert.equal(M.priceLine({ paid: true, cost: {} }, 'en', TT), null);
  assert.equal(M.priceLine({ paid: true, cost: { input_per_mtok: 0, output_per_mtok: 0 } }, 'en', TT), null);
  assert.equal(M.priceLine({ paid: false, location: 'api' }, 'en', TT), null);
  assert.equal(M.priceLine(null, 'en', TT), null);
});
