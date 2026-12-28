// SPDX-License-Identifier: MPL-2.0
// ERI Messages (messages.html): routes, config, shortcuts, and the pieces that make a page of its own work (image, nginx, manifest).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import vm from 'node:vm';
import { parseRoute, routeHash, messagesUrlFromConfig, messagesAppHref, dashboardOriginFor, stepIndex, shortcutFor, SHORTCUTS } from '../js/messages-app/model.js';

const read = p => readFileSync(new URL('../' + p, import.meta.url), 'utf8');

test('routes: room and call carry one percent-encoded id; everything else is the list', () => {
  const id = '!abc:example.test';
  assert.deepEqual(parseRoute(routeHash({ name: 'room', id })), { name: 'room', id });
  assert.deepEqual(parseRoute('#/call/' + encodeURIComponent(id)), { name: 'call', id });
  assert.equal(routeHash({ name: 'room', id }), '#/room/!abc%3Aexample.test');
  for (const bad of ['', '#', '#/', '#/room', '#/room/', '#/room/a/b', '#/room/%E0%A4%A', '#/other/x', '#/room/' + 'x'.repeat(301), '#/call/%20'])
    assert.deepEqual(parseRoute(bad), { name: 'list' }, bad);
  assert.equal(routeHash({ name: 'list' }), '#/');
  assert.equal(routeHash({ name: 'room' }), '#/');
});

test('messagesUrl: one http(s) origin only; credentials, paths, other schemes and junk are dropped', () => {
  assert.equal(messagesUrlFromConfig({ messagesUrl: 'https://messages.example.test' }), 'https://messages.example.test');
  assert.equal(messagesUrlFromConfig({ messagesUrl: 'https://messages.example.test/' }), 'https://messages.example.test');
  assert.equal(messagesUrlFromConfig({ messagesUrl: 'http://192.0.2.10:8769' }), 'http://192.0.2.10:8769');
  for (const bad of ['', 'messages.example.test', 'javascript:alert(1)', 'https://u:p@messages.example.test', 'https://messages.example.test/x', 'https://messages.example.test/?a=1', 'https://messages.example.test/#x', null, 5])
    assert.equal(messagesUrlFromConfig({ messagesUrl: bad }), '', String(bad));
  assert.equal(messagesUrlFromConfig(undefined), '');
  assert.equal(messagesAppHref({ messagesUrl: 'https://messages.example.test' }), 'https://messages.example.test/messages.html');
  assert.equal(messagesAppHref({ messagesUrl: 'https://messages.example.test' }, '!r:example.test'), 'https://messages.example.test/messages.html#/room/!r%3Aexample.test');
  assert.equal(messagesAppHref({}), '');
  assert.match(read('js/tabs/messaggi.js'), /messagesAppHref\(globalThis\.SB_CONFIG\) \|\| 'messages\.html'/, 'the tab links to the same-origin page when no address is set');
});

test('the dashboard is brain.<domain> from messages.<domain>, and the page itself elsewhere', () => {
  assert.equal(dashboardOriginFor('https://messages.example.test'), 'https://brain.example.test');
  assert.equal(dashboardOriginFor('http://192.0.2.10:8769'), 'http://192.0.2.10:8769');
  assert.equal(dashboardOriginFor('not a url'), 'not a url');
});

test('j / k clamp and never wrap; keys never fire while typing or with a modifier', () => {
  assert.equal(stepIndex(-1, 3, 1), 0); assert.equal(stepIndex(-1, 3, -1), 2);
  assert.equal(stepIndex(2, 3, 1), 2); assert.equal(stepIndex(0, 3, -1), 0); assert.equal(stepIndex(1, 3, 1), 2);
  assert.equal(stepIndex(0, 0, 1), -1);
  assert.equal(shortcutFor({ key: 'j' }, false), 'next'); assert.equal(shortcutFor({ key: 'k' }, false), 'prev'); assert.equal(shortcutFor({ key: '?' }, false), 'help');
  assert.equal(shortcutFor({ key: 'j' }, true), ''); assert.equal(shortcutFor({ key: 'j', ctrlKey: true }, false), ''); assert.equal(shortcutFor({ key: 'x' }, false), '');
  assert.equal(shortcutFor({ key: 'j' }, false, false), '', 'off switch'); assert.equal(shortcutFor({ key: '?' }, false, false), 'help');
});

test('every shortcut and page string exists in both catalogs', () => {
  for (const l of ['en', 'it']) {
    const cat = JSON.parse(read(`locales/${l}.json`)).messagesapp;
    assert.ok(cat, l);
    for (const [, key] of SHORTCUTS) assert.ok(cat[key.split('.')[1]], `${l} ${key}`);
    const src = read('js/messages-app/boot.js') + read('js/tabs/messaggi.js');
    for (const m of src.matchAll(/t\('messagesapp\.([a-z_]+)'\)/g)) assert.ok(cat[m[1]], `${l} messagesapp.${m[1]}`);
    for (const k of ['title', 'nav', 'dashboard', 'shortcuts', 'close', 'open_own', 'call_title', 'call_soon', 'back_to_room', 'back_to_list', 'keys_on']) assert.ok(cat[k], `${l} ${k}`);
  }
});

test('the page is a page of its own: manifest, icons, no inline script, no dashboard boot, both images copy it', () => {
  const html = read('messages.html');
  assert.match(html, /<title>ERI Messages<\/title>/);
  assert.match(html, /<link rel="manifest" href="messages-manifest\.json" crossorigin="use-credentials">/);
  assert.doesNotMatch(html, /<script(?![^>]*\bsrc=)/, 'no inline script (CSP script-src self)');
  assert.match(html, /js\/theme-boot\.js[\s\S]*css\/tokens\.css/, 'the theme runs before the styles');
  const man = JSON.parse(read('messages-manifest.json'));
  assert.equal(man.start_url, '/messages.html');
  assert.equal(man.id, '/messages.html');
  for (const i of man.icons) assert.ok(existsSync(new URL('../' + i.src, import.meta.url)), i.src);
  assert.ok(man.icons.some(i => i.purpose === 'maskable'));
  const boot = read('js/messages-app/boot.js');
  assert.doesNotMatch(boot, /from\s*['"]\.\.\/app\.js['"]|import\(\s*['"]\.\.\/app\.js['"]/, 'js/app.js would boot the whole dashboard');
  for (const f of ['Dockerfile', '../eri-core/Dockerfile']) {
    const d = read(f);
    assert.match(d, /COPY eri-brain-dashboard\/messages\.html \/usr\/share\/nginx\/html\/messages\.html/, f);
    assert.match(d, /COPY eri-brain-dashboard\/messages-manifest\.json \/usr\/share\/nginx\/html\/messages-manifest\.json/, f);
  }
});

test('nginx: short addresses and deep links redirect to the hash route with a restricted id', () => {
  const conf = read('nginx.conf');
  assert.match(conf, /location = \/messages\s+\{ absolute_redirect off; return 302 \/messages\.html; \}/);
  assert.match(conf, /location = \/messages\/ \{ absolute_redirect off; return 302 \/messages\.html; \}/);
  const m = conf.match(/location ~ "\^\/\(room\|call\)\/\(\?<mg_id>(\[[^\]]+\]\{1,300\})\)\$" \{ absolute_redirect off; return 302 \/messages\.html#\/\$1\/\$mg_id; \}/);
  assert.ok(m, 'the deep-link location');
  const ok = new RegExp('^' + m[1] + '$');
  for (const good of ['%21abc%3Aexample.org', '!abc:example.org', 'a_b-c.d']) assert.ok(ok.test(good), good);
  for (const bad of ['a/b', 'a b', 'a?b=1', 'a#b', 'a"b', "a'b", 'a<b', 'x'.repeat(301), '']) assert.ok(!ok.test(bad), bad);
});

test('config.js: MESSAGES_WEB_URL becomes messagesUrl, one plain origin; anything else is dropped; never a CSP source', () => {
  const script = new URL('../gen-config.sh', import.meta.url).pathname;
  const run = v => {
    const out = join(mkdtempSync(join(tmpdir(), 'cfg-')), 'config.js');
    execFileSync('sh', ['-c', `SB_CONFIG_FILE="${out}"; . "${script}"`], { env: { PATH: process.env.PATH, MESSAGES_WEB_URL: v }, encoding: 'utf8' });
    const window = {}; vm.runInNewContext(readFileSync(out, 'utf8'), { window, decodeURIComponent });
    return window.SB_CONFIG.messagesUrl;
  };
  assert.equal(run('https://messages.example.test'), 'https://messages.example.test');
  assert.equal(run('https://a.example.test https://b.example.test'), 'https://a.example.test');
  for (const bad of ['', 'https://*.example.test', 'https://messages.example.test/path', 'javascript:alert(1)', 'messages.example.test', 'https://a.example.test; script-src *']) assert.equal(run(bad), bad.startsWith('https://a.example.test;') ? 'https://a.example.test' : '', bad);
  assert.doesNotMatch(read('nginx.conf'), /\$\{MESSAGES_WEB_URL\}/);
  assert.doesNotMatch(read('start.sh'), /MESSAGES_WEB_URL/, 'not in the envsubst whitelist: gen-config.sh reads it');
});
