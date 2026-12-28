// SPDX-License-Identifier: MPL-2.0
/** Pure helpers of Impostazioni → Memoria → «Esporta i miei dati» (GET /v1/me/export, a ZIP). No DOM, no network. */

/** The refusals the server gives on purpose (eri-brain-api export.py), each with a translated sentence in errors.json. */
export const KNOWN_CODES = ['export.not_self', 'export.not_a_person', 'export.impersonation'];

/** The error key to show for a refused export: the code when it is one of ours, a 401/403 without a code is a lost session. */
export function exportErrorKey(code, status) {
  if (KNOWN_CODES.includes(code)) return `error.${code}`;
  if (status === 401 || status === 403) return 'tab.sistema.mydata.signin';
  return '';
}

/** `eri-export-YYYYMMDD.zip` from a Content-Disposition header, or a safe default; never a path. */
export function fileName(disposition, now = new Date()) {
  const m = /filename="?([A-Za-z0-9._-]{1,80})"?/.exec(String(disposition || ''));
  if (m && /\.zip$/i.test(m[1])) return m[1];
  return `eri-export-${now.toISOString().slice(0, 10).replace(/-/g, '')}.zip`;
}

/** A readable size: 1.4 MB. */
export function sizeText(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}
