// SPDX-License-Identifier: MPL-2.0
// Projects space in ERI Files (SPEC 1012): the pure model, and the strip, favourites bar and picker on a small fake page.
// Invented data only (Nova, Luna, Acme, example.org).
import './_i18n-stub.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../js/files/links-model.js';
import * as SM from '../js/files/sharing-model.js';
import { installDomStub } from './_instance-dom.mjs';
installDomStub();
const toastEl = { classList: { add() {}, remove() {} }, textContent: '' };
globalThis.document.getElementById = id => (id === 'toast' ? toastEl : null);
test.after(() => clearTimeout(toastEl._t));

const SPACES = [
  { name: 'nova', kind: 'personal', manage: true, role: 'owner', root: 'r1' },
  { name: 'projects-nova', kind: 'projects', manage: true, role: 'owner', root: 'r2' },
  { name: 'luna-share', kind: 'personal', manage: false, role: 'write', root: 'r3' },
  { name: 'acme-only', kind: 'projects', role: 'folder', root: null, shared_roots: ['u9'], manage: false },
];

test('routes go through the authenticated prefix and encode their parts', () => {
  assert.equal(L.linksUrl('projects-nova', 'u 1'), '/files-api/v1/files/projects-nova/items/u%201/links');
  assert.equal(L.linkUrl('projects-nova', 'u1', 7), '/files-api/v1/files/projects-nova/items/u1/links/7');
  assert.equal(L.FAVOURITES_URL, '/files-api/v1/files/favourites');
  assert.equal(L.favouriteUrl(3), '/files-api/v1/files/favourites/3');
});

test('Projects spaces come first in the chooser; links are offered only in them, below the root', () => {
  assert.deepEqual(L.orderSpaces(SPACES).map(s => s.name), ['projects-nova', 'acme-only', 'nova', 'luna-share']);
  assert.equal(L.showsLinks(SPACES[1], 'u1'), true);
  assert.equal(L.showsLinks(SPACES[1], ''), false, 'not at the space root');
  assert.equal(L.showsLinks(SPACES[0], 'u1'), false, 'not in an ordinary space');
});

test('the picker offers other spaces only: never a Projects space, never a folder-only grant', () => {
  assert.deepEqual(L.linkableSpaces(SPACES).map(s => s.name), ['nova', 'luna-share']);
  assert.equal(L.needsConfirm(SPACES[2]), true, 'shared with me: confirm first');
  assert.equal(L.needsConfirm(SPACES[0]), false);
});

test('readLinks: ok links keep their target, unavailable ones never carry one', () => {
  const r = L.readLinks({ writable: true, links: [
    { id: 1, label: 'Taxes', state: 'ok', target: { space: 'nova', id: 'u2', name: 'Taxes 2026', parent_name: 'Papers' }, created_by: 'nova' },
    { id: 2, label: 'Old', state: 'unavailable', target: { space: 'nova', id: 'leak', name: 'secret' } },
    { label: 'no id' }, null,
  ] });
  assert.equal(r.writable, true);
  assert.equal(r.links.length, 2);
  assert.deepEqual(r.links[0].target, { space: 'nova', id: 'u2', name: 'Taxes 2026', parent: 'Papers' });
  assert.equal(L.placeOf(r.links[0].target), 'Papers / Taxes 2026');
  assert.equal(r.links[1].state, 'unavailable');
  assert.equal(r.links[1].target, null, 'an unavailable link never shows what it pointed at');
  assert.deepEqual(L.readLinks(null), { writable: false, links: [] });
});

test('favourites: parsed defensively, found by folder, body has only what the server takes', () => {
  const favs = L.readFavourites({ favourites: [
    { id: 4, label: 'Acme', state: 'ok', target: { space: 'nova', id: 'u5', name: 'Acme' } },
    { id: 5, label: 'Gone', state: 'unavailable', target: null },
  ] });
  assert.equal(favs.length, 2);
  assert.equal(L.favouriteFor(favs, 'nova', 'u5').id, 4);
  assert.equal(L.favouriteFor(favs, 'nova', 'u6'), null);
  assert.deepEqual(L.favouriteBody('nova', 'u5', ''), { space: 'nova', id: 'u5' });
  assert.deepEqual(L.readFavourites(undefined), []);
});

test('addBody: label cleaned, allow_shared only after a confirmation', () => {
  const tg = { space: 'luna-share', id: 'u7' };
  assert.deepEqual(L.addBody(tg, '', false), { target_space: 'luna-share', target: 'u7' });
  assert.deepEqual(L.addBody(tg, '  Plans\u0007 ', true), { target_space: 'luna-share', target: 'u7', label: 'Plans', allow_shared: true });
  assert.equal(L.cleanLabel('x'.repeat(81)), null);
});

test('errors are plain and specific; a shared target is a question, not an error', () => {
  assert.equal(L.errorKey(409, 'would_loop'), 'tab.files.ln_err_loop');
  assert.equal(L.errorKey(409, 'already_inside'), 'tab.files.ln_err_inside');
  assert.equal(L.errorKey(409, 'exists'), 'tab.files.ln_err_exists');
  assert.equal(L.errorKey(409, 'too_many_links'), 'tab.files.ln_err_cap');
  assert.equal(L.errorKey(422, 'not_a_folder'), 'tab.files.ln_err_not_folder');
  assert.equal(L.errorKey(0, ''), 'tab.files.ln_err_network');
  assert.equal(L.errorKey(404, 'not_found'), 'tab.files.ln_err_not_found');
  assert.equal(L.errorKey(500, ''), 'tab.files.ln_err_unknown');
  assert.equal(L.isSharedTarget(403, 'shared_target'), true);
  assert.equal(L.isSharedTarget(403, 'forbidden'), false);
});

test('a project shared as one folder: the space has no root, its shared folders are the way in', () => {
  assert.equal(L.folderOnly(SPACES[3]), true);
  assert.equal(L.folderOnly(SPACES[1]), false);
  const shared = SM.readShared({ with_me: [
    { kind: 'folder', space: 'acme-only', item: 'u9', name: 'Acme launch', role: 'write' },
    { kind: 'file', space: 'acme-only', item: 'f1', name: 'one.txt' },
    { kind: 'folder', space: 'other', item: 'u2', name: 'Else' },
  ] });
  assert.deepEqual(L.sharedFolders(shared, 'acme-only').map(x => x.name), ['Acme launch']);
});

// ---- the strip, the bar and the picker, on a fake page ----------------------------------------------------------------------

function fakeHost() {
  const mk = () => { const h = { innerHTML: '', hidden: false, _l: {}, addEventListener(k, f) { this._l[k] = f; }, querySelector: () => null, focus() {} }; return h; };
  const fav = mk(), strip = mk();
  const host = { querySelector: sel => (sel === '#ef-fav' ? fav : sel === '#ef-links' ? strip : null), appendChild() {} };
  return { host, fav, strip };
}
const clickOn = (area, attr, val) => {
  const btn = { dataset: { [attr]: val }, disabled: false };
  return area._l.click({ target: { closest: s => (s === `button[data-${attr}]` || s === `[data-${attr}]` ? btn : null) } });
};

test('the strip: links above, unavailable greyed with a reason, opening goes to the real folder with a way back', async () => {
  const calls = [];
  globalThis.fetch = async (u, o = {}) => {
    calls.push(`${o.method || 'GET'} ${u}`);
    const json = async () => (u.endsWith('/favourites') ? { favourites: [{ id: 1, label: 'Acme', state: 'ok', target: { space: 'nova', id: 'a1', name: 'Acme' } }] }
      : { writable: true, links: [
        { id: 10, label: 'Taxes', state: 'ok', target: { space: 'nova', id: 't1', name: 'Taxes 2026', parent_name: 'Papers' } },
        { id: 11, label: 'Old scans', state: 'unavailable', target: null }] });
    return { ok: true, status: 200, json };
  };
  const { mountLinks } = await import('../js/files/links.js');
  const { host, fav, strip } = fakeHost();
  const opened = [];
  const ui = mountLinks(host, { space: SPACES[1], spaces: SPACES, cur: () => ({ id: 'p1', name: 'Acme launch' }), open: (...a) => opened.push(a), back: null, onBack() {} });
  await new Promise(r => setTimeout(r, 20));
  assert.ok(calls.includes('GET /files-api/v1/files/projects-nova/items/p1/links'));
  assert.match(strip.innerHTML, /Taxes/);
  assert.match(strip.innerHTML, /Papers \/ Taxes 2026/);
  assert.match(strip.innerHTML, /ef-gone[^>]*>[\s\S]*aria-disabled="true"/, 'unavailable link is greyed and not a button');
  assert.doesNotMatch(strip.innerHTML, /data-go="11"/);
  assert.match(strip.innerHTML, /data-add/, 'a writer can link a folder');
  assert.match(strip.innerHTML, /data-rm="11"/, 'an unavailable link can still be removed');
  assert.match(fav.innerHTML, /Acme/);
  await clickOn(strip, 'go', '10');
  assert.deepEqual(opened[0], ['nova', { id: 't1', name: 'Taxes 2026' }, { id: 'p1', name: 'Acme launch' }], 'opens the real target and says where to come back to');
  await clickOn(fav, 'open', '1');
  assert.deepEqual(opened[1], ['nova', { id: 'a1', name: 'Acme' }, null], 'a favourite is a shortcut with no project to return to');
  await clickOn(strip, 'rm', '10');
  assert.ok(calls.includes('DELETE /files-api/v1/files/projects-nova/items/p1/links/10'));
  ui.destroy();
});

test('a reader sees the links but no way to add or remove; a linked folder shows "Back to project"', async () => {
  globalThis.fetch = async u => ({ ok: true, status: 200, json: async () => (u.endsWith('/favourites') ? { favourites: [] } : { writable: false, links: [{ id: 1, label: 'Plans', state: 'ok', target: { space: 'nova', id: 't', name: 'Plans' } }] }) });
  const { mountLinks } = await import('../js/files/links.js');
  const { host, strip } = fakeHost();
  let back = 0;
  mountLinks(host, { space: SPACES[1], spaces: SPACES, cur: () => ({ id: 'p1', name: 'Acme launch' }), open() {}, back: { name: 'Acme launch' }, onBack() { back++; } });
  await new Promise(r => setTimeout(r, 20));
  assert.doesNotMatch(strip.innerHTML, /data-add|data-rm/);
  assert.match(strip.innerHTML, /data-back/);
  await clickOn(strip, 'back', '1');
  assert.equal(back, 1);
});

test('a favourite whose folder is gone is greyed and can still be removed', async () => {
  globalThis.fetch = async u => ({ ok: true, status: 200, json: async () => (u.endsWith('/favourites') ? { favourites: [{ id: 2, label: 'Lost', state: 'unavailable' }] } : { writable: false, links: [] }) });
  const { mountLinks } = await import('../js/files/links.js');
  const { host, fav } = fakeHost();
  mountLinks(host, { space: SPACES[0], spaces: SPACES, cur: () => ({ id: '', name: 'nova' }), open() {}, back: null, onBack() {} });
  await new Promise(r => setTimeout(r, 20));
  assert.match(fav.innerHTML, /ef-gone/);
  assert.doesNotMatch(fav.innerHTML, /data-open/);
  assert.match(fav.innerHTML, /data-del="2"/);
});

test('the picker: a folder shared with me asks first; loop, duplicate and cap errors are said plainly', async () => {
  const posts = [];
  let answer = { status: 403, error: { code: 'shared_target' } };
  globalThis.fetch = async (u, o = {}) => {
    if (o.method === 'POST') { posts.push(JSON.parse(o.body)); const ok = answer.status < 300; return { ok, status: answer.status, json: async () => (ok ? { id: 1 } : { error: answer.error }) }; }
    if (u.includes('/tree?')) return { ok: true, status: 200, json: async () => ({ items: [{ id: 'f1', name: 'Plans', is_dir: true }, { id: 'x', name: 'a.txt', is_dir: false }], next: null }) };
    return { ok: true, status: 200, json: async () => (u.endsWith('/favourites') ? { favourites: [] } : { writable: true, links: [] }) };
  };
  const dlgs = [];
  globalThis.document.createElement = () => { const d = { innerHTML: '', _l: {}, isConnected: true, className: '', setAttribute() {}, addEventListener(k, f) { this._l[k] = f; }, remove() { this.isConnected = false; }, querySelector: () => ({ focus() {}, value: '' }) }; dlgs.push(d); return d; };
  const { mountLinks } = await import('../js/files/links.js');
  const { host, strip } = fakeHost();
  host.appendChild = () => {};
  mountLinks(host, { space: SPACES[1], spaces: SPACES, cur: () => ({ id: 'p1', name: 'Acme launch' }), open() {}, back: null, onBack() {} });
  await new Promise(r => setTimeout(r, 20));
  await clickOn(strip, 'add', '1');
  const dlg = dlgs[0];
  const press = (attr, val) => dlg._l.click({ target: { closest: s => (s === `button[data-${attr}]` || s === `[data-${attr}]` ? { dataset: { [attr]: val } } : null) } });
  assert.doesNotMatch(dlg.innerHTML, /projects-nova|acme-only/, 'no Projects space to link from');
  press('sp', '1');                          // luna-share, shared with me
  await new Promise(r => setTimeout(r, 20));
  assert.match(dlg.innerHTML, /Plans/);
  assert.doesNotMatch(dlg.innerHTML, /a\.txt/, 'only folders are listed');
  press('it', '0'); await new Promise(r => setTimeout(r, 20));
  press('here', '1');                        // shared space: the page asks BEFORE sending
  assert.equal(posts.length, 0);
  assert.match(dlg.innerHTML, /data-yes/);
  press('no', '1');
  assert.match(dlg.innerHTML, /data-here/, 'saying no goes back to the picker');
  press('here', '1');
  answer = { status: 409, error: { code: 'would_loop' } };
  press('yes', '1'); await new Promise(r => setTimeout(r, 20));
  assert.deepEqual(posts[0], { target_space: 'luna-share', target: 'f1', allow_shared: true });
  assert.ok(dlg.isConnected, 'an error leaves the picker open so the person can choose another folder');
  answer = { status: 201 };
  press('here', '1'); press('yes', '1'); await new Promise(r => setTimeout(r, 20));
  assert.equal(dlg.isConnected, false, 'success closes it');
});

test('every label the Projects code uses exists in English and Italian', async () => {
  const { readFile } = await import('node:fs/promises');
  const src = (await Promise.all(['links.js', 'links-model.js', 'page.js'].map(f => readFile(new URL(`../js/files/${f}`, import.meta.url), 'utf8')))).join('\n');
  const keys = [...new Set([...src.matchAll(/tab\.files\.((?:ln|fav|projects)_[a-z_]+)/g)].map(m => m[1]))];
  assert.ok(keys.length > 30);
  for (const lang of ['en', 'it']) {
    const f = JSON.parse(await readFile(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')).tab.files;
    for (const k of keys) assert.equal(typeof f[k], 'string', `${lang}: ${k}`);
  }
});
