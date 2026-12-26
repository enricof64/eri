// SPDX-License-Identifier: MPL-2.0
// ERI Chat: errors say what failed, the likely cause and one action; the code travels along.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describeChatError, chatErrorLine, errorKind, errorCode, isPrivateHost } from '../js/chat/errors-model.js';

const locales = Object.fromEntries(['it', 'en'].map(l => [l, JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url)))]));
const get = (l, key) => key.split('.').reduce((o, k) => o?.[k], locales[l]);
const tr = l => (key, vars = {}) => {
  const s = get(l, key);
  assert.equal(typeof s, 'string', `${l}: missing ${key}`);
  return s.replace(/\{(\w+)\}/g, (_, k) => { if (k === 'assistantName' && !(k in vars)) return 'ERI'; assert.ok(k in vars, `${l}: ${key} needs {${k}}`); return vars[k]; });
};
const info = (e, o = {}, l = 'it') => describeChatError(e, { t: tr(l), ...o });

test('kinds: by code, then prefix, then status', () => {
  const cases = [
    [{ code: 'models.budget_exceeded', status: 402 }, 'budget'], [{ status: 402 }, 'budget'],
    [{ status: 401 }, 'auth'], [{ code: 'auth.invalid', status: 401 }, 'auth'], [{ code: 'auth.group_denied', status: 403 }, 'forbidden'],
    [{ status: 403 }, 'forbidden'], [{ status: 404 }, 'not_found'], [{ status: 409 }, 'conflict'], [{ status: 413 }, 'too_large'],
    [{ code: 'file.too_large', status: 413 }, 'too_large'], [{ code: 'file.whatever' }, 'file_rejected'],
    [{ status: 429 }, 'rate'], [{ code: 'llm.busy', status: 503 }, 'busy'], [{ code: 'llm.timeout', status: 504 }, 'timeout'],
    [{ status: 502, code: 'unavailable' }, 'server_down'], [{ status: 503 }, 'server_down'], [{ code: 'llm.unreachable', status: 502 }, 'unavailable'], [{ status: 500 }, 'server'], [{ code: 'internal' }, 'server'],
    [{ status: 0, code: 'network' }, 'network'], [{ code: 'ws.closed' }, 'network'], [new TypeError('Failed to fetch'), 'network'],
    [{ code: 'server.restarting' }, 'restarting'], [{ code: 'zzz.new', status: 418 }, 'unknown'],
  ];
  for (const [e, kind] of cases) assert.equal(errorKind(e), kind, JSON.stringify(e));
});

test('every kind has a sentence in it and en, and they are not the old generic one', () => {
  for (const l of ['it', 'en']) {
    for (const [k, v] of Object.entries(get(l, 'tab.chat.err.c'))) {
      assert.ok(v.length > 20, `${l} ${k}`);
      assert.ok(!/qualcosa è andato storto|something went wrong/i.test(v), `${l} ${k} is generic`);
    }
    for (const w of ['send', 'regen', 'load', 'upload', 'login', 'save']) assert.ok(get(l, `tab.chat.err.what.${w}`));
  }
  assert.deepEqual(Object.keys(get('it', 'tab.chat.err.c')).sort(), Object.keys(get('en', 'tab.chat.err.c')).sort());
});

test('a message names the action, the cause and what to do, plus the code', () => {
  const i = info({ code: 'models.budget_exceeded', status: 402 }, { what: 'send' });
  assert.match(i.text, /^Invio del messaggio: .*budget mensile.*altro modello/);
  assert.equal(i.code, 'models.budget_exceeded');
  assert.equal(i.retry, false);
  assert.match(chatErrorLine(i, tr('it')), /\(codice: models\.budget_exceeded\)$/);
  const en = info({ code: 'file.too_large', status: 413 }, {}, 'en');
  assert.match(en.text, /^Uploading the attachment: the file is too large.*smaller/);   // attachment codes imply the upload
  assert.equal(en.code, 'file.too_large');
});

test('401 offers signing in again, not a retry; transient kinds offer a retry', () => {
  const a = info({ status: 401 }, { what: 'send' });
  assert.deepEqual([a.relogin, a.retry, a.code], [true, false, 'HTTP 401']);
  assert.match(a.text, /Accedi di nuovo/);
  for (const e of [{ status: 503 }, { code: 'llm.busy' }, { code: 'llm.timeout' }, { code: 'ws.closed' }, { status: 500 }]) assert.equal(info(e).retry, true, JSON.stringify(e));
});

test('the VPN hint only appears for a host that lives on a LAN or VPN', () => {
  const net = { status: 0, code: 'network' };
  assert.match(info(net, { host: '100.64.0.5' }).text, /VPN/);
  assert.match(info(net, { host: 'eri.tail1234.ts.net' }).text, /VPN/);
  assert.match(info(net, { host: '192.168.0.20' }).text, /VPN/);
  for (const host of ['chat.example.org', '', '8.8.8.8', '172.32.0.1']) {
    const t = info(net, { host }).text;
    assert.doesNotMatch(t, /Tailscale|LAN|VPN/, host);
    assert.match(t, /connessione a internet/);
  }
  assert.ok(isPrivateHost('172.16.0.1') && isPrivateHost('100.64.0.1') && !isPrivateHost('100.128.0.1'));
});

test('codes: the API code, else HTTP status; an unknown code keeps the server note, short and one line', () => {
  assert.equal(errorCode({ status: 500 }), 'HTTP 500');
  assert.equal(errorCode({}), '');
  const u = info({ code: 'zzz.new', status: 418, message: 'teapot\nshort and stout' });
  assert.match(u.text, /errore imprevisto \(teapot short and stout\)/i);
  assert.doesNotMatch(info({ status: 418, message: 'HTTP 418' }).text, /HTTP/);
  assert.ok(info({ code: 'x.y', message: 'a'.repeat(500) }).text.length < 300);
});

test('existing sentences for spaces and projects are kept', () => {
  assert.match(info({ code: 'space.not_found' }).text, new RegExp(get('it', 'tab.chat.space.err.gone').slice(0, 15)));
  assert.match(info({ code: 'history.forbidden', status: 403 }).text, new RegExp(get('it', 'tab.chat.space.err.manage').slice(0, 15)));
});

test('nothing secret or technical leaks: no token, no stack', () => {
  const t = info({ code: 'internal', status: 500, message: 'KeyError' }, { what: 'send' }).text;
  assert.doesNotMatch(t, /KeyError|Traceback|Bearer|sbmcp/);
});
