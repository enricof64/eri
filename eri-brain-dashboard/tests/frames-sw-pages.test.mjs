// SPDX-License-Identifier: MPL-2.0
// Audit "Vertical 7" (dashboard, rest): frames and blob:, service workers, entry pages. Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { looksLikePdf } from '../js/chat/attachment-model.js';

const root = new URL('..', import.meta.url).pathname;
const read = p => readFileSync(join(root, p), 'utf8');
const walk = d => readdirSync(join(root, d)).flatMap(n => {
  const p = `${d}/${n}`;
  return statSync(join(root, p)).isDirectory() ? walk(p) : [p];
});
const js = walk('js').filter(p => p.endsWith('.js'));
const code = f => read(f).split('\n').filter(l => !/^\s*(\/\/|\*|\/\*)/.test(l)).join('\n');   // comment-only lines out

test('no js creates an iframe from srcdoc, document.write or a data:/blob: HTML document', () => {
  for (const f of js) {
    const src = read(f);
    assert.ok(!/\bsrcdoc\b/.test(src.replace(/\/\/.*|\/\*[\s\S]*?\*\//g, '')), f + ' srcdoc');
    assert.ok(!/document\.write(ln)?\(/.test(src), f + ' document.write');
    assert.ok(!/\.(innerHTML|outerHTML)\s*=[^;]*srcdoc/.test(src), f);
  }
});

test('every iframe is either a sandboxed artifact/diagram frame (no allow-same-origin) or the PDF viewer', () => {
  const found = [];
  for (const f of js) {
    const src = code(f);
    for (const m of src.matchAll(/<iframe\b[^>]*>/g)) found.push([f, m[0]]);
    if (/createElement\(\s*['"]iframe['"]\s*\)/.test(src)) found.push([f, 'createElement']);
  }
  assert.ok(found.length >= 5, 'expected the artifact, diagram and PDF frames, got ' + found.length);
  for (const [f, tag] of found) {
    if (f === 'js/chat/attachment-viewer.js') continue;       // PDF: see the two tests below
    if (f === 'js/mail/page.js') {                            // SPEC §941: the formatted view of a mail: sanitised by brain-assist, served with its own CSP, loaded by `src` (never srcdoc), fully sandboxed
      assert.match(read(f), /sandbox: ''/); assert.ok(!/allow-/.test(read(f).replace(/\/\/.*|\/\*[\s\S]*?\*\//g, '')), f);
      continue;
    }
    if (f === 'js/mail-app/reading.js') {                     // SPEC §941, new web client: the same formatted view of a mail, same rules (`src` of the server's sanitised document, sandbox="", no allow-*, never srcdoc)
      assert.match(tag, /sandbox=""/); assert.ok(!/allow-|srcdoc/.test(tag), f);
      continue;
    }
    if (f === 'js/chat/share-card-ui.js') continue;           // SPEC §863: a staged PDF, served by brain-assist with its own CSP (no sandbox: the PDF viewer needs none)
    if (tag === 'createElement') {
      assert.ok(f.endsWith('artifacts-panel.js'), f);
      assert.match(read(f), /setAttribute\('sandbox', IFRAME_SANDBOX\)/);
    } else assert.match(tag, /sandbox="allow-scripts"/, f);
    assert.ok(!/allow-same-origin/.test(tag), f);
  }
  assert.ok(!/allow-same-origin/.test(read('js/chat/artifacts.js').split('IFRAME_SANDBOX')[1].split('\n')[0]));
  assert.equal(/export const IFRAME_SANDBOX = '([^']*)'/.exec(read('js/chat/artifacts.js'))[1], 'allow-scripts');
});

test('a blob: URL is only ever a download link, an <img>/<audio>/<video>, or the validated local PDF frame', () => {
  const allowed = new Set(['js/chat/attachment-viewer.js', 'js/chat/page/actions.js', 'js/chat/skills-ui.js', 'js/work/api.js',
    'js/tabs/progetti.js', 'js/chat/studio-ui.js', 'js/tabs/messaggi-matrix.js',
    'js/chat/setup-chat.js',
    'js/files/browse.js', 'js/files/pdf.js',   // ERI Files thumbnails/previews: only ever an <img> of a JPEG the server re-encoded (never the user's bytes); pdf.js: an <img> of a JPEG this page drew from page 1 of a PDF on a canvas
    'js/tabs/note-extras.js',   // «Export»: a download link of the person's own notes .zip, built from the answer (never shown)
    'js/people/tools.js',   // «Export all contacts»: a download link of the person's own vCard/CSV text, built from the answer (never shown)
    'js/settings/export-data.js',   // «Export my data»: a download link of the person's own ZIP, never rendered
    'js/settings/history-settings.js',   // «Download all chats»: a download link of the person's own history export, never rendered
    'js/files/server.js']);   // the Server tab: an <img> of a PNG/JPEG/GIF/WebP the read-only helper sniffed itself (never SVG)
  for (const f of js) if (/createObjectURL/.test(read(f))) assert.ok(allowed.has(f), 'new blob: URL in ' + f);
  const v = read('js/chat/attachment-viewer.js');
  const pdf = v.slice(v.indexOf('async function pdfStage'), v.indexOf('async function textStage'));
  assert.match(pdf, /looksLikePdf/, 'a local file reaches the iframe only after its bytes are checked');
  assert.match(pdf, /type: 'application\/pdf'/, 'and is re-typed');
  // the only other place that may point an iframe at a blob is none: srcOf() on the frame is the server URL
  assert.match(pdf, /else f\.src = srcOf\(st, a, \{\}\)/);
});

test('looksLikePdf: real header yes, HTML/script labelled as PDF no', () => {
  const enc = s => new TextEncoder().encode(s);
  assert.equal(looksLikePdf(enc('%PDF-1.7\n%âãÏÓ')), true);
  assert.equal(looksLikePdf(enc('\n\n  junk before %PDF-1.4')), true);        // allowed within the first 1024 bytes
  assert.equal(looksLikePdf(enc('<html><script>alert(1)</script>')), false);
  assert.equal(looksLikePdf(enc('x'.repeat(1100) + '%PDF-1.4')), false);
  assert.equal(looksLikePdf(enc('%PDF')), false);
  assert.equal(looksLikePdf(null), false);
});

test('the server serves attachments so that the frame is safe: sniffed type, nosniff, own CSP (brain-assist side, read-only check)', () => {
  let r;
  try { r = readFileSync(new URL('../../brain-assist/assist/history/attachment_routes.py', import.meta.url), 'utf8'); } catch { return; }
  assert.match(r, /X-Content-Type-Options": "nosniff"/);
  assert.match(r, /default-src 'none'; object-src 'self'; frame-ancestors 'self'/);
  assert.match(r, /Content-Disposition/);
});

test('sw.js is a kill switch: no fetch handler, no cache writes, deletes every cache', () => {
  const sw = read('sw.js');
  assert.ok(!/addEventListener\(\s*['"]fetch['"]/.test(sw));
  assert.ok(!/caches\.(open|put|add|addAll)\b/.test(sw));
  assert.match(sw, /caches\.delete/);
  assert.match(sw, /unregister\(\)/);
});

test('push-sw.js: no fetch/caches/importScripts, links normalised to the chat page, payload clipped, tag sanitised', () => {
  const sw = read('push-sw.js');
  assert.ok(!/addEventListener\(\s*['"]fetch['"]/.test(sw) && !/\bcaches\./.test(sw) && !/importScripts/.test(sw));
  assert.ok(!/innerHTML|\.json\(\)\.[a-z]+\s*\(.*eval|\beval\(/.test(sw));
  // load the worker's pure helpers in a fake global and drive them
  const listeners = {};
  const shown = [];
  const self = { location: { origin: 'https://eri.example.test' }, addEventListener: (n, f) => { listeners[n] = f; },
    skipWaiting() {}, clients: { claim() {}, matchAll: async () => [], openWindow: async u => { shown.push(['open', u]); } },
    registration: { showNotification: async (t, o) => { shown.push([t, o]); } } };
  new Function('self', 'URL', sw)(self, URL);
  const push = data => listeners.push({ data: { json: () => data }, waitUntil: p => p });
  const one = async data => { shown.length = 0; await listeners.push({ data: { json: () => data }, waitUntil: p => p }); return shown[0]; };
  return (async () => {
    for (const evil of ['javascript:alert(1)', 'data:text/html,x', '//evil.example/chat.html', 'https://evil.example/chat.html',
      '/\\evil.example', '/chat.html/../../admin', 'http://eri.example.test.evil.example/chat.html', '/api/v1/secret', null, 42, {}]) {
      const [, o] = await one({ u: evil });
      assert.equal(o.data.u, '/chat.html', String(evil));
    }
    assert.equal((await one({ u: '/chat.html?c=abc_1' }))[1].data.u, '/chat.html?c=abc_1');
    const [t, o] = await one({ t: 'x'.repeat(5000), b: 'y'.repeat(5000), n: '<img src=x onerror=alert(1)>'.repeat(20), k: 'k' });
    assert.ok(t.length <= 120 && o.body.length <= 200);
    assert.match(o.tag, /^eri-[A-Za-z0-9_-]{1,40}$/);
    // anything that is not an object still shows the generic notification (Safari revokes silent pushes)
    for (const bad of [null, 'text', 7, [1, 2]]) assert.equal((await one(bad))[0].length > 0, true);
    // a click never opens another origin, whatever the stored data says
    shown.length = 0;
    await listeners.notificationclick({ notification: { close() {}, data: { u: 'https://evil.example/' } }, waitUntil: p => p });
    assert.deepEqual(shown[0], ['open', '/chat.html']);
    void push;
  })();
});

test('service worker scope: only the chat page, and no Service-Worker-Allowed widening in nginx', () => {
  assert.match(read('js/webpush.js'), /SW_SCOPE = '\/chat\.html'/);
  assert.ok(!/Service-Worker-Allowed/i.test(read('nginx.conf')));
  assert.ok(!/serviceWorker\.register/.test(js.filter(f => f !== 'js/webpush.js').map(read).join('\n')), 'only webpush.js registers a worker');
});

const pages = readdirSync(root).filter(n => n.endsWith('.html'));
test('entry pages: local scripts/styles only, no inline script or handler, no javascript: href, no target=_blank without noopener', () => {
  assert.ok(pages.length >= 4, pages.join());
  for (const p of pages) {
    const h = read(p).replace(/<!--[\s\S]*?-->/g, '');
    for (const m of h.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)) {
      assert.match(m[1], /\bsrc="[^":]*"/, `${p}: script must be a local file: ${m[0].slice(0, 80)}`);
      assert.equal(m[2].trim(), '', `${p}: inline script`);
    }
    for (const m of h.matchAll(/<link\b[^>]*\bhref="([^"]*)"/g)) assert.ok(!/^(https?:)?\/\//.test(m[1]), `${p}: ${m[1]}`);
    assert.ok(!/\son[a-z]+\s*=/i.test(h.replace(/data-[a-z-]+="[^"]*"/g, '')), `${p}: inline handler`);
    assert.ok(!/(href|src|action)\s*=\s*["']\s*javascript:/i.test(h), p);
    for (const m of h.matchAll(/<a\b[^>]*target="_blank"[^>]*>/g)) assert.match(m[0], /rel="[^"]*noopener/, p);
    assert.ok(!/\bintegrity=/.test(h) || /crossorigin/.test(h), p);
  }
});

test('every entry page says no-referrer in a <meta> too (the header covers it; this covers file:// and a bare static host)', () => {
  for (const p of ['index.html', 'chat.html', 'wiki.html', 'desktop-login.html'])
    assert.match(read(p), /<meta name="referrer" content="no-referrer">/, p);
});
