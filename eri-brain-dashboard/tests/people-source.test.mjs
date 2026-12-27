// SPDX-License-Identifier: MPL-2.0
// The people data source: the demo backend behaves like the service (tree both ways, suggestions as proposals, who may confirm),
// and the live backend calls the documented routes with the person's scope. Invented people.
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoSource, liveSource, demoAllowed } from '../js/people/source.js';
import * as M from '../js/people/model.js';

const TODAY = '2026-12-24';
const loc = (hostname, search) => ({ hostname, search });

test('the demo exists only on localhost with the switch', () => {
  assert.equal(demoAllowed(loc('localhost', '?people-demo=1')), true);
  assert.equal(demoAllowed(loc('127.0.0.1', '?x=1&people-demo=1')), true);
  assert.equal(demoAllowed(loc('localhost', '')), false);
  assert.equal(demoAllowed(loc('brain.example.org', '?people-demo=1')), false);
  assert.equal(demoAllowed(null), false);
});

test('demo tree: both readings, «between others», scope, proposals', async () => {
  const s = demoSource({ today: TODAY });
  const me = await s.tree(1);
  assert.equal(me.is_me, true);
  const by = (n) => me.relations.find((r) => r.name === n);
  assert.equal(by('Dora Moretti').is, 'grandparent');
  assert.equal(by('Dora Moretti').side, 'maternal');
  assert.equal(by('Cleo Lindqvist').is, 'child', 'the inverse is derived, not stored twice');
  assert.equal(by('Bruno Lindqvist').is, 'partner');
  assert.equal(by('Gino Ferrante').source, 'proposed');
  assert.ok(me.among_others.some((e) => e.person_name === 'Dora Moretti' && e.other_name === 'Gino Ferrante' && e.type === 'partner'));
  // from Dora's page: I am her grandchild, and Gino is her partner
  const dora = await s.tree(4);
  assert.equal(dora.is_me, false);
  assert.equal(dora.relations.find((r) => r.name === 'Ada Lindqvist').is, 'grandchild');
  await assert.rejects(() => s.tree(999), { status: 404 });
});

test('demo suggestions are questions: read only until proposed, then proposals a person confirms or dismisses', async () => {
  const s = demoSource({ today: TODAY });
  const sug = (await s.suggestions(3)).suggestions;
  assert.deepEqual(sug.map((x) => [x.person_name, x.type, x.other_name, x.source]), [['Bruno Lindqvist', 'parent', 'Cleo Lindqvist', 'proposed']]);
  assert.equal((await s.relations()).relations.filter((r) => r.source === 'proposed').length, 1, 'asking wrote nothing');
  assert.equal((await s.propose()).proposed, 1);
  assert.equal((await s.suggestions(3)).suggestions.length, 0, 'a proposal is not suggested twice');
  const prop = (await s.relations()).relations.find((r) => r.person_name === 'Bruno Lindqvist' && r.type === 'parent');
  assert.equal(prop.source, 'proposed');
  await s.confirmRelation(prop.id);
  assert.equal((await s.relations()).relations.find((r) => r.id === prop.id).source, 'manual');
  await s.removeRelation(prop.id);
  assert.equal((await s.relations()).relations.some((r) => r.id === prop.id), false);
});

test('demo addRelation refuses what the service refuses', async () => {
  const s = demoSource({ today: TODAY });
  await assert.rejects(() => s.addRelation({ person_id: 2, other_id: 1, type: 'partner' }), { message: 'pim.relation_exists' });
  await assert.rejects(() => s.addRelation({ person_id: 1, other_id: 2, type: 'partner' }), { message: 'pim.relation_exists' }, 'the same fact the other way round');
  await assert.rejects(() => s.addRelation({ person_id: 1, other_id: 1, type: 'friend' }), { message: 'pim.relation_to_self' });
  await assert.rejects(() => s.addRelation({ person_id: 1, other_id: 4, type: 'boss' }), { message: 'pim.unknown_relation_type' });
  const r = await s.addRelation(M.relationBody(1, { other: '8', type: 'friend' }));
  assert.equal(r.source, 'manual');
});

test('demo commitments: only a person moves a proposal; nothing goes back to proposed', async () => {
  const s = demoSource({ today: TODAY });
  const prop = (await s.allCommitments('proposed')).commitments;
  assert.equal(prop.length, 2);
  await s.setCommitment(prop[0].id, { status: 'open' });
  assert.equal((await s.allCommitments('proposed')).commitments.length, 1);
  await assert.rejects(() => s.setCommitment(prop[0].id, { status: 'proposed' }), { message: 'pim.bad_transition' });
  await s.setCommitment(prop[0].id, { status: 'done' });
  assert.equal((await s.commitments(prop[0].person_id)).commitments.find((c) => c.id === prop[0].id).status, 'done');
});

test('demo heat: counts per day, a streak, a kind filter, photo days only for a linked person', async () => {
  const s = demoSource({ today: TODAY });
  const h = await s.heat(7, 2026, []);
  assert.ok(h.days.length >= 3);
  assert.ok(h.summary.total >= 3 && h.summary.last_contact);
  const msgs = await s.heat(7, 2026, ['message']);
  assert.ok(msgs.days.every((d) => Object.keys(d.counts).every((k) => k === 'message')));
  assert.equal((await s.photos(7)).linked, true);
  assert.equal((await s.photos(4)).linked, false);
  assert.equal((await s.photos(4)).assets.length, 0);
});

test('demo merge folds the timeline, commitments and relations into the kept card', async () => {
  const s = demoSource({ today: TODAY });
  const before = (await s.interactions(4)).interactions.length;
  const dupe = (await s.interactions(8)).interactions.length;
  await s.addInteraction(8, { summary: 'From the duplicate', kind: 'note' });
  await s.merge(4, 8);
  assert.equal((await s.interactions(4)).interactions.length, before + dupe + 1);
  await assert.rejects(() => s.tree(8), { status: 404 });
  assert.equal((await s.contacts()).contacts.some((p) => p.id === 8), false);
  await assert.rejects(() => s.merge(4, 4), { message: 'merge.same' });
});

test('live source: documented routes, the person\'s scope on every call, a merge it cannot do', async () => {
  const calls = [];
  const s = liveSource({ call: async (path, opts) => { calls.push([path, opts]); return {}; }, user: () => 'ada' });
  await s.tree(5); await s.interactions(5, { kind: 'call' }); await s.heat(5, 2026, ['call', 'mail']);
  await s.confirmRelation(9); await s.setCommitment(3, { status: 'done' }); await s.photos(5);
  assert.deepEqual(calls.map((c) => c[0]), [
    '/v1/pim/people/5/tree?user_id=ada', '/v1/pim/people/5/interactions?kind=call&limit=100&user_id=ada',
    '/v1/pim/people/5/heatmap?year=2026&kind=call%2Cmail&user_id=ada', '/v1/pim/relations/9?user_id=ada',
    '/v1/pim/commitments/3?user_id=ada', '/v1/people/5/photos?limit=12&user_id=ada']);
  assert.deepEqual(calls[3][1], { method: 'PATCH', body: { user_id: 'ada' } }, 'an empty body confirms a proposal');
  assert.deepEqual(calls[4][1], { method: 'PATCH', body: { status: 'done', user_id: 'ada' } });
  await assert.rejects(() => s.merge(1, 2), { status: 501 });
  assert.equal(s.capabilities.merge, false);
  // «This is me» uses methods the Brain's pass-through forwards (it has no PUT)
  calls.length = 0;
  await s.setSelf(5, true); await s.setSelf(5, false);
  assert.deepEqual(calls, [['/v1/pim/people/5/self?user_id=ada', { method: 'POST' }], ['/v1/pim/people/5/self?user_id=ada', { method: 'DELETE' }]]);
  const off = liveSource({ call: async () => { throw Object.assign(new Error('pim.api_off'), { status: 404 }); }, user: () => 'ada' });
  assert.equal(await off.available(), false);
  assert.equal(await s.available(), true);
});

test('live: the photo link routes and the ingest candidates go to the paths the servers have, with the person id in the query or body', async () => {
  const seen = [];
  const call = async (path, o = {}) => { seen.push([o.method || 'GET', path, o.body]); return {}; };
  const assist = async (path, o = {}) => { seen.push(['ASSIST ' + (o.method || 'GET'), path, o.body]); return { candidates: [] }; };
  const s = liveSource({ call, user: () => 'ada', assist });
  await s.photoCandidates('Fiona');
  await s.photoLink(7, 'p-fiona');
  await s.photoUnlink(3);
  await s.photoSync(7);
  await s.toConfirm();
  await s.confirmCandidate('c1', 4);
  await s.dismissCandidate('c1');
  assert.deepEqual(seen, [
    ['GET', '/v1/people/photos/candidates?name=Fiona&user_id=ada', undefined],
    ['POST', '/v1/people/7/photo-link', { provider_person_id: 'p-fiona', user_id: 'ada' }],
    ['DELETE', '/v1/people/photo-links/3?user_id=ada', undefined],
    ['POST', '/v1/people/7/photos/sync', { user_id: 'ada' }],
    ['ASSIST GET', '/v1/people-ingest/candidates', undefined],
    ['ASSIST POST', '/v1/people-ingest/candidates/c1/confirm', { person_id: 4 }],
    ['ASSIST POST', '/v1/people-ingest/candidates/c1/dismiss', undefined],
  ]);
});

test('demo: link, unlink, and a confirmed or dismissed candidate leaves the list; a person of the photo library is linked once', async () => {
  const s = demoSource({ today: '2026-12-24' });
  assert.equal((await s.photoCandidates('han')).people.length, 1);
  const l = await s.photoLink(9, 'p-hana');
  await assert.rejects(() => s.photoLink(4, 'p-hana'), (e) => e.status === 409);
  assert.equal((await s.photos(9)).linked, true);
  await s.photoUnlink(l.id);
  assert.equal((await s.photos(9)).linked, false);
  assert.equal((await s.toConfirm()).candidates.length, 1);
  await s.confirmCandidate('c1', 4);
  assert.equal((await s.toConfirm()).candidates.length, 0);
  await assert.rejects(() => s.dismissCandidate('c1'), (e) => e.status === 404);
});
