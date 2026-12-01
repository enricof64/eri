// SPDX-License-Identifier: AGPL-3.0-only
// The shell of the redesign (js/shell-model.js): what the sidebar, the mobile
// bar and the «Altro» sheet offer. The personal shell is pinned item by item:
// a work-space change must never move it.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as SM from '../js/shell-model.js';

const PERSONAL = {
  giornata: ['oggi', 'chat', 'calendario', 'task', 'note', 'news', 'journal', 'timeline'],
  conoscenza: ['cerca', 'memorie', 'rag', 'wiki', 'grafo', 'sessioni'],
  persone: ['crm', 'messaggi', 'mappa'],
  vita: ['finanza', 'salute'],
  // Accessi and Gestisci utenti moved into Impostazioni (DESIGN.md §4).
  sistema: ['sistema'],
};

test('personal sidebar: every group and section, in order (without work spaces)', () => {
  const got = Object.fromEntries(SM.navGroups(false, false).map(g => [g.group, g.items.map(x => x.id)]));
  assert.deepEqual(got, PERSONAL);
  for (const x of SM.TABS) assert.match(x.icon, /^[a-z0-9_]+$/, x.id);
});

test('personal sidebar with work spaces: projects come first', () => {
  const got = SM.navGroups(false, true);
  assert.equal(got[0].group, 'progetti');
  assert.deepEqual(got[0].items, [{ id: 'progetti', icon: 'folder', space: true, work: true }]);
  assert.equal(got.length, Object.keys(PERSONAL).length + 1);
  const remaining = Object.fromEntries(got.slice(1).map(g => [g.group, g.items.map(x => x.id)]));
  assert.deepEqual(remaining, PERSONAL);
});

test('personal mobile bar without work spaces: Oggi · Cerca · ERI · Memorie · Altro; the sheet has the rest', () => {
  assert.deepEqual(SM.bottomItems(false, false).map(x => x.id || x.action), ['oggi', 'cerca', 'eri', 'memorie', 'more']);
  const sheet = SM.sheetItems(false, false).map(x => x.id);
  assert.ok(!sheet.includes('oggi') && !sheet.includes('cerca') && !sheet.includes('memorie'));
  const all = Object.values(PERSONAL).flat().filter(id => !['oggi', 'cerca', 'memorie'].includes(id));
  assert.deepEqual(sheet, all);
});

test('personal mobile bar with work spaces: Oggi · Progetti · ERI · Memorie · Altro; the sheet has Cerca', () => {
  assert.deepEqual(SM.bottomItems(false, true).map(x => x.id || x.action), ['oggi', 'progetti', 'eri', 'memorie', 'more']);
  const sheet = SM.sheetItems(false, true).map(x => x.id);
  assert.ok(sheet.includes('cerca') && !sheet.includes('progetti') && !sheet.includes('oggi') && !sheet.includes('memorie'));
});

test('every personal section is reachable in Personal (without work spaces)', () => {
  for (const id of Object.values(PERSONAL).flat()) assert.equal(SM.tabAllowed(id, false, false), true, id);
  assert.equal(SM.tabAllowed('nope', false, false), false);
  // «Voce» merged into Journal: the old id is an alias, not a section
  assert.equal(SM.ALIASES.voce, 'journal');
  assert.equal(SM.tabAllowed('voce', false, false), false);
  // Accessi and Gestisci utenti: aliases of Impostazioni, on their sub-section
  for (const [old, sub] of [['accessi', 'memaccess'], ['gestisci', 'gestisci']]) {
    assert.equal(SM.ALIASES[old], 'sistema');
    assert.equal(SM.SETTINGS_ALIASES[old], sub);
    assert.equal(SM.tabAllowed(old, false, false), false);
  }
});

test('progetti is reachable only when there are work spaces', () => {
  assert.equal(SM.tabAllowed('progetti', false), false);
  assert.equal(SM.tabAllowed('progetti', true), true);
  assert.equal(SM.tabAllowed('lavoro', false), false);
});

test('Modalità Lavoro: the work navigation first, every personal section still there (SPEC §131)', () => {
  const groups = SM.navGroups(true, true);
  assert.equal(groups[0].group, 'lavoro');
  const ids = groups.flatMap(g => g.items.map(x => x.id));
  for (const id of Object.values(PERSONAL).flat()) assert.ok(ids.includes(id), id);
  for (const id of ids) assert.equal(SM.tabAllowed(id, true), true, id);
  // the personal groups keep their order, minus what the work navigation shows
  const rest = groups.slice(2).map(g => g.group);
  assert.deepEqual(rest, ['giornata', 'conoscenza', 'persone', 'vita', 'sistema']);
  // the sheet of a person with work spaces offers the toggle, lens or not
  for (const lens of [false, true]) assert.ok(SM.sheetItems(lens, true).some(x => x.action === 'work-mode'));
  assert.ok(!SM.sheetItems(false, false).some(x => x.action));
  // the archive chips can offer a work space only in the sections that read one
  assert.deepEqual(SM.ARCHIVE_TABS, ['cerca', 'memorie', 'rag', 'journal', 'sessioni']);
});

test('the shell markup: segmented space switch, LAVORO pill and mobile pill hidden by default', () => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  assert.match(html, /id="space-switch" class="space-seg"[^>]*hidden/);
  assert.match(html, /id="space-badge" class="work-pill" hidden/);
  assert.match(html, /id="mh-space"[^>]*hidden/);
  // No more logo text and voice FAB in the mobile header / bar (handoff PWA).
  assert.doesNotMatch(html, /logo-s|fab-voice/);
  // theme-color for both schemes, and the light favicon.
  assert.match(html, /name="theme-color" media="\(prefers-color-scheme: light\)" content="#F7F7F5"/);
  assert.match(html, /name="theme-color" media="\(prefers-color-scheme: dark\)" content="#0C0D0F"/);
  assert.match(html, /favicon-light-32\.png"[^>]*media="\(prefers-color-scheme: light\)"/);
  const manifest = JSON.parse(readFileSync(new URL('../manifest.json', import.meta.url), 'utf8'));
  assert.equal(manifest.theme_color, '#0C0D0F');
  assert.equal(manifest.background_color, '#0C0D0F');
});

test('ERI: a hidden mobile section; on desktop the dock, hidden on the Chat tab', () => {
  const eri = SM.tabDef('eri');
  assert.ok(eri && eri.mobileOnly && eri.space, 'eri is the mobile conversation, in every space');
  assert.ok(!SM.navGroups(false).some(g => g.items.some(x => x.id === 'eri')), 'not in the sidebar');
  const css = readFileSync(new URL('../css/desktop.css', import.meta.url), 'utf8');
  assert.match(css, /html\[data-active-tab="chat"\] #dock, html\[data-active-tab="chat"\] #dock-btn \{ display: none; \}/);
  const dock = readFileSync(new URL('../js/dock.js', import.meta.url), 'utf8');
  assert.match(dock, /const WIDTH = '380px'/);
  // «vede la pagina X» is true: the page name goes into the system prompt.
  assert.match(dock, /The person is looking at the/);
});

test('no element outside a tab button carries data-tab (the click handler uses closest("[data-tab]"))', () => {
  const app = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
  assert.doesNotMatch(app, /documentElement\.dataset\.tab\b/);
  assert.doesNotMatch(readFileSync(new URL('../index.html', import.meta.url), 'utf8'), /<(html|body|main|div|nav)[^>]*\sdata-tab=/);
});

test('user switch: hidden on the chat and with one choice', () => {
  assert.equal(SM.userSwitchShown(3, 'memorie'), true);
  assert.equal(SM.userSwitchShown(3, 'oggi'), true);
  // the chat always speaks as the signed-in person (brain-assist)
  assert.equal(SM.userSwitchShown(3, 'chat'), false);
  assert.equal(SM.userSwitchShown(3, 'eri'), false);
  assert.equal(SM.userSwitchShown(1, 'memorie'), false);
  for (const id of SM.OWN_IDENTITY_TABS) assert.ok(SM.tabDef(id), id);
});

test('app.js: no space is entered — no «Tutte le sezioni», a «Modalità Lavoro» toggle instead', () => {
  const app = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
  assert.doesNotMatch(app, /space-next|space-personal|back_personal|switchTo|workSpace\(/);
  assert.match(app, /data-action="work-mode"/);
  const altro = readFileSync(new URL('../js/tabs/altro.js', import.meta.url), 'utf8');
  assert.doesNotMatch(altro, /back_personal|switchTo/);
  for (const lang of ['it', 'en']) {
    const loc = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8'));
    assert.equal(loc.app.space.back_personal, undefined, lang);
    assert.ok(loc.app.lens.label, lang);
  }
});
