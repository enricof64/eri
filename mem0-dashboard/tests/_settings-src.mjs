// SPDX-License-Identifier: AGPL-3.0-only
// The Impostazioni code is split across js/tabs/sistema.js (entry) and js/settings/*.js (one module per section).
// A test that asserts on its source text reads them as one body, so the assertion does not care which file a
// function lives in.
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const JS = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'js');

export function settingsSource() {
  const dir = path.join(JS, 'settings');
  const parts = [readFileSync(path.join(JS, 'tabs', 'sistema.js'), 'utf8')];
  for (const f of readdirSync(dir).filter((x) => x.endsWith('.js')).sort()) parts.push(readFileSync(path.join(dir, f), 'utf8'));
  return parts.join('\n');
}
