// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { normalizeOffer, chosenModel, canUse, turnFields, optionRows } from '../js/chat/image-mode.js';

const RAW = { enabled: true, default: 'local-image', models: [
  { id: 'local-image', label: 'local-image', paid: false, default: true },
  { id: 'cloud-image', label: 'cloud-image', paid: true, default: false }] };

test('a disabled, empty or malformed answer is not offered', () => {
  for (const r of [null, undefined, 'x', {}, { enabled: false, models: RAW.models }, { enabled: true, models: [] },
    { enabled: true, models: [{ label: 'no id' }] }, { enabled: 'true', models: RAW.models }]) assert.equal(normalizeOffer(r), null);
});

test('the offer keeps the rows and the default', () => {
  const o = normalizeOffer(RAW);
  assert.equal(o.default, 'local-image');
  assert.deepEqual(o.models.map(m => [m.id, m.paid]), [['local-image', false], ['cloud-image', true]]);
  assert.equal(normalizeOffer({ ...RAW, default: 'nope' }).default, 'local-image');
});

test('the chosen model must be one the server lists', () => {
  const o = normalizeOffer(RAW);
  assert.equal(chosenModel(o, 'cloud-image'), 'cloud-image');
  assert.equal(chosenModel(o, 'made-up'), 'local-image');
  assert.equal(chosenModel(o, ''), 'local-image');
  assert.equal(chosenModel(null, 'x'), '');
});

test('the entry is unavailable when something else owns the composer', () => {
  const o = normalizeOffer(RAW);
  assert.equal(canUse({ offer: o }), true);
  assert.equal(canUse({ offer: null }), false);
  for (const k of [{ files: 1 }, { readOnly: true }, { busy: true }, { editing: true }, { code: true }]) assert.equal(canUse({ offer: o, ...k }), false);
});

test('only a plain typed send in image mode carries mode and the model', () => {
  const o = normalizeOffer(RAW);
  const base = { offer: o, on: true, picked: 'cloud-image', text: 'a lighthouse' };
  assert.deepEqual(turnFields(base), { mode: 'image', image_model: 'cloud-image' });
  assert.deepEqual(turnFields({ ...base, picked: '' }), { mode: 'image', image_model: 'local-image' });
  for (const k of [{ on: false }, { text: '  ' }, { askAnswer: true }, { kind: 'edit' }, { kind: 'regenerate' }, { files: 2 }, { offer: null }])
    assert.deepEqual(turnFields({ ...base, ...k }), {});
});

test('paid models are labelled in the selector rows', () => {
  assert.deepEqual(optionRows(normalizeOffer(RAW), 'paid').map(r => r.label), ['local-image', 'cloud-image · paid']);
  assert.deepEqual(optionRows(null, 'paid'), []);
});
