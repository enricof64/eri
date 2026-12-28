// SPDX-License-Identifier: MPL-2.0
// Proposals about people (roadmap C3): the bodies of the writes, what Today lists, and the screens drawn with the real catalogs.
// Invented people only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as P from '../js/people/proactive.js';
import { personHtml, todayHtml, settingsHtml } from '../js/people/proactive-ui.js';
import { demoSource, liveSource } from '../js/people/source.js';
import { peopleH } from './_people-h.mjs';

const h = peopleH('en');
const prefs = { enabled: true, quiet_start: '21:00', quiet_end: '08:00', max_per_day: 2, birthday_lead_days: 3,
  people: { 4: { cadence_days: 30, kinds: ['birthday', 'silence'] } }, limits: { max_per_day: { min: 1, max: 2 }, birthday_lead_days: { min: 1, max: 14 } },
  cadence: { min: 7, max: 365, default: 60 } };
const rows = [{ id: '0123456789abcdef', person_id: 4, kind: 'silence', day: '2026-12-27', state: 'sent' },
  { id: 'fedcba9876543210', person_id: 4, kind: 'birthday', day: '2026-11-01', state: 'dismissed' },
  { id: 'aaaaaaaaaaaaaaaa', person_id: 9, kind: 'commitment', day: '2026-12-20', state: 'sent' },
  { id: 'bbbbbbbbbbbbbbbb', person_id: 6, kind: 'silence', day: '2026-10-01', state: 'sent' }];

test('the opt-in body carries the cadence and the kinds, and refuses what the service refuses', () => {
  assert.deepEqual(P.optInBody(4, { cadence: '45', kinds: ['silence', 'birthday', 'nonsense'] }, prefs), { people: { 4: { cadence_days: 45, kinds: ['birthday', 'silence'] } } });
  assert.equal(P.optInBody(4, { cadence: '3', kinds: ['silence'] }, prefs), null, 'below the minimum');
  assert.equal(P.optInBody(4, { cadence: '400', kinds: ['silence'] }, prefs), null, 'above the maximum');
  assert.equal(P.optInBody(4, { cadence: '30', kinds: [] }, prefs), null, 'no kind');
  assert.equal(P.optInBody(4, { cadence: '1.5', kinds: ['silence'] }, prefs), null, 'not a whole number');
  assert.deepEqual(P.optOutBody(4), { people: { 4: null } });
});

test('the settings body checks the times and the limits the service sent', () => {
  const ok = { quiet_start: '22:00', quiet_end: '07:30', max_per_day: '1', birthday_lead_days: '5' };
  assert.deepEqual(P.settingsBody(ok, prefs), { quiet_start: '22:00', quiet_end: '07:30', max_per_day: 1, birthday_lead_days: 5 });
  assert.equal(P.settingsBody({ ...ok, max_per_day: '3' }, prefs), null, 'the ceiling of two a day is the service\'s');
  assert.equal(P.settingsBody({ ...ok, quiet_start: '25:00' }, prefs), null);
  assert.equal(P.settingsBody({ ...ok, birthday_lead_days: '15' }, prefs), null);
});

test('Today lists the open proposals of the last two weeks, with names, and drops people it cannot name', () => {
  const people = [{ id: 4, name: 'Dora Moretti' }, { id: 6, name: 'Elia Rossi' }];
  const list = P.todayRows(rows, people, '2026-12-28');
  assert.deepEqual(list.map((r) => [r.id, r.name]), [['0123456789abcdef', 'Dora Moretti']], 'answered, old and unnamed ones are not listed');
});

test('the contact block: off says so, on shows the form with the saved values and this person\'s proposals only', () => {
  const off = personHtml(h, { prefs: { ...prefs, enabled: false }, rows, id: 4 });
  assert.match(off, /are off/);
  assert.match(off, /data-prop="turn-on"/);
  const on = personHtml(h, { prefs, rows, id: 4 });
  assert.match(on, /name="cadence"[^>]*value="30"/);
  assert.match(on, /name="kind-birthday" value="birthday" checked/);
  assert.doesNotMatch(on, /name="kind-commitment" value="commitment" checked/);
  assert.match(on, /It has been a while/);
  assert.match(on, /data-prop="dismiss" data-id="0123456789abcdef"/);
  assert.doesNotMatch(on, /data-id="aaaaaaaaaaaaaaaa"/, 'the proposals of someone else');
  assert.doesNotMatch(on, /data-id="fedcba9876543210"/, 'an answered proposal has no answers left');
  const fresh = personHtml(h, { prefs, rows, id: 9 });
  assert.match(fresh, /name="cadence"[^>]*value="60"/, 'the default cadence');
  assert.match(fresh, /Propose for this person/);
  assert.doesNotMatch(fresh, /Stop for this person/);
});

test('a name or an error from the server is escaped', () => {
  const html = todayHtml(h, { rows: [{ id: 'x', person_id: 1, kind: 'silence', day: '2026-12-27', state: 'sent', name: '<img src=x>' }], error: '<b>no</b>' });
  assert.doesNotMatch(html, /<img|<b>/);
  assert.equal(todayHtml(h, { rows: [], error: '' }), '', 'nothing waiting: nothing drawn');
});

test('the settings are in a closed section with the limits as input bounds', () => {
  const html = settingsHtml(h, { prefs });
  assert.match(html, /<details/);
  assert.match(html, /name="max_per_day" min="1" max="2" value="2"/);
});

test('errors: the refusals have words, a missing feature disappears', () => {
  assert.equal(P.errorKey({ code: 'people_proactive.person_only' }), 'tab.crm.prop_err_person_only');
  assert.equal(P.errorKey({ code: 'people_proactive.space_not_allowed' }), 'tab.crm.prop_err_space');
  assert.equal(P.errorKey({ message: 'something else' }), '');
  assert.equal(P.absent({ status: 404 }), true);
  assert.equal(P.absent({ status: 403, code: 'people_proactive.space_not_allowed' }), true);
  assert.equal(P.absent({ status: 500 }), false);
  for (const k of ['person_only', 'space', 'gone']) assert.ok(h.t(`tab.crm.prop_err_${k}`));
});

test('the live source calls the documented routes; the demo behaves like them', async () => {
  const seen = [];
  const assist = async (path, o) => { seen.push([path, (o && o.method) || 'GET', o && o.body]); return {}; };
  const live = liveSource({ call: async () => ({}), user: () => 'ada', assist });
  await live.proactivePrefs(); await live.putProactivePrefs({ enabled: true }); await live.proactiveProposals();
  await live.dismissProposal('0123456789abcdef'); await live.snoozeProposal('0123456789abcdef', 7);
  assert.deepEqual(seen, [['/v1/people-proactive/prefs', 'GET', undefined], ['/v1/people-proactive/prefs', 'PUT', { enabled: true }], ['/v1/people-proactive/proposals', 'GET', undefined],
    ['/v1/people-proactive/proposals/0123456789abcdef/dismiss', 'POST', undefined], ['/v1/people-proactive/proposals/0123456789abcdef/snooze', 'POST', { days: 7 }]]);
  const demo = demoSource({ today: '2026-12-28' });
  assert.equal((await demo.proactivePrefs()).people[4].cadence_days, 30);
  await demo.putProactivePrefs({ people: { 4: null, 6: { cadence_days: 14, kinds: ['silence'] } } });
  const p = await demo.proactivePrefs();
  assert.equal(p.people[4], undefined);
  assert.equal(p.people[6].cadence_days, 14);
  await demo.snoozeProposal('0123456789abcdef');
  assert.equal((await demo.proactiveProposals()).proposals[0].state, 'snoozed');
  await assert.rejects(() => demo.dismissProposal('nope'), { status: 404 });
});

test('the screens draw in Italian with the real catalog', () => {
  const it = peopleH('it');
  assert.match(personHtml(it, { prefs, rows, id: 4 }), /Farsi sentire/);
  assert.match(todayHtml(it, { rows: P.todayRows(rows, [{ id: 4, name: 'Dora Moretti' }], '2026-12-28') }), /Persone da contattare/);
});
