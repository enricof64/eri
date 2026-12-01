// SPDX-License-Identifier: AGPL-3.0-only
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

test('an entry without a location has no tag (a «none» / «off» entry); a button text of its own', () => {
  const h = menuHtml({ attr: 'code-advisor', current: 'p1/x', t, escHtml, options: [
    { key: '', label: 'Advisor: off', location: null },
    { key: 'p1/x', label: 'Opus', button: 'Advisor: Opus', location: 'api' }] });
  assert.match(h, /data-mmenu-opt=""[^>]*>\s*<span class="mmenu-name">Advisor: off<\/span><\/button>/);   // no tag after it
  assert.match(h, /data-mmenu-toggle[^>]*>.*?Advisor: Opus<\/span><span class="mtag mtag--api">API<\/span>/s);
  assert.match(h, /data-mmenu-opt="p1\/x"[^>]*>\s*<span class="mmenu-name">Opus<\/span><span class="mtag mtag--api">API<\/span>/);
  const off = menuHtml({ attr: 'x', current: '', t, escHtml, options: [{ key: '', label: 'Advisor: off', location: null }] });
  assert.ok(!off.includes('mtag'));
});

test('a placeholder menu (an action: «Secondo parere») says the placeholder and marks nothing current', () => {
  const h = menuHtml({ attr: 'second', current: '', placeholder: 'Secondo parere', t, escHtml, options: OPTS.slice(1, 2) });
  assert.match(h, /data-mmenu-toggle[^>]*><span class="mmenu-name">Secondo parere<\/span><span class="mmenu-caret"/);   // no tag on the button
  assert.match(h, /data-mmenu-opt="p1\/gemini-4"[^>]*aria-selected="false"/);
  assert.ok(!h.includes('is-cur'));
});

test('down opens the popup below (the page forms), the composer\'s opens above', () => {
  assert.match(menuHtml({ attr: 'form:executor', current: '', down: true, t, escHtml, options: OPTS }), /class="mmenu mmenu--down"/);
  assert.match(menuHtml({ attr: 'chat', current: '', t, escHtml, options: OPTS }), /class="mmenu" /);
});

test('a menu can stand in for a form field: a hidden input with the current key; options carry their label for the button', () => {
  const h = menuHtml({ attr: 'agent-model', inputName: 'model', current: 'p1/gemini-4', t, escHtml, options: OPTS });
  assert.match(h, /<input type="hidden" name="model" value="p1\/gemini-4">/);
  assert.match(h, /data-mmenu-opt="p1\/gemini-4"[^>]*data-label="Gemini 4 Hydrogen"|data-label="Gemini 4 Hydrogen"[^>]*data-mmenu-opt="p1\/gemini-4"/);
  const pref = menuHtml({ attr: 'pref-model', inputPref: 'default_model', current: '', t, escHtml, options: OPTS });
  assert.match(pref, /<input type="hidden" data-pref="default_model" value="">/);
  assert.ok(!menuHtml({ attr: 'x', current: '', t, escHtml, options: OPTS }).includes('type="hidden"'));
});

test('an option with a price shows it small under the name and speaks the full text', () => {
  const html = menuHtml({ attr: 'x', current: 'a', t: k => k, escHtml: s => String(s),
    options: [{ key: 'a', label: 'Model A', location: 'api', available: true,
      price: { text: '$2 / $10 per M', aria: '2 US dollars input', title: 'detail' } },
    { key: 'b', label: 'Model B', location: 'server', available: true }] });
  assert.match(html, /<span class="mmenu-price" aria-hidden="true">\$2 \/ \$10 per M<\/span>/);
  assert.match(html, /<span class="visually-hidden">2 US dollars input<\/span>/);
  assert.match(html, /title="detail"/);
  // the button (current model) stays compact: no price there, and an option without one is unchanged
  assert.equal((html.match(/mmenu-price/g) || []).length, 1);
});

test('btnClass lands on the toggle only; a reasoning menu has no tag', () => {
  const h = menuHtml({ attr: 'reason', current: 'high', btnClass: 'chat-reason-pick--on', t, escHtml,
    options: [{ key: 'off', label: 'No reasoning', location: null }, { key: 'high', label: 'Reasoning · High', location: null }] });
  assert.match(h, /class="chat-model-pick mmenu-btn chat-reason-pick--on" data-mmenu-toggle/);
  assert.doesNotMatch(h, /mtag/);
  assert.doesNotMatch(h, /<select/);
  assert.match(h, /mmenu-name">Reasoning · High<\/span><span class="mmenu-caret"/);
});
