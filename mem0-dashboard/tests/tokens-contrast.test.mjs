// SPDX-License-Identifier: AGPL-3.0-only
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
