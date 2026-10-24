// The shell of the redesign (js/shell-model.js): what the sidebar, the mobile
// bar and the «Altro» sheet offer. The personal shell is pinned item by item:
// a work-space change must never move it.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as SM from '../js/shell-model.js';

const PERSONAL = {
  giornata: ['oggi', 'chat', 'calendario', 'task', 'journal', 'timeline'],
  conoscenza: ['cerca', 'memorie', 'rag', 'wiki', 'grafo', 'sessioni'],
  persone: ['crm', 'mappa'],
  vita: ['finanza', 'salute'],
  // Accessi and Gestisci utenti moved into Impostazioni (DESIGN.md §4).
  sistema: ['agentmem', 'sistema'],
};

test('personal sidebar: every group and section, in order', () => {
  const got = Object.fromEntries(SM.navGroups(false).map(g => [g.group, g.items.map(x => x.id)]));
  assert.deepEqual(got, PERSONAL);
  for (const x of SM.TABS) assert.match(x.icon, /^[a-z0-9_]+$/, x.id);
});

test('personal mobile bar: Oggi · Cerca · ERI · Memorie · Altro; the sheet has the rest', () => {
  assert.deepEqual(SM.bottomItems(false).map(x => x.id || x.action), ['oggi', 'cerca', 'eri', 'memorie', 'more']);
  const sheet = SM.sheetItems(false).map(x => x.id);
  assert.ok(!sheet.includes('oggi') && !sheet.includes('cerca') && !sheet.includes('memorie'));
  const all = Object.values(PERSONAL).flat().filter(id => !['oggi', 'cerca', 'memorie'].includes(id));
  assert.deepEqual(sheet, all);
});

test('every personal section is reachable in Personal', () => {
  for (const id of Object.values(PERSONAL).flat()) assert.equal(SM.tabAllowed(id, false), true, id);
  assert.equal(SM.tabAllowed('nope', false), false);
  // «Voce» merged into Journal: the old id is an alias, not a section
  assert.equal(SM.ALIASES.voce, 'journal');
  assert.equal(SM.tabAllowed('voce', false), false);
  // Accessi and Gestisci utenti: aliases of Impostazioni, on their sub-section
  for (const [old, sub] of [['accessi', 'memaccess'], ['gestisci', 'gestisci']]) {
    assert.equal(SM.ALIASES[old], 'sistema');
    assert.equal(SM.SETTINGS_ALIASES[old], sub);
    assert.equal(SM.tabAllowed(old, false), false);
  }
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
  assert.match(dock, /La persona sta guardando la sezione/);
});

test('no element outside a tab button carries data-tab (the click handler uses closest("[data-tab]"))', () => {
  const app = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
  assert.doesNotMatch(app, /documentElement\.dataset\.tab\b/);
  assert.doesNotMatch(readFileSync(new URL('../index.html', import.meta.url), 'utf8'), /<(html|body|main|div|nav)[^>]*\sdata-tab=/);
});

test('user switch: hidden on the chat, in a work space and with one choice', () => {
  assert.equal(SM.userSwitchShown(3, false, 'memorie'), true);
  assert.equal(SM.userSwitchShown(3, false, 'oggi'), true);
  // the chat always speaks as the signed-in person (brain-assist)
  assert.equal(SM.userSwitchShown(3, false, 'chat'), false);
  assert.equal(SM.userSwitchShown(3, false, 'eri'), false);
  assert.equal(SM.userSwitchShown(3, true, 'memorie'), false);
  assert.equal(SM.userSwitchShown(1, false, 'memorie'), false);
  for (const id of SM.OWN_IDENTITY_TABS) assert.ok(SM.tabDef(id), id);
});
