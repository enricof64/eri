// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the in-chat timer cards (SPEC §33):
// `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  cleanTimer, remaining, liveState, progress, clock, controls, anyRunning, AlarmBook,
  serializeRung, parseRung,
} from '../js/chat/timers.js';

const NOW = 1_000_000_000;           // ms, this browser
const SERVER = NOW / 1000 + 30;      // the server clock is 30 s ahead

const PASTA = { id: 'tmr_a', label: 'Pasta', duration_s: 540, started_at: SERVER - 40,
  ends_at: SERVER + 500, remaining_s: 500, state: 'running', phone: false, server_now: SERVER };

test('cleanTimer refuses junk and keeps the clock offset', () => {
  assert.equal(cleanTimer(null), null);
  assert.equal(cleanTimer({ label: 'x' }), null);
  const tm = cleanTimer(PASTA, NOW);
  assert.equal(tm.label, 'Pasta');
  assert.equal(tm.offset, 30);
  assert.equal(cleanTimer({ id: 'x', state: 'weird' }, NOW).state, 'done');
});

test('the countdown follows the server clock, not the browser one', () => {
  const tm = cleanTimer(PASTA, NOW);
  assert.equal(remaining(tm, NOW), 500);
  assert.equal(remaining(tm, NOW + 100_000), 400);
  assert.equal(liveState(tm, NOW + 500_000), 'done');
  assert.equal(remaining(tm, NOW + 600_000), 0);
  assert.ok(Math.abs(progress(tm, NOW) - 40 / 540) < 0.01);
  assert.equal(progress(tm, NOW + 600_000), 1);
});

test('clock formats minutes and hours', () => {
  assert.equal(clock(540), '9:00');
  assert.equal(clock(65), '1:05');
  assert.equal(clock(3909), '1:05:09');
  assert.equal(clock(-3), '0:00');
});

test('controls: a phone timer can only be closed; ended or read-only, none', () => {
  const web = cleanTimer(PASTA, NOW);
  assert.deepEqual(controls(web, { nowMs: NOW }), ['pause', 'add', 'cancel']);
  assert.deepEqual(controls({ ...web, state: 'paused' }, { nowMs: NOW }), ['resume', 'add', 'cancel']);
  assert.deepEqual(controls({ ...web, phone: true }, { nowMs: NOW }), ['cancel']);
  assert.deepEqual(controls(web, { nowMs: NOW, readOnly: true }), []);
  assert.deepEqual(controls(web, { nowMs: NOW + 600_000 }), []);
  assert.ok(anyRunning([web], NOW));
  assert.ok(!anyRunning([web], NOW + 600_000));
});

test('the browser rings once, only for a timer it saw running, never for a phone one', () => {
  const book = new AlarmBook();
  const web = cleanTimer(PASTA, NOW);
  const phone = cleanTimer({ ...PASTA, id: 'tmr_p', phone: true }, NOW);
  const old = cleanTimer({ ...PASTA, id: 'tmr_old', state: 'done', ends_at: null }, NOW);
  assert.deepEqual(book.observe([web, phone, old], NOW), []);
  const rang = book.observe([web, phone, old], NOW + 501_000);
  assert.deepEqual(rang.map(x => x.id), ['tmr_a']);
  assert.deepEqual(book.observe([web, phone, old], NOW + 502_000), []);
  // a reload remembers what already rang
  const again = new AlarmBook(parseRung(serializeRung(book.rung)));
  again.observe([cleanTimer(PASTA, NOW)], NOW);
  assert.deepEqual(again.observe([cleanTimer(PASTA, NOW)], NOW + 501_000), []);
  assert.equal(parseRung('nope').size, 0);
});
