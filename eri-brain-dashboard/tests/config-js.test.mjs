// SPDX-License-Identifier: MPL-2.0
// /config.js used to be built by envsubst inside an nginx `return 200 '...'`: a quote, backslash or newline in
// MAP_TILE_ATTRIBUTION broke nginx at start or injected script. It is now written by gen-config.sh with every
// byte percent-encoded. These tests run the real script (busybox/dash `sh`) with hostile values and evaluate the
// result as a browser would.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, mkdtempSync, readFileSync as rf } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import vm from 'node:vm';

const script = new URL('../gen-config.sh', import.meta.url).pathname;
const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');

function render(env) {
  const out = join(mkdtempSync(join(tmpdir(), 'cfg-')), 'config.js');
  const printed = execFileSync('sh', ['-c', `SB_CONFIG_FILE="${out}"; . "${script}"; printf '%s' "$MAP_TILE_ORIGIN"`], {
    env: { PATH: process.env.PATH, ...env }, encoding: 'utf8' });
  const js = rf(out, 'utf8');
  const window = {};
  vm.runInNewContext(js, { window, decodeURIComponent });
  return { js, cfg: JSON.parse(JSON.stringify(window.SB_CONFIG)), origin: printed };
}

const HOSTILE = [
  'plain value',
  '© <a href="https://osm.example/copyright">OSM</a> contributors',
  "it's \"quoted\" and back\\slash",
  'line1\nline2\r\nline3\ttab',
  '</script><script>alert(1)</script>',
  '";alert(1);//',
  "';}window.pwned=1;{'",
  '${MAP_TILE_URL} $host `id` $(id)',
  'unicode \u2028 \u2029 é 日本 😀',
  '%41%zz%',
  '',
];

test('every hostile value round-trips exactly and nothing executes', () => {
  for (const v of HOSTILE) {
    const { js, cfg } = render({ MAP_TILE_URL: v, MAP_TILE_ATTRIBUTION: v, ASSIST_REASONING_MODEL: v, VOICE_CHAT_VOICE: v, VOICE_CHAT_MODEL: v });
    assert.deepEqual(cfg, { mapTileUrl: v, mapTileAttribution: v, assistReasoningModel: v, voiceChatVoice: v, voiceChatModel: v, matrixHomeserver: '', messagesUrl: '' }, JSON.stringify(v));
    assert.match(js, /^[\x20-\x7e]+\n$/, 'output is plain printable ASCII on one line');
    assert.ok(!/["'\\<>;]/.test(js.replace(/\(function\(\)\{function d\(s\)\{try\{return decodeURIComponent\(s\)\}catch\(e\)\{return ""\}\}window\.SB_CONFIG=\{|\};\}\)\(\);\n$/g, '').replace(/[a-zA-Z]+:d\("[%0-9a-f]*"\),?/g, '')), 'no value byte can reach the JS');
  }
});

test('unset variables give empty strings', () => {
  const { cfg } = render({});
  assert.deepEqual(cfg, { mapTileUrl: '', mapTileAttribution: '', assistReasoningModel: '', voiceChatVoice: '', voiceChatModel: '', matrixHomeserver: '', messagesUrl: '' });
});

test('MAP_TILE_ORIGIN keeps only source-expression characters (it lands in the CSP header)', () => {
  assert.equal(render({ MAP_TILE_ORIGIN: 'https://tile.example.org https://*.tiles.example.org:8443' }).origin,
    'https://tile.example.org https://*.tiles.example.org:8443');
  const hostile = render({ MAP_TILE_ORIGIN: "https://a.example; script-src *; img-src 'unsafe-inline'\n\"" }).origin;
  assert.equal(hostile, 'https://a.example');
  assert.equal(render({ MAP_TILE_ORIGIN: 'javascript:alert(1) https://ok.example *' }).origin, 'https://ok.example');
  assert.equal(render({ MAP_TILE_ORIGIN: '' }).origin, '');
});

test('nginx.conf no longer interpolates env text into config.js', () => {
  const m = conf.match(/location = \/config\.js \{([\s\S]*?)\n    \}/);
  assert.ok(m);
  assert.ok(!/\$\{/.test(m[1]) && !/return 200/.test(m[1]), m[1]);
  assert.match(m[1], /try_files \/config\.js =404/);
  for (const v of ['MAP_TILE_URL', 'MAP_TILE_ATTRIBUTION', 'ASSIST_REASONING_MODEL', 'VOICE_CHAT_VOICE', 'VOICE_CHAT_MODEL'])
    assert.ok(!conf.includes('${' + v + '}'), v);
});

test('MATRIX_HOMESERVER_ORIGIN: one plain origin reaches config.js and the CSP; anything else is dropped', () => {
  const run = env => { const out = join(mkdtempSync(join(tmpdir(), 'cfg-')), 'config.js');
    const printed = execFileSync('sh', ['-c', `SB_CONFIG_FILE="${out}"; . "${script}"; printf '%s' "$MATRIX_HOMESERVER_ORIGIN"`], { env: { PATH: process.env.PATH, ...env }, encoding: 'utf8' });
    const window = {}; vm.runInNewContext(rf(out, 'utf8'), { window, decodeURIComponent }); return { printed, cfg: window.SB_CONFIG.matrixHomeserver }; };
  assert.deepEqual(run({ MATRIX_HOMESERVER_ORIGIN: 'https://matrix.example.test' }), { printed: 'https://matrix.example.test', cfg: 'https://matrix.example.test' });
  assert.deepEqual(run({ MATRIX_HOMESERVER_ORIGIN: 'https://a.example.test https://b.example.test' }).printed, 'https://a.example.test', 'only the first origin');
  for (const bad of ['', 'https://*.example.test', 'https://matrix.example.test/path/x', "https://a.example.test; script-src *", 'javascript:alert(1)', 'matrix.example.test']) {
    const r = run({ MATRIX_HOMESERVER_ORIGIN: bad });
    assert.ok(!/[;*\s]/.test(r.printed.replace(/^https?:\/\/[A-Za-z0-9.:_-]+$/, '')), JSON.stringify(bad) + ' -> ' + r.printed);
    assert.equal(r.printed, r.cfg);
  }
  assert.equal(run({ MATRIX_HOMESERVER_ORIGIN: 'https://*.example.test' }).printed, '');
  assert.equal(run({}).printed, '');
});

test('the page CSP allows the homeserver in connect-src only; start.sh substitutes the variable', () => {
  const csp = conf.split('\n').filter(l => /add_header Content-Security-Policy "default-src 'self'/.test(l));
  assert.equal(csp.length, 1);
  assert.match(csp[0], /connect-src 'self' \$\{MATRIX_HOMESERVER_ORIGIN\};/);
  assert.equal((csp[0].match(/MATRIX_HOMESERVER_ORIGIN/g) || []).length, 1, 'not in img-src, media-src or script-src');
  assert.match(readFileSync(new URL('../start.sh', import.meta.url), 'utf8'), /\$\{MATRIX_HOMESERVER_ORIGIN\}/);
});

test('OFFICE_EDITOR_ORIGIN: one plain origin reaches the CSP form-action only; anything else is dropped', () => {
  const run = env => { const out = join(mkdtempSync(join(tmpdir(), 'cfg-')), 'config.js');
    return execFileSync('sh', ['-c', `SB_CONFIG_FILE="${out}"; . "${script}"; printf '%s' "$OFFICE_EDITOR_ORIGIN"`], { env: { PATH: process.env.PATH, ...env }, encoding: 'utf8' }); };
  assert.equal(run({ OFFICE_EDITOR_ORIGIN: 'https://office.example.test' }), 'https://office.example.test');
  assert.equal(run({ OFFICE_EDITOR_ORIGIN: 'https://a.example.test https://b.example.test' }), 'https://a.example.test', 'only the first origin');
  for (const bad of ['', 'https://*.example.test', 'https://office.example.test/path', 'https://a.example.test; script-src *', 'javascript:alert(1)', 'office.example.test']) {
    assert.equal(run({ OFFICE_EDITOR_ORIGIN: bad }).replace(/^https?:\/\/[A-Za-z0-9.:_-]+$/, ''), '', JSON.stringify(bad));
  }
  const csp = conf.split('\n').filter(l => /add_header Content-Security-Policy "default-src 'self'/.test(l));
  assert.equal(csp.length, 1);
  assert.match(csp[0], /form-action https:\/\/github\.com \$\{OFFICE_EDITOR_ORIGIN\};/);
  assert.equal((csp[0].match(/OFFICE_EDITOR_ORIGIN/g) || []).length, 1, 'form-action only');
  assert.match(readFileSync(new URL('../start.sh', import.meta.url), 'utf8'), /\$\{OFFICE_EDITOR_ORIGIN\}/);
});
