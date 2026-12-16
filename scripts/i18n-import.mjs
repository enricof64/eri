#!/usr/bin/env node
// SPDX-License-Identifier: MPL-2.0
/**
 * Import eri-brain-dashboard/locales/<lang>.json into i18n/src/<lang>/<domain>.json.
 * Idempotent and safe to re-run whenever the locales change (e.g. after a
 * merge): same input, same output, translator `context` notes are preserved.
 *
 *   node scripts/i18n-import.mjs           write i18n/src
 *   node scripts/i18n-import.mjs --check   exit 1 if i18n/src is stale
 */
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { SRC, loadConfig, loadSrc, readLocales, importLocales, serialize, writeFiles } from './i18n-lib.mjs';

const check = process.argv.includes('--check');
const config = loadConfig();
const { files, order } = importLocales(readLocales(), config, loadSrc());
files['../legacy/web-order.json'] = serialize(order);

let stale = 0;
for (const [rel, text] of Object.entries(files)) {
  const p = join(SRC, rel);
  if (!existsSync(p) || readFileSync(p, 'utf8') !== text) { stale++; if (check) console.error(`stale: ${rel}`); }
}
if (check) {
  if (stale) { console.error(`i18n/src is out of date with eri-brain-dashboard/locales (${stale} file(s)). Run: node scripts/i18n-import.mjs`); process.exit(1); }
  console.log('i18n/src is in sync with eri-brain-dashboard/locales');
} else {
  writeFiles(SRC, files);
  console.log(`imported ${Object.keys(files).length} file(s), ${stale} changed`);
}
