// The model picker with coloured tags (SPEC §197): «API» / «locale» / «telefono» next to the model's own name.
import test from 'node:test';
import assert from 'node:assert/strict';
import { menuHtml, tagHtml } from '../js/chat/model-menu.js';

const escHtml = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const WORDS = { 'tab.chat.models.location.api': 'API', 'tab.chat.models.location.server': 'locale', 'tab.chat.models.location.local': 'telefono' };
const t = k => WORDS[k] || k;

test('tagHtml: a coloured tag per location, anything unknown is the owner\'s server', () => {
  assert.equal(tagHtml('api', { t, escHtml }), '<span class="mtag mtag--api">API</span>');
  assert.equal(tagHtml('server', { t, escHtml }), '<span class="mtag mtag--server">locale</span>');
  assert.equal(tagHtml('local', { t, escHtml }), '<span class="mtag mtag--local">telefono</span>');
  assert.equal(tagHtml('whatever', { t, escHtml }), '<span class="mtag mtag--server">locale</span>');
});

const OPTS = [
  { key: '', label: 'Qwen 3.8 27B', location: 'server', available: true },
  { key: 'p1/gemini-4', label: 'Gemini 4 Hydrogen', location: 'api', available: true },
  { key: 'p1/old', label: 'Old <b>model</b>', location: 'api', available: false },
];

test('menuHtml: the current model and its tag on the button, every model with its tag in the list', () => {
  const h = menuHtml({ attr: 'chat', options: OPTS, current: 'p1/gemini-4', label: 'Model', t, escHtml });
  assert.match(h, /data-mmenu="chat"/);
  // the button says the current model and its tag — no company prefix, no «paid» word
  assert.match(h, /<button[^>]*data-mmenu-toggle[^>]*>.*?Gemini 4 Hydrogen<\/span><span class="mtag mtag--api">API<\/span>/s);
  assert.equal((h.match(/data-mmenu-opt=/g) || []).length, 3);
  assert.match(h, /data-mmenu-opt="p1\/gemini-4"[^>]*aria-selected="true"/);
  assert.match(h, /data-mmenu-opt=""[^>]*aria-selected="false"/);
  assert.ok(!/pagamento|paid/i.test(h));
});

test('menuHtml: an unavailable model is disabled; labels are escaped; no current falls back to the first', () => {
  const h = menuHtml({ attr: 'x', options: OPTS, current: 'nope', t, escHtml });
  assert.match(h, /data-mmenu-opt="p1\/old"[^>]*disabled/);
  assert.ok(!h.includes('<b>model</b>') && h.includes('Old &lt;b&gt;model&lt;/b&gt;'));
  assert.match(h, /mmenu-btn[^>]*>.*?Qwen 3\.8 27B/s);
});

test('menuHtml: disabled, and nothing to show', () => {
  assert.match(menuHtml({ attr: 'x', options: OPTS, current: '', disabled: true, t, escHtml }), /data-mmenu-toggle[^>]* disabled/);
  assert.match(menuHtml({ attr: 'x', options: [], current: '', t, escHtml }), /<div class="mmenu-pop"/);
});
