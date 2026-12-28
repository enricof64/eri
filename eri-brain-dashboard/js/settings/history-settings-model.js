// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of Impostazioni → Chat → Cronologia (retention of the chat history, export, import).
 * No DOM, no network. Routes: GET/PUT /v1/history/settings, GET /v1/history/export, POST /v1/history/import.
 */

/** The longest retention the server accepts, in days (history/routes.py SettingsIn). */
export const MAX_DAYS = 36500;
/** The format name an export carries (history/service.py EXPORT_FORMAT) and the newest version this page can read. */
export const EXPORT_FORMAT = 'brain-assist.history';
export const EXPORT_VERSION = 1;
/** nginx lets 60 MB through on this route. */
export const MAX_IMPORT_BYTES = 60 * 1024 * 1024;

/** The server's answer to GET /v1/history/settings, made safe to draw. */
export function normalizeSettings(data) {
  const d = data && typeof data === 'object' ? data : {};
  const num = v => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);
  const days = num(d.retention_days);
  const def = num(d.retention_days_default);
  return { days: days === null ? 0 : days, defaultDays: def === null ? 0 : def, custom: num(d.retention_days_custom) !== null };
}

/**
 * The text of the retention field: '' = back to the server default (sent as null), '0' = keep forever,
 * a number up to MAX_DAYS otherwise. Returns {ok, value} where value is what the PUT body carries.
 */
export function parseRetention(text) {
  const s = String(text ?? '').trim().replace(',', '.');
  if (s === '') return { ok: true, value: null };
  if (!/^\d{1,5}(\.\d{1,2})?$/.test(s)) return { ok: false, value: null };
  const n = Number(s);
  return n <= MAX_DAYS ? { ok: true, value: n } : { ok: false, value: null };
}

/**
 * Reads the text of a file the person picked as an ERI history export. Checks only what the server also checks first,
 * so a wrong file is refused here without a 60 MB upload. Content of the chats is never looked at beyond counts.
 * @returns {{ok: true, doc: object, conversations: number} | {ok: false, reason: 'json'|'format'|'version'|'empty'}}
 */
export function readImport(text) {
  let doc;
  try { doc = JSON.parse(text); } catch { return { ok: false, reason: 'json' }; }
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return { ok: false, reason: 'format' };
  if (doc.format === EXPORT_FORMAT) {
    if ((Number(doc.version) || 0) > EXPORT_VERSION) return { ok: false, reason: 'version' };
    const n = Array.isArray(doc.conversations) ? doc.conversations.length : 0;
    return n ? { ok: true, doc, conversations: n } : { ok: false, reason: 'empty' };
  }
  // a single conversation export
  if (doc.conversation && Array.isArray(doc.messages)) return doc.messages.length ? { ok: true, doc, conversations: 1 } : { ok: false, reason: 'empty' };
  return { ok: false, reason: 'format' };
}

/** The import answer ({projects, conversations, messages}) as three safe counts. */
export function importCounts(res) {
  const n = k => (res && Number.isFinite(res[k]) && res[k] > 0 ? Math.floor(res[k]) : 0);
  return { projects: n('projects'), conversations: n('conversations'), messages: n('messages') };
}

/** File name of the downloaded export: history-YYYYMMDD.json (the date is the browser's, in UTC). */
export function exportFileName(now = new Date()) {
  return `history-${now.toISOString().slice(0, 10).replace(/-/g, '')}.json`;
}
