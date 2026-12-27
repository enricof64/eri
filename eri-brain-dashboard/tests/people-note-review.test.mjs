// SPDX-License-Identifier: MPL-2.0
// «Notes to review»: the pure model, the HTML (real catalogs, it + en) and the controller (fake host, fake api, invented people).
import test from 'node:test';
import assert from 'node:assert/strict';
import { peopleH } from './_people-h.mjs';
import * as M from '../js/people/note-review-model.js';
import { reviewHtml, mountNoteReview, reviewApi } from '../js/people/note-review.js';

const tick = () => new Promise((r) => setTimeout(r, 0));
const settle = async () => { for (let i = 0; i < 6; i++) await tick(); };

test('a request body names exactly one target and carries the count back', () => {
  assert.deepEqual(M.actionBody('confirm', { ids: [3, '4'] }, 'nova'), { action: 'confirm', user_id: 'nova', note_ids: [3, 4] });
  assert.deepEqual(M.actionBody('keep_private', { person: 7 }, 'nova', { dry_run: true }), { action: 'keep_private', user_id: 'nova', person_id: 7, dry_run: true });
  assert.deepEqual(M.actionBody('confirm', { all: true }, 'nova', { expect_count: 5 }), { action: 'confirm', user_id: 'nova', all: true, expect_count: 5 });
  assert.throws(() => M.actionBody('delete', { all: true }, 'nova'));
  assert.deepEqual(M.dismissBody('nova', null, { dry_run: true }), { code: 'crm_only_contact', user_id: 'nova', dry_run: true });
});

test('the two-click rule: the first click arms, the same key runs, another key re-arms', () => {
  assert.deepEqual(M.clickBulk(null, 'all'), { run: false, arm: true });
  assert.deepEqual(M.clickBulk({ key: 'all', count: 3 }, 'all'), { run: true, arm: false });
  assert.deepEqual(M.clickBulk({ key: 'all', count: 3 }, 'other'), { run: false, arm: true });
});

test('a part stays out of sight when the service is off or this is not a personal act', () => {
  assert.equal(M.hiddenError({ status: 404, message: 'pim.api_off' }), true);
  assert.equal(M.hiddenError({ status: 403, message: 'pim.person_required' }), true);
  assert.equal(M.hiddenError({ status: 500, message: 'pim.database' }), false);
});

const S = (o) => ({ notes: [], more: false, total: 0, imports: 0, open: false, armed: null, error: '', done: 0, ...o });
const note = (id, body, person = 'Nova', personId = 3) => ({ id, personId, person, body, createdAt: '' });

for (const lang of ['en', 'it']) {
  test(`the panels draw in ${lang} with the real catalog and escape what came from outside`, () => {
    const h = peopleH(lang);
    assert.equal(reviewHtml(h, S(), 'person'), '');
    assert.equal(reviewHtml(h, S(), 'global'), '');
    const card = reviewHtml(h, S({ notes: [note(1, '<b>tea</b>'), note(2, 'moved')] }), 'person');
    assert.match(card, /&lt;b&gt;tea&lt;\/b&gt;/);
    assert.doesNotMatch(card, /<b>tea/);
    assert.equal((card.match(/data-nr="confirm"/g) || []).length, 2);
    assert.match(card, /data-nr="bulk-confirm"/);
    const armed = reviewHtml(h, S({ notes: [note(1, 'a'), note(2, 'b')], armed: { key: 'p-confirm', count: 2 } }), 'person');
    assert.match(armed, /2/); assert.match(armed, /data-nr="disarm"/);
    const banner = reviewHtml(h, S({ total: 71, imports: 628 }), 'global');
    assert.match(banner, /71/); assert.match(banner, /628/); assert.match(banner, /data-nr="toggle"/);
    const open = reviewHtml(h, S({ total: 71, imports: 628, open: true, notes: [note(1, 'x')] }), 'global');
    assert.match(open, /data-nr="bulk-dismiss"/); assert.match(open, /data-nr="open"/);
  });
}

function fakeHost() {
  const host = { innerHTML: '', handlers: {}, contains: () => true, addEventListener(t, f) { this.handlers[t] = f; }, removeEventListener(t) { delete this.handlers[t]; } };
  host.click = async (nr, id = '') => { await host.handlers.click({ target: { closest: () => ({ dataset: { nr, id: String(id) } }) } }); await settle(); };
  return host;
}

/** An api over invented data: 3 notes of Nova (person 3) and 2 of Luna (person 4); the log holds every call made. */
function fakeApi() {
  const db = [[1, 3, 'Nova', 'likes tea'], [2, 3, 'Nova', 'moved'], [3, 3, 'Nova', 'new job'], [4, 4, 'Luna', 'met at a fair'], [5, 4, 'Luna', 'cousin']].map(([id, p, n, b]) => ({ id, person_id: p, person_name: n, body: b }));
  const log = [];
  let imports = 2;
  const pick = (target) => db.filter((n) => (target.ids ? target.ids.includes(n.id) : target.person != null ? n.person_id === target.person : true));
  return {
    log,
    summary: async () => ({ notes_to_review: db.length, import_reviews: [{ code: 'crm_only_contact', count: imports, dismissable: true }] }),
    notes: async (o = {}) => ({ notes: db.filter((n) => o.person == null || n.person_id === o.person).slice(o.offset || 0, (o.offset || 0) + (o.limit || 50)), more: false, import_reviews: o.person === 3 ? [{ code: 'crm_only_contact', dismissable: true }] : [] }),
    act: async (action, target, extra = {}) => {
      log.push({ action, target, extra });
      const hit = pick(target);
      if (extra.expect_count != null && extra.expect_count !== hit.length) throw Object.assign(new Error('pim.review_count_changed'), { status: 409 });
      if (!extra.dry_run) for (const n of hit) db.splice(db.indexOf(n), 1);
      return { count: hit.length, applied: !extra.dry_run };
    },
    dismiss: async (person, extra = {}) => { log.push({ dismiss: person, extra }); const c = imports; if (!extra.dry_run) imports = 0; return { count: c }; },
  };
}

test('a person card: one note, then the rest in bulk with a second click that carries the count', async () => {
  const api = fakeApi(); const host = fakeHost(); let changed = 0;
  mountNoteReview(host, { api, h: peopleH('en'), mode: 'person', personId: 3, onChange: () => { changed++; } });
  await settle();
  assert.equal((host.innerHTML.match(/data-nr="confirm"/g) || []).length, 3);
  await host.click('keep', 1);
  assert.deepEqual(api.log[0], { action: 'keep_private', target: { ids: [1] }, extra: {} });
  assert.equal(changed, 1);
  assert.equal((host.innerHTML.match(/data-nr="confirm"/g) || []).length, 2);
  await host.click('bulk-confirm');           // first click: only a dry run, nothing written
  assert.deepEqual(api.log[1], { action: 'confirm', target: { person: 3 }, extra: { dry_run: true } });
  assert.match(host.innerHTML, /data-nr="disarm"/);
  assert.equal((host.innerHTML.match(/data-nr="confirm"/g) || []).length, 2);
  await host.click('bulk-confirm');           // second click: the real one, with the count it was shown
  assert.deepEqual(api.log[2], { action: 'confirm', target: { person: 3 }, extra: { expect_count: 2 } });
  assert.equal(changed, 2);
});

test('the global list: the banner, a bulk action that is refused when the count changed, and dismissing the imports', async () => {
  const api = fakeApi(); const host = fakeHost();
  mountNoteReview(host, { api, h: peopleH('en'), mode: 'global' });
  await settle();
  assert.match(host.innerHTML, /5/); assert.doesNotMatch(host.innerHTML, /data-nr="confirm"/);
  await host.click('toggle');
  assert.equal((host.innerHTML.match(/data-nr="confirm"/g) || []).length, 5);
  await host.click('bulk-keep');
  await api.act('confirm', { ids: [5] }, {});   // the list changes behind the person's back
  await host.click('bulk-keep');
  assert.match(host.innerHTML, /role="alert"/);
  assert.match(host.innerHTML, /review_count_changed/);
  await host.click('bulk-dismiss'); await host.click('bulk-dismiss');
  assert.deepEqual(api.log.at(-1), { dismiss: null, extra: { expect_count: 2 } });
});

test('a service that is off or refuses a person-only call leaves nothing on screen', async () => {
  const off = { summary: async () => { throw Object.assign(new Error('pim.api_off'), { status: 404 }); }, notes: async () => { throw Object.assign(new Error('pim.person_required'), { status: 403 }); } };
  for (const mode of ['global', 'person']) {
    const host = fakeHost(); host.innerHTML = 'x';
    mountNoteReview(host, { api: off, h: peopleH('en'), mode, personId: 3 });
    await settle();
    assert.equal(host.innerHTML, '');
  }
});

test('the live api asks the person-only routes with the profile', async () => {
  const seen = [];
  const api = reviewApi({ call: async (p, o) => { seen.push([p, o]); return {}; }, user: () => 'nova' });
  await api.summary(); await api.notes({ person: 3, limit: 10 }); await api.act('confirm', { all: true }, { dry_run: true }); await api.dismiss(null, {});
  assert.deepEqual(seen.map((s) => s[0]), ['/v1/pim/note-review?user_id=nova', '/v1/pim/note-review/notes?person_id=3&limit=10&user_id=nova', '/v1/pim/note-review', '/v1/pim/import-review/dismiss']);
  assert.equal(seen[2][1].method, 'POST');
  assert.equal(seen[2][1].body.dry_run, true);
});
