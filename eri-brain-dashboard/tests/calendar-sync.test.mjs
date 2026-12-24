// SPDX-License-Identifier: MPL-2.0
// «Calendar sync» card (two-way links with an external calendar): pure rules, strings in en and it, the card is wired. Invented data.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as M from '../js/tabs/calendar-sync-model.js';

const DASH = join(dirname(fileURLToPath(import.meta.url)), '..');
const NOW = Date.parse('2026-12-24T12:00:00Z');
const link = (over = {}) => ({ id: 'lnk-1', kind: 'caldav', owner: 'bob', remote_ref: '/cal/work%20team/', base_url: 'https://dav.example.test',
  enabled: true, direction: 'read', notify: 'suppress', invited: 'hold', interval_secs: 900, dry_run: true, ...over });
const run = (at, mode, report = {}, error = null) => ({ at, mode, report, error });

test('the card stays hidden while the feature is off, and shows any other failure', () => {
  for (const m of ['pim.api_off', 'pim.sync_disabled', 'pim.disabled']) assert.equal(M.featureOff({ status: 404, message: m }), true, m);
  assert.equal(M.featureOff({ status: 404, message: 'pim.not_found' }), false);
  assert.equal(M.featureOff({ status: 500, message: 'pim.api_off' }), false);
  assert.equal(M.featureOff({ status: 502, message: 'eri-pim is unreachable' }), false);
  assert.equal(M.featureOff(null), false);
});

test('the mode is what a person acts on: off, read, preview, write, both', () => {
  assert.equal(M.modeOf(link({ enabled: false })), 'off');
  assert.equal(M.modeOf(link({ dry_run: false })), 'read');
  assert.equal(M.modeOf(link({ dry_run: true })), 'read', 'a read link in preview still only reads: it also keeps the plan of what two-way would do');
  assert.equal(M.modeOf(link({ direction: 'write', dry_run: true })), 'preview');
  assert.equal(M.modeOf(link({ direction: 'both', dry_run: true })), 'preview');
  assert.equal(M.modeOf(link({ direction: 'both', dry_run: false })), 'both');
  assert.equal(M.modeOf(link({ direction: 'write', dry_run: false })), 'write');
  assert.equal(M.modeOf(link({ direction: 'nonsense', dry_run: false })), 'read');
  assert.equal(M.modeOf(null), 'off');
});

test('a preview is read as numbers: would create, update, delete, what waits, conflicts', () => {
  const p = M.planOf({ created: 3, updated: '2', deleted: 0, held_invited: 1, held_brake: 4, held_capped: 0, conflicts: 2, delete_vs_edit: 1, junk: 9 });
  assert.deepEqual(p, { create: 3, update: 2, delete: 0, pullNew: 0, pullUpdated: 0, pullDeleted: 0, held: 5, conflicts: 3 });
  assert.deepEqual(M.planOf(null), { create: 0, update: 0, delete: 0, pullNew: 0, pullUpdated: 0, pullDeleted: 0, held: 0, conflicts: 0 });
  assert.equal(M.planOf({ created: -4 }).create, 0);
});

test('the newest run of each kind is found whatever order the server sends', () => {
  const r = M.latestRuns([run('2026-12-24T10:00:00Z', 'apply'), run('2026-12-24T11:00:00Z', 'dry_run'), run('2026-12-24T09:00:00Z', 'dry_run')]);
  assert.equal(r.last.at, '2026-12-24T11:00:00Z');
  assert.equal(r.dry.at, '2026-12-24T11:00:00Z');
  assert.equal(r.apply.at, '2026-12-24T10:00:00Z');
  assert.deepEqual(M.latestRuns(undefined), { last: null, dry: null, apply: null });
});

test('a link view: the preview, why it does not write, errors as slugs, never a raw code', () => {
  const detail = { state: { first_sync_done: true }, conflict_copies: [{ uid: 'x', of: 'y' }, { uid: 'z', of: 'y' }],
    runs: [run('2026-12-24T11:50:00Z', 'dry_run', { created: 2, updated: 1, deleted: 0, write_denied: 'dry_run', held_invited: 1 }, 'weird_code')] };
  const v = M.linkView(link({ direction: 'both' }), detail, NOW);
  assert.equal(v.mode, 'preview');
  assert.equal(M.linkView(link(), detail, NOW).canGoLive, false, 'a read link has nothing to turn on for real');
  assert.deepEqual([v.plan.create, v.plan.update, v.plan.delete, v.plan.held], [2, 1, 0, 1]);
  assert.equal(v.hasPreview, true);
  assert.equal(v.denied, 'dry_run');
  assert.equal(v.error, 'other', 'an unknown code degrades to other');
  assert.equal(v.conflictCopies, 2);
  assert.equal(v.canGoLive, true, 'a preview exists and the link is still in preview');
  assert.equal(M.linkView(link(), { runs: [] }, NOW).canGoLive, false, 'no preview yet: no go-live');
  assert.equal(M.linkView(link({ dry_run: false }), detail, NOW).canGoLive, false, 'already live');
  assert.equal(M.linkView(link({ enabled: false }), { runs: [] }, NOW).never, false);
  assert.equal(M.linkView(link(), { runs: [] }, NOW).never, true);
});

test('a link that is on and has not run for a long while looks paused (kill switch or the service is down), unless it is backing off', () => {
  const old = { runs: [run('2026-12-24T08:00:00Z', 'apply')], state: { not_before: null } };
  assert.equal(M.linkView(link(), old, NOW).stale, true);
  assert.equal(M.linkView(link({ enabled: false }), old, NOW).stale, false, 'a link that is off is not paused, it is off');
  const recent = { runs: [run('2026-12-24T11:55:00Z', 'apply')] };
  assert.equal(M.linkView(link(), recent, NOW).stale, false);
  const waiting = { runs: [run('2026-12-24T08:00:00Z', 'apply', {}, 'rate_limited')], state: { not_before: '2026-12-24T13:00:00Z' } };
  const w = M.linkView(link(), waiting, NOW);
  assert.equal(w.stale, false, 'backing off on purpose');
  assert.equal(w.backoff, true);
  assert.equal(w.error, 'rate_limited');
});

test('slugs: only known words reach a translation key', () => {
  assert.equal(M.deniedSlug('kill_switch'), 'kill_switch');
  assert.equal(M.deniedSlug('x y'), 'other');
  assert.equal(M.deniedSlug(''), '');
  assert.equal(M.errorSlug('origin_mismatch'), 'origin_mismatch');
  assert.equal(M.errorSlug('<script>'), 'other');
  assert.equal(M.refusalSlug({ message: 'pim.sync.dry_run_first' }), 'sync_dry_run_first');
  assert.equal(M.refusalSlug({ message: 'pim.not_found' }), 'not_found');
  assert.equal(M.refusalSlug({ message: 'boom' }), 'other');
  assert.equal(M.refusalSlug(null), 'other');
});

test('a link is named by its calendar, never by a full address', () => {
  assert.equal(M.linkName(link()), 'work team');
  assert.equal(M.linkName(link({ remote_ref: 'work@group.example.test' })), 'work@group.example.test');
  assert.equal(M.linkName(link({ remote_ref: '/a/%E0%A4%A/' })), '%E0%A4%A');
  assert.equal(M.linkName({}), '');
});

test('adding a link: complete forms only, a CalDAV address is an origin, a new link is never asked to be on', () => {
  assert.deepEqual(M.createBody({ kind: 'caldav', remote_ref: '/cal/work/', base_url: 'https://dav.example.test', calendar: 'Calendar' }),
    { kind: 'caldav', remote_ref: '/cal/work/', account_ref: 'caldav', base_url: 'https://dav.example.test', calendar: 'calendar' });
  assert.deepEqual(M.createBody({ kind: 'google', remote_ref: 'work@group.example.test', account_ref: 'acc-1' }),
    { kind: 'google', remote_ref: 'work@group.example.test', account_ref: 'acc-1', calendar: 'calendar' });
  for (const bad of [null, {}, { kind: 'ical', remote_ref: 'x' }, { kind: 'caldav', remote_ref: '', base_url: 'https://d.example.test' },
    { kind: 'caldav', remote_ref: '/c/', base_url: 'https://d.example.test/dav' }, { kind: 'caldav', remote_ref: '/c/', base_url: 'ftp://d.example.test' },
    { kind: 'caldav', remote_ref: '/c/', base_url: 'https://d.example.test', calendar: '../x' }, { kind: 'google', remote_ref: 'c' }]) {
    assert.equal(M.createBody(bad), null, JSON.stringify(bad));
  }
  const body = M.createBody({ kind: 'google', remote_ref: 'c', account_ref: 'a' });
  for (const k of ['enabled', 'direction', 'dry_run']) assert.ok(!(k in body), `${k} is the server's default, not ours to set`);
});

test('save sends only what changed', () => {
  assert.deepEqual(M.patchBody(link(), { enabled: true, direction: 'read' }), {});
  assert.deepEqual(M.patchBody(link(), { enabled: false, direction: 'both' }), { enabled: false, direction: 'both' });
  assert.deepEqual(M.patchBody(link(), { direction: 'sideways' }), {});
  assert.deepEqual(M.patchBody(link(), null), {});
});

test('the Google choices come from the Google card accounts: ids and names, no tokens, none for an account to reconnect', () => {
  const st = { accounts: [
    { id: 'a1', email: 'bob@example.test', calendars: [{ id: 'c1', summary: 'Work', access_role: 'owner' }, { id: 'c2', access_role: 'reader' }, { summary: 'no id' }] },
    { id: 'a2', needs_reauth: true, calendars: [{ id: 'c3' }] },
    { id: 'a3', calendar_on: false, calendars: [{ id: 'c4' }] },
  ] };
  assert.deepEqual(M.googleChoices(st), [
    { account: 'a1', email: 'bob@example.test', id: 'c1', name: 'Work', writable: true },
    { account: 'a1', email: 'bob@example.test', id: 'c2', name: 'c2', writable: false },
  ]);
  assert.deepEqual(M.googleChoices(null), []);
});

// ------------------------------------------------------------------------------------------------ strings and wiring

const read = f => readFileSync(join(DASH, f), 'utf8');
const get = (d, path) => path.split('.').reduce((o, p) => (o || {})[p], d);

test('every string the card can show exists in en and it', () => {
  const keys = new Set([...read('js/tabs/calendar-sync.js').matchAll(/t\('(tab\.sistema\.calsync\.[a-z_.]+)'/g)].map(m => m[1]));
  for (const group of Object.values(M.KEY)) for (const k of Object.values(group)) keys.add(k);
  assert.ok(keys.size > 60, `${keys.size} keys`);
  // the words the model can produce are all in the tables
  for (const m of ['off', 'read', 'preview', 'write', 'both']) assert.ok(M.KEY.state[m], m);
  for (const k of M.KINDS) assert.ok(M.KEY.kind[k], k);
  for (const d of M.DIRECTIONS) assert.ok(M.KEY.direction[d], d);
  for (const c of ['kill_switch', 'global_flag_off', 'link_disabled', 'direction_read', 'first_sync', 'dry_run', 'other']) assert.equal(M.deniedSlug(c), c);
  for (const e of ['auth', 'origin_mismatch', 'recurrence_unmappable', 'other']) assert.ok(M.KEY.err[M.errorSlug(e)], e);
  for (const r of ['pim.sync.dry_run_first', 'pim.sync.exists', 'pim.not_found', 'nonsense']) assert.ok(M.KEY.refused[M.refusalSlug({ message: r })], r);
  for (const lang of ['en', 'it']) {
    const d = JSON.parse(read(`locales/${lang}.json`));
    for (const k of keys) {
      const v = get(d, k);
      assert.ok(typeof v === 'string' && v, `${lang}: ${k}`);
    }
  }
});

test('the card is mounted in My connections and talks only to the person routes', () => {
  assert.ok(read('js/settings/collegamenti.js').includes('renderCalendarSync('));
  const card = read('js/tabs/calendar-sync.js');
  assert.ok(card.includes('/v1/pim/sync/links') && card.includes('/v1/pim-sync/caldav/calendars'));
  assert.ok(!card.includes('/runner'), 'the runner port is not for a browser');
  assert.ok(card.includes('featureOff(err)'), 'the feature flag is honoured');
});
