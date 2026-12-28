// SPDX-License-Identifier: MPL-2.0
// «Messages and mail in the timeline» (roadmap C2 ingest): the settings the person owns, drawn with the real catalogs, and the one write.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as I from '../js/people/ingest-prefs.js';
import { demoSource, liveSource } from '../js/people/source.js';
import { peopleH } from './_people-h.mjs';

const h = peopleH('en');
const off = { enabled: false, sources: { messaging: false, mail: false }, window_days: 14, summaries: false, sources_available: ['messaging', 'mail'], window: { min: 1, max: 60 } };
const on = { ...off, enabled: true, sources: { messaging: true, mail: false }, summaries: true, window_days: 30 };

test('everything is off in the default answer and the form says what is kept', () => {
  const html = I.prefsHtml(h, { prefs: off });
  assert.match(html, /<details/);
  assert.doesNotMatch(html, /name="enabled" checked|name="summaries" checked|name="src-mail" checked/);
  assert.match(html, /Messages themselves are not stored/);
  assert.match(html, /only the summary is kept/);
  assert.match(html, /name="window_days" min="1" max="60" value="14"/);
});

test('the saved choices are the ones shown', () => {
  const html = I.prefsHtml(h, { prefs: on });
  assert.match(html, /name="enabled" checked/);
  assert.match(html, /name="src-messaging" checked/);
  assert.doesNotMatch(html, /name="src-mail" checked/);
  assert.match(html, /name="summaries" checked/);
  assert.match(html, /value="30"/);
});

test('the body carries every choice, and the number of days stays within the limits the service sent', () => {
  const form = { enabled: true, summaries: false, window_days: '21', sources: { messaging: true, mail: true } };
  assert.deepEqual(I.bodyOf(form, off), { enabled: true, summaries: false, window_days: 21, sources: { messaging: true, mail: true } });
  assert.equal(I.bodyOf({ ...form, window_days: '0' }, off), null);
  assert.equal(I.bodyOf({ ...form, window_days: '61' }, off), null);
  assert.equal(I.bodyOf({ ...form, window_days: '' }, off), null);
  assert.equal(I.bodyOf({ ...form, window_days: '2.5' }, off), null);
});

test('refusals have words; a missing feature or a work space hides the block', () => {
  assert.equal(I.errorKey({ code: 'people_ingest.person_only' }), 'tab.crm.ing_err_person');
  assert.equal(I.errorKey({ code: 'people_ingest.window' }), 'tab.crm.ing_err_values');
  assert.equal(I.absent({ status: 404 }), true);
  assert.equal(I.absent({ status: 403, code: 'people_ingest.space_not_allowed' }), true);
  assert.equal(I.absent({ status: 500 }), false);
  for (const k of ['ing_err_person', 'ing_err_space', 'ing_err_values', 'ing_saved']) assert.ok(h.t(`tab.crm.${k}`));
});

test('an error is escaped, and the block draws in Italian', () => {
  assert.doesNotMatch(I.prefsHtml(h, { prefs: off, error: '<script>x</script>', notice: '<b>' }), /<script|<b>/);
  assert.match(I.prefsHtml(peopleH('it'), { prefs: off }), /Messaggi e posta nella cronologia/);
});

test('the live source reads and writes the documented route; the demo keeps what was saved', async () => {
  const seen = [];
  const assist = async (path, o) => { seen.push([path, (o && o.method) || 'GET', o && o.body]); return {}; };
  const live = liveSource({ call: async () => ({}), user: () => 'ada', assist });
  await live.ingestPrefs(); await live.putIngestPrefs({ enabled: true });
  assert.deepEqual(seen, [['/v1/people-ingest/prefs', 'GET', undefined], ['/v1/people-ingest/prefs', 'PUT', { enabled: true }]]);
  const demo = demoSource({ today: '2026-12-28' });
  assert.equal((await demo.ingestPrefs()).enabled, false);
  await demo.putIngestPrefs({ enabled: true, sources: { mail: true } });
  const p = await demo.ingestPrefs();
  assert.equal(p.enabled, true);
  assert.deepEqual(p.sources, { messaging: false, mail: true });
});
