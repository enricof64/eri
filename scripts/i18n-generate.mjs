#!/usr/bin/env node
// SPDX-License-Identifier: MPL-2.0
/**
 * Generate eri-brain-dashboard/locales/<lang>.json from i18n/src. The output is
 * byte-identical to the committed files (the files stay where they are).
 *
 *   node scripts/i18n-generate.mjs           write the locales
 *   node scripts/i18n-generate.mjs --check   exit 1 if the committed locales differ from i18n/src
 *   node scripts/i18n-generate.mjs --roundtrip  in memory: import the current locales, generate, compare
 *                                            (proves the format is lossless; does not depend on i18n/src being fresh)
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { LOCALES, ORDER_FILE, loadConfig, loadSrc, readJson, readLocales, importLocales, generateLocales, serialize } from './i18n-lib.mjs';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { writeFiles } from './i18n-lib.mjs';

const check = process.argv.includes('--check');
if (process.argv.includes('--roundtrip')) {
  const cur = readLocales();
  const { files, order } = importLocales(cur, loadConfig());
  const dir = mkdtempSync(join(tmpdir(), 'i18n-rt-'));
  let bad = 0;
  try {
    writeFiles(dir, files);
    const out = generateLocales(loadSrc(dir), order, Object.keys(cur));
    for (const lang of Object.keys(cur)) if (serialize(out[lang]) !== readFileSync(join(LOCALES, `${lang}.json`), 'utf8')) { bad++; console.error(`not lossless: ${lang}`); }
  } finally { rmSync(dir, { recursive: true, force: true }); }
  if (bad) process.exit(1);
  console.log('import -> generate reproduces the current locales byte for byte');
  process.exit(0);
}
const src = loadSrc();
const order = existsSync(ORDER_FILE) ? readJson(ORDER_FILE) : {};
const out = generateLocales(src, order, Object.keys(src));
let bad = 0;
for (const [lang, obj] of Object.entries(out)) {
  const p = join(LOCALES, `${lang}.json`);
  const text = serialize(obj);
  if (check) {
    if (!existsSync(p) || readFileSync(p, 'utf8') !== text) { bad++; console.error(`differs: eri-brain-dashboard/locales/${lang}.json`); }
  } else writeFileSync(p, text);
}
if (check) {
  if (bad) { console.error('Generated locales do not match the committed ones. Run: node scripts/i18n-import.mjs && node scripts/i18n-generate.mjs'); process.exit(1); }
  console.log('generated locales match the committed files');
}
