// SPDX-License-Identifier: MPL-2.0
// The summary of a person (roadmap C6) on the contact page: the model of the answer, the bodies of the writes, the block drawn with the
// real catalogs in both languages, the controller against a fake source, and the routes the live source calls. Invented people only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as S from '../js/people/summary.js';
import { summaryHtml, mountSummary } from '../js/people/summary-ui.js';
import { demoSource, liveSource } from '../js/people/source.js';
import { peopleH } from './_people-h.mjs';

const h = peopleH('en');
const machine = { person_id: 4, text: 'Dora is the grandmother, calls on Sundays.', pinned: false, generated_at: '2026-12-20T08:00:00Z', edited_at: null, origin: 'machine' };
const mine = { ...machine, text: 'My own words.', pinned: true, origin: 'owner', edited_at: '2026-12-21T08:00:00Z' };
const pinnedMachine = { ...machine, pinned: true };

test('the view tells who wrote the text and whether it may be rewritten', () => {
  assert.deepEqual(S.view({ text: null }), { has: false, text: '', pinned: false, owner: false, generatedAt: '', editedAt: '' });
  assert.equal(S.view(machine).owner, false);
  assert.equal(S.view(mine).owner, true);
  assert.equal(S.view(mine).pinned, true);
  assert.equal(S.view({ text: '   ' }).has, false);
});

test('the bodies: an own text within the limit, give-back, and a regeneration that is forced in the page language', () => {
  assert.deepEqual(S.writeBody('  hello  '), { text: 'hello' });
  assert.equal(S.writeBody('   '), null, 'an empty text is an erase: that is the delete button');
  assert.equal(S.writeBody('x'.repeat(S.MAX_TEXT + 1)), null);
  assert.deepEqual(S.unpinBody(), { pinned: false });
  assert.deepEqual(S.regenBody('it'), { lang: 'it', force: true });
});

test('what a regeneration says, and the refusals with words', () => {
  assert.equal(S.regenKey({ status: 'generated' }), 'tab.crm.sum_r_generated');
  assert.equal(S.regenKey({ status: 'skipped', reason: 'self' }), 'tab.crm.sum_r_self');
  assert.equal(S.regenKey({ status: 'skipped', reason: 'nothing_to_say' }), 'tab.crm.sum_r_nothing');
  assert.equal(S.regenKey({ status: 'weird' }), '');
  assert.equal(S.errorKey({ code: 'people.person_required' }), 'tab.crm.sum_err_person');
  assert.equal(S.errorKey({ code: 'people.model_failed' }), 'tab.crm.sum_err_model');
  assert.equal(S.errorKey({ code: 'people.pim_required' }), 'tab.crm.sum_err_pim');
  assert.equal(S.off({ status: 404, code: 'people.summary_off' }), true);
  assert.equal(S.off({ status: 500 }), false);
  for (const k of ['sum_err_person', 'sum_err_pim', 'sum_err_model', 'sum_r_unchanged', 'sum_r_pinned']) assert.ok(h.t(`tab.crm.${k}`));
});

test('a model text says so and offers regenerate, edit and delete; a kept one can be given back', () => {
  const html = summaryHtml(h, { row: machine });
  assert.match(html, /Written by the assistant/);
  assert.match(html, /Check it before you rely on it/);
  for (const a of ['regen', 'edit', 'delete']) assert.match(html, new RegExp(`data-sum="${a}"`));
  assert.doesNotMatch(html, /data-sum="unpin"/);
  const kept = summaryHtml(h, { row: pinnedMachine });
  assert.match(kept, /Kept as it is/);
  assert.match(kept, /data-sum="unpin"/);
});

test('the owner\'s own text is marked as theirs, without the model warning', () => {
  const html = summaryHtml(h, { row: mine });
  assert.match(html, /Written by you/);
  assert.doesNotMatch(html, /Check it before you rely on it/);
  assert.match(html, /data-sum="unpin"/);
});

test('no text: two ways to get one; editing shows a box with the limit; deleting asks first', () => {
  const none = summaryHtml(h, { row: { text: null } });
  assert.match(none, /No summary yet/);
  assert.match(none, /data-sum="regen"/);
  assert.match(none, /data-sum="edit"/);
  const ed = summaryHtml(h, { row: machine, editing: true });
  assert.match(ed, /<textarea[^>]*maxlength="700"/);
  assert.match(ed, /data-sum="save"/);
  const del = summaryHtml(h, { row: machine, confirmDelete: true });
  assert.match(del, /Delete this summary\?/);
  assert.match(del, /data-sum="delete-go"/);
});

test('the text, the notice and the error are escaped', () => {
  const html = summaryHtml(h, { row: { ...machine, text: '<img src=x onerror=1>' }, notice: '<b>n</b>', error: '<i>e</i>' });
  assert.doesNotMatch(html, /<img|<b>|<i>/);
});

test('the block draws in Italian with the real catalog', () => {
  const it = peopleH('it');
  assert.match(summaryHtml(it, { row: machine }), /Scritto dall’assistente/);
  assert.match(summaryHtml(it, { row: mine }), /Scritto da te/);
});

test('the live source calls the documented routes with the person in the query or body', async () => {
  const seen = [];
  const call = async (path, o) => { seen.push([path, (o && o.method) || 'GET', o && o.body]); return {}; };
  const live = liveSource({ call, user: () => 'ada', assist: async () => ({}) });
  await live.summary(4); await live.putSummary(4, { text: 'x' }); await live.deleteSummary(4); await live.regenerateSummary(4, { lang: 'en', force: true });
  assert.deepEqual(seen, [['/v1/people/4/summary?user_id=ada', 'GET', undefined], ['/v1/people/4/summary', 'PUT', { text: 'x', user_id: 'ada' }],
    ['/v1/people/4/summary?user_id=ada', 'DELETE', undefined], ['/v1/people/4/summary/regenerate', 'POST', { lang: 'en', force: true, user_id: 'ada' }]]);
});

test('the demo source behaves like the service: own text is pinned, regenerate respects it, self is skipped', async () => {
  const s = demoSource({ today: '2026-12-28' });
  assert.equal((await s.summary(4)).origin, 'machine');
  assert.equal((await s.regenerateSummary(4)).status, 'generated');
  await s.putSummary(4, { text: 'Mine.' });
  assert.equal((await s.summary(4)).origin, 'owner');
  assert.equal((await s.regenerateSummary(4)).status, 'pinned');
  await s.putSummary(4, { pinned: false });
  assert.equal((await s.regenerateSummary(4)).status, 'generated');
  assert.equal((await s.regenerateSummary(1)).status, 'skipped');
  assert.deepEqual(await s.deleteSummary(4), { person_id: 4, deleted: true });
  assert.equal((await s.summary(4)).text, null);
});

// the controller, against a fake host that only needs addEventListener, querySelector, and innerHTML
function fakeHost() {
  const handlers = {};
  return { hidden: true, innerHTML: '', addEventListener(t, f) { handlers[t] = f; }, removeEventListener() {}, querySelector() { return null; }, contains() { return true; }, handlers };
}
const click = (host, act) => host.handlers.click({ target: { closest: () => ({ dataset: { sum: act } }) }, preventDefault() {} });
const tick = () => new Promise((r) => setTimeout(r, 0));

test('the block stays hidden when the server has the feature off', async () => {
  const host = fakeHost();
  mountSummary(host, { source: { summary: async () => { throw Object.assign(new Error('people.summary_off'), { status: 404 }); } }, h, id: 4 });
  await tick();
  assert.equal(host.hidden, true);
  assert.equal(host.innerHTML, '');
});

test('regenerate asks the service in the page language and says what happened; a refusal is said in words', async () => {
  const host = fakeHost();
  const calls = [];
  let fail = false;
  const source = { summary: async () => machine,
    regenerateSummary: async (id, b) => { calls.push([id, b]); if (fail) throw Object.assign(new Error('x'), { status: 502, code: 'people.model_failed' }); return { ...machine, status: 'generated' }; } };
  mountSummary(host, { source, h, id: 4, lang: 'it' });
  await tick();
  assert.equal(host.hidden, false);
  await click(host, 'regen');
  assert.deepEqual(calls, [[4, { lang: 'it', force: true }]]);
  assert.match(host.innerHTML, /Summary written/);
  fail = true;
  await click(host, 'regen');
  assert.match(host.innerHTML, /The model did not answer/);
});

test('delete asks first, then removes, and the block offers to write one again', async () => {
  const host = fakeHost();
  let deleted = 0;
  const source = { summary: async () => machine, deleteSummary: async () => { deleted++; return { deleted: true }; } };
  mountSummary(host, { source, h, id: 4 });
  await tick();
  await click(host, 'delete');
  assert.equal(deleted, 0, 'the first click only asks');
  assert.match(host.innerHTML, /Delete this summary\?/);
  await click(host, 'delete-go');
  assert.equal(deleted, 1);
  assert.match(host.innerHTML, /No summary yet/);
});
