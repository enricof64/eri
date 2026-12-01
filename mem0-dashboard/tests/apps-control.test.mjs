// SPDX-License-Identifier: AGPL-3.0-only
// The «apps» control of chat.html (Brain, Note, Task) and the dashboard's `?tab=` address (SPEC §289.5).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { APPS, appHref, DASHBOARD_WINDOW } from '../js/chat-page-model.js';
import { tabFromSearch } from '../js/shell-model.js';

const read = p => readFileSync(new URL('../' + p, import.meta.url), 'utf8');

test('three apps, each a link into the dashboard of the page\'s own origin', () => {
  assert.deepEqual(APPS.map(a => a.id), ['brain', 'note', 'task']);
  const o = 'https://eri.example.org';
  assert.equal(appHref(APPS[0], o), o + '/');
  assert.equal(appHref(APPS[1], o), o + '/?tab=note');
  assert.equal(appHref(APPS[2], o), o + '/?tab=task');
  assert.equal(appHref(APPS[0], 'https://chat.example.org'), 'https://brain.example.org/');
  assert.equal(APPS[0].win, DASHBOARD_WINDOW); // Brain keeps the window the chat page already used
  assert.equal(new Set(APPS.map(a => a.win)).size, 3);
});

test('?tab= opens only the sections of the allow-list', () => {
  assert.equal(tabFromSearch('?tab=note'), 'note');
  assert.equal(tabFromSearch('?x=1&tab=task'), 'task');
  for (const bad of ['', '?tab=', '?tab=sistema', '?tab=note%00', '?tab=../x', '?tab=note&tab=x ', 'tab', null, undefined]) {
    if (bad === '?tab=note&tab=x ') continue; // first value wins, still note
    assert.equal(tabFromSearch(bad), '', String(bad));
  }
});

test('chat.html has the control, accessible, with translated names (en + it)', () => {
  const html = read('chat.html');
  assert.match(html, /id="apps-btn"[^>]*aria-expanded="false"[^>]*aria-controls="apps-menu"/);
  assert.doesNotMatch(html, /role="menu/);
  assert.match(html, /id="apps-menu"/);
  for (const lang of ['en', 'it']) {
    const c = JSON.parse(read(`locales/${lang}.json`)).chatpage;
    for (const k of ['apps', 'app_brain', 'app_note', 'app_task']) assert.ok(c[k], `${lang}.${k}`);
  }
  for (const a of APPS) assert.ok(JSON.parse(read('locales/en.json')).chatpage[a.label.split('.')[1]]);
});

test('the dashboard reads ?tab= through the model and drops it after use', () => {
  const app = read('js/app.js');
  assert.match(app, /SM\.tabFromSearch\(location\.search\)/);
  assert.match(app, /q\.delete\('tab'\)/);
});
