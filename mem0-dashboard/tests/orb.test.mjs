// SPDX-License-Identifier: AGPL-3.0-only
// <eri-orb> markup (js/orb-ui.js) and ERI's live state.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { orb, setEriMode, eriMode } from '../js/orb-ui.js';

test('orb() writes a decorative <eri-orb> with only known attributes', () => {
  assert.equal(orb(30, { nohalo: true }), '<eri-orb size="30" mode="idle" nohalo aria-hidden="true"></eri-orb>');
  assert.equal(orb(160, { interactive: true, rings: true, core: 0.42, mode: 'thinking' }),
    '<eri-orb size="160" mode="thinking" core="0.42" interactive rings aria-hidden="true"></eri-orb>');
  // Bad input never reaches the markup.
  assert.match(orb('"><script>', { mode: '"x', core: 'y', bias: '<b>' }), /^<eri-orb size="44" mode="idle" aria-hidden="true"><\/eri-orb>$/);
  assert.match(orb(9999), /size="400"/);
});

test('live orbs start in the current ERI mode', () => {
  setEriMode('thinking');
  assert.equal(eriMode(), 'thinking');
  assert.match(orb(28, { live: true, mode: 'idle' }), /mode="thinking"[^>]*data-live/);
  setEriMode('nonsense');
  assert.equal(eriMode(), 'idle');
});

test('js/orb.js is the vendored handoff element, registered once, no network', () => {
  const src = readFileSync(new URL('../js/orb.js', import.meta.url), 'utf8');
  assert.match(src, /customElements\.get\('eri-orb'\)/);
  assert.match(src, /customElements\.define\('eri-orb'/);
  assert.doesNotMatch(src, /https?:\/\/|fetch\(|import\s/);
});

test('resize() skips an unchanged canvas.width/height (clearing the bitmap otherwise)', () => {
  // js/chat/inline-cards.js keeps a message's <eri-orb> across a streamed
  // delta, which disconnects and reconnects it; connectedCallback() always
  // calls resize(). Without this guard that blanks the canvas every delta
  // (assigning canvas.width/height clears it even when unchanged, per spec).
  const src = readFileSync(new URL('../js/orb.js', import.meta.url), 'utf8');
  const fn = src.slice(src.indexOf('resize() {'), src.indexOf('drive() {'));
  assert.match(fn, /this\.cv\.width === w && this\.cv\.height === h/);
});

test('no ◈ glyph is left in the code (the orb replaced it)', () => {
  for (const f of ['js/dock.js', 'js/tabs/oggi.js', 'js/tabs/cerca.js', 'js/tabs/crm.js', 'js/tabs/memorie.js',
    'js/tabs/accessi.js', 'js/voice-chat.js', 'js/app.js']) {
    const code = readFileSync(new URL(`../${f}`, import.meta.url), 'utf8').replace(/\/\/.*$|\/\*[\s\S]*?\*\//gm, '');
    assert.doesNotMatch(code, /◈|⟡/, f);
  }
});
