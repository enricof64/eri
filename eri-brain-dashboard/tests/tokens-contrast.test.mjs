// SPDX-License-Identifier: MPL-2.0
// WCAG AA (4.5:1) for the secondary-text token --t3 on the surfaces text sits on, in both themes (css/tokens.css).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(new URL('../css/tokens.css', import.meta.url), 'utf8');
const block = theme => css.match(new RegExp(`html\\[data-theme="${theme}"\\]\\s*\\{([^}]*)\\}`))[1];
const tok = (b, name) => b.match(new RegExp(`--${name}:\\s*(#[0-9A-Fa-f]{6})`))[1];
const lum = hex => {
  const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(x => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
};
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

for (const theme of ['dark', 'light']) {
  test(`--t3 meets 4.5:1 on bg, s1 and s2 (${theme})`, () => {
    const b = block(theme);
    for (const surface of ['bg', 's1', 's2'])
      assert.ok(ratio(tok(b, 't3'), tok(b, surface)) >= 4.5, `${theme}: t3 on ${surface} is ${ratio(tok(b, 't3'), tok(b, surface)).toFixed(2)}`);
  });
}

// Status tones (--rose danger, --amber warn, --aqua ok, --lilac info) are used as text, icons and
// 6-8px dots. WCAG AA: text 4.5:1 on bg/s1/s2 and on a chip tinted with 20% of the tone over s1/s2 (the
// strongest tint the sheets use); non-text indicators 3:1 on bg/s1. Both themes.
const hexRgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
const mix = (fg, bg, a) => { const f = hexRgb(fg), b = hexRgb(bg); return '#' + f.map((x, i) => Math.round(x * a + b[i] * (1 - a)).toString(16).padStart(2, '0')).join(''); };
const TONES = ['rose', 'aqua', 'amber', 'lilac'];
for (const theme of ['dark', 'light']) {
  test(`status tones meet 4.5:1 as text on surfaces and tinted chips (${theme})`, () => {
    const b = block(theme);
    for (const tone of TONES) {
      const c = tok(b, tone);
      for (const surface of ['bg', 's1', 's2'])
        assert.ok(ratio(c, tok(b, surface)) >= 4.5, `${theme}: ${tone} on ${surface} is ${ratio(c, tok(b, surface)).toFixed(2)}`);
      for (const surface of ['s1', 's2']) {
        const chip = mix(c, tok(b, surface), 0.2);
        assert.ok(ratio(c, chip) >= 4.5, `${theme}: ${tone} on its chip over ${surface} is ${ratio(c, chip).toFixed(2)}`);
      }
    }
  });
  test(`status tones meet 3:1 as non-text indicators (${theme})`, () => {
    const b = block(theme);
    for (const tone of TONES)
      for (const surface of ['bg', 's1'])
        assert.ok(ratio(tok(b, tone), tok(b, surface)) >= 3, `${theme}: ${tone} on ${surface}`);
  });
}
