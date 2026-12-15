#!/usr/bin/env node
// SPDX-License-Identifier: MPL-2.0
// Downloads the dashboard's self-hosted fonts into eri-brain-dashboard/fonts/.
//
// Run it by hand when the icon list changes, then commit the woff2 files.
// Nothing fetches fonts at build or run time: the browser only ever loads them
// from the dashboard itself (no CDN, see css/fonts.css).
//
//   node scripts/fetch-dashboard-fonts.mjs          # all three
//   node scripts/fetch-dashboard-fonts.mjs icons    # only Material Symbols
//
// - Geist and Geist Mono: the latin subset of the variable fonts, as Google
//   Fonts serves them (SIL OFL 1.1).
// - Material Symbols Rounded: only the icons listed in
//   eri-brain-dashboard/fonts/material-symbols.txt (`icon_names=`), variable on
//   FILL, wght and opsz (Apache-2.0). The full font is ~4 MB; the subset is a
//   few tens of KB. tests/icons.test.mjs fails when the code uses an icon that
//   is not in the list — add it there, then run this script.
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', 'eri-brain-dashboard', 'fonts');
// Google Fonts picks the format from the User-Agent: this one gets woff2.
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36';

export function iconNames(text) {
  return [...new Set(text.split(/\r?\n/).map(l => l.replace(/#.*/, '').trim()).filter(Boolean))].sort();
}

async function css(url) {
  const r = await fetch(url, { headers: { 'User-Agent': UA } });
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.text();
}

/** The woff2 URL of the block whose comment is `/* latin *\/` (or the only one). */
function pick(text, family, subset) {
  const blocks = text.split('@font-face').slice(1);
  for (let i = 0; i < blocks.length; i++) {
    const before = text.split('@font-face')[i];
    if (subset && !before.trimEnd().endsWith(`/* ${subset} */`)) continue;
    if (!blocks[i].includes(`'${family}'`)) continue;
    const m = blocks[i].match(/url\((https:[^)]+)\)/);
    if (m) return m[1];
  }
  throw new Error(`no ${subset || 'single'} block for ${family}`);
}

async function save(url, name) {
  const r = await fetch(url, { headers: { 'User-Agent': UA } });
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  const buf = Buffer.from(await r.arrayBuffer());
  writeFileSync(join(ROOT, name), buf);
  const sha = createHash('sha256').update(buf).digest('hex').slice(0, 16);
  console.log(`${name.padEnd(36)} ${String(buf.length).padStart(8)} B  sha256 ${sha}…`);
}

async function main(which) {
  if (which === 'all' || which === 'text') {
    const t = await css('https://fonts.googleapis.com/css2?family=Geist:wght@100..900&family=Geist+Mono:wght@100..900&display=swap');
    await save(pick(t, 'Geist', 'latin'), 'geist-latin-var.woff2');
    await save(pick(t, 'Geist Mono', 'latin'), 'geist-mono-latin-var.woff2');
  }
  if (which === 'all' || which === 'icons') {
    const names = iconNames(readFileSync(join(ROOT, 'material-symbols.txt'), 'utf8'));
    const t = await css('https://fonts.googleapis.com/css2?family=Material+Symbols+Rounded:opsz,wght,FILL,GRAD@20..48,300..600,0..1,0'
      + `&icon_names=${names.join(',')}&display=block`);
    await save(pick(t, 'Material Symbols Rounded', null), 'material-symbols-rounded.woff2');
    console.log(`${names.length} icons`);
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  main(process.argv[2] || 'all').catch(e => { console.error(e.message); process.exit(1); });
}
