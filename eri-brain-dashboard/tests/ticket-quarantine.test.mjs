// SPDX-License-Identifier: MPL-2.0
// Quarantine of external tracker text (0043) in the web board: the owner's view, the two decisions,
// the strings in both languages, and the way in (eri-brain-api under /api/, never the internal door).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const dig = (o, k) => k.split('.').reduce((a, p) => (a && typeof a === 'object' ? a[p] : undefined), o);   // the generated locales are nested
const KEYS = ['quarantined', 'quarantine.hint', 'quarantine.none', 'quarantine.approve', 'quarantine.dismiss',
  'quarantine.comment_on', 'quarantine.by', 'quarantine.approved', 'quarantine.dismissed'].map(k => `tab.ticket.${k}`);

test('the board reads the pending list and decides with POST on eri-brain-api, through /api/', () => {
  const api = read('../js/work/api.js');
  assert.match(api, /quarantine = sid => mem\(sid, `\$\{S\(sid\)\}\/quarantine`\)/);                 // a read
  assert.match(api, /\/quarantine\/\$\{enc\(id\)\}\/\$\{action === 'approve' \? 'approve' : 'dismiss'\}`, \{ method: 'POST'/);
  const conf = read('../nginx.conf');
  assert.match(conf, /location \/api\/v1\/internal\/ \{ return 404; \}/);    // the agents' door is never reachable from a browser
  assert.ok(!/quarantine/.test(conf), 'no assist allowlist entry: the routes are on eri-brain-api');
});

test('the Quarantined view appears only when something waits, and offers Approve and Dismiss', () => {
  const src = read('../js/tabs/ticket.js');
  assert.match(src, /heldCount\(\) \? \[\['quarantine'/);                  // the view exists only with pending items
  assert.match(src, /data-held-act="approve"/);
  assert.match(src, /data-held-act="dismiss"/);
  assert.match(src, /escHtml\(String\(x\.body/);                            // the stranger's text is escaped, never HTML
});

test('every string exists in both languages and carries no bare assistant name', () => {
  for (const lang of ['en', 'it']) {
    const cat = JSON.parse(read(`../locales/${lang}.json`));
    for (const k of KEYS) assert.ok(typeof dig(cat, k) === 'string' && dig(cat, k).length, `${lang}: ${k}`);
    for (const k of KEYS) assert.ok(!/\bERI\b/.test(dig(cat, k)), `${lang}: ${k} names the assistant`);
  }
});
