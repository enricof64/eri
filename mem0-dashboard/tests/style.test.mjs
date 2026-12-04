// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §842: the chat's Style slider (js/chat/style.js): the stops, their wording and visibility come from the server.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as ST from '../js/chat/style.js';
import { chatModelOptions } from '../js/chat/models.js';

const opts = [-2, -1, 0, 1, 2].map(id => ({ id, label: { en: `L${id}` }, default: id === 0 }));
const row = { style_adjustable: true, style_adjustable_thinking: false, style_options: opts };

test('caps come from the server row, none when it is not adjustable', () => {
  const c = ST.styleCaps(row);
  assert.deepEqual(c.options, [-2, -1, 0, 1, 2]);
  assert.equal(c.start, 0);
  assert.equal(ST.styleCaps({ style_adjustable: false, style_adjustable_thinking: false, style_options: [] }), null);
  assert.equal(ST.styleCaps({ style_adjustable: false, style_adjustable_thinking: false, style_options: opts }), null);
  assert.equal(ST.styleCaps({}), null, 'an older server: no slider');
  assert.equal(ST.styleCaps(null), null);
});

test('visibility follows reasoning on/off (an API model may fix the temperature while it thinks)', () => {
  const c = ST.styleCaps(row);
  assert.equal(ST.styleVisible(c, false), true);
  assert.equal(ST.styleVisible(c, true), false);
  assert.equal(ST.styleVisible(null, false), false);
});

test('the stop in force and the turn field: only the id, only when it shows', () => {
  const c = ST.styleCaps(row);
  assert.equal(ST.currentStop(c, null), 0);
  assert.equal(ST.currentStop(c, 1), 1);
  assert.equal(ST.currentStop(c, 9), 0, 'an id the server does not offer is the default stop');
  assert.deepEqual(ST.turnStyle(c, 1, false), { style: 1 });
  assert.deepEqual(ST.turnStyle(c, null, false), {}, 'nothing chosen: the server uses the chat/project stop');
  assert.deepEqual(ST.turnStyle(c, 1, true), {}, 'hidden: not sent');
});

test('a chat starts from its own stop, else its project default', () => {
  assert.equal(ST.stopFor({ style: -1 }, { default_style: 2 }), -1);
  assert.equal(ST.stopFor({ style: null }, { default_style: 2 }), 2);
  assert.equal(ST.stopFor(null, { default_style: 0 }), 0);
  assert.equal(ST.stopFor(null, null), null);
});

test('wording is the server\'s, in the page language', () => {
  const c = ST.styleCaps({ ...row, style_options: [{ id: 0, label: { en: 'Neutral', it: 'Neutro' }, default: true }] });
  assert.equal(ST.styleText(c, 0, 'it'), 'Neutro');
  assert.equal(ST.styleText(c, 0, 'fr'), 'Neutral');
});

test('the model list carries each row\'s style caps', () => {
  const o = chatModelOptions({ results: [{ id: 'm', label: 'M', ...row }], default_model: { id: 'd', label: 'D', ...row } });
  assert.deepEqual(o[0].style.options, [-2, -1, 0, 1, 2]);
  assert.deepEqual(o[1].style.options, [-2, -1, 0, 1, 2]);
});
