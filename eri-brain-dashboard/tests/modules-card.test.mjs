// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { installDomStub } from './_instance-dom.mjs';
import { moduleRows, toggleMap, PRESENTATION_ONLY } from '../js/settings/instance-fields-model.js';

const data = {
  fields: { modules: { value: { news: false } } },
  toggleable_modules: ['health', 'news', 'crews', 'wiki'],
  module_pins: { crews: { 'brain-assist': { env_var: 'CREWS', value: true } } },
};
const caps = { modules: { health: true, news: true, crews: true, wiki: false }, sources: { health: 'default', news: 'stored', crews: 'config', wiki: 'env' } };

test('one row per toggleable module; saved value wins over the resolved one', () => {
  const rows = moduleRows(data, caps);
  assert.deepEqual(rows.map(r => r.name), ['health', 'news', 'crews', 'wiki']);
  const by = Object.fromEntries(rows.map(r => [r.name, r]));
  assert.equal(by.news.on, false); assert.equal(by.news.saved, true);
  assert.equal(by.health.on, true); assert.equal(by.health.saved, false);
});

test('pinned and ERI_MODULES-listed modules are locked, presentation-only ones are marked', () => {
  const by = Object.fromEntries(moduleRows(data, caps).map(r => [r.name, r]));
  assert.deepEqual(by.crews.pin, { service: 'brain-assist', var: 'CREWS' }); assert.ok(by.crews.locked);
  assert.ok(by.wiki.locked);                                      // source env
  assert.ok(!by.health.locked && by.health.presentationOnly && !by.crews.presentationOnly);
  for (const n of ['health', 'crm', 'map', 'news', 'work', 'tasks', 'tarot', 'ops']) assert.ok(PRESENTATION_ONLY.includes(n));
});

test('the PATCH carries the whole saved map plus the changes; an empty map forgets', () => {
  assert.deepEqual(toggleMap(data, { health: false }), { news: false, health: false });
  assert.equal(toggleMap({ fields: { modules: { value: {} } } }, {}), null);
});

test('the card renders a note for presentation-only modules and read-only env rows', async () => {
  installDomStub();
  const { modulesHtml, moduleChanges } = await import('../js/settings/moduli.js');
  const html = modulesHtml({ ...data, readonly: { ERI_MODULES: 'a,b', SPACES_ENABLED: '' } }, caps);
  assert.match(html, /data-presentation/); assert.match(html, /ERI_MODULES/); assert.match(html, /SPACES_ENABLED/);
  assert.match(html, /id="mod-crews"[^>]*disabled/);
  assert.equal(typeof moduleChanges, 'function');
});
