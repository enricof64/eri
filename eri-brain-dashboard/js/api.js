// SPDX-License-Identifier: MPL-2.0
import { t, has } from './i18n.js';
import { errorKind, refusalKey } from './impersonation-model.js';
import { scopeHeaders, requestArchive } from './space-state.js';

const BASE = '/api';
const controllers = new Map();

export async function api(path, { method, body, abortKey, space = true, archive = '' } = {}) {
  let signal;
  if (abortKey) {
    controllers.get(abortKey)?.abort();
    const c = new AbortController(); controllers.set(abortKey, c); signal = c.signal;
  }
  // No active space (SPEC §131): a request carries `X-Brain-Space` only when
  // it is about a work space's archive — its `user_id` is that space's scope
  // (a section reading a work archive, SPEC §56.2). Every other request is
  // exactly the personal one. `space: false` for routes that address a space
  // in their path or must stay personal. `archive`: the archive a request is
  // about when it does not name it (a memory's id: DELETE, PATCH).
  const headers = { ...(space ? scopeHeaders(archive || requestArchive(path, body)) : {}),
    ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) };
  const res = await fetch(BASE + path, {
    method: method || (body !== undefined ? 'POST' : 'GET'),
    headers: Object.keys(headers).length ? headers : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined, signal,
  });
  if (!res.ok) {
    let detail = res.status;
    let errBody = null;
    try { errBody = await res.json(); detail = (errBody && errBody.detail) || detail; } catch {}
    const err = new Error(typeof detail === 'string' ? detail : `HTTP ${res.status}`);
    // The status code travels with the error, and not just the message.
    //
    // It is needed because «not connected» and «not responding» are two different outcomes that
    // arrive from the same `throw`: the backend distinguishes 404 (the profile doesn't have
    // that connector — nothing is broken, go to Settings) from 502 (the
    // downstream service is unreachable — it is a fault, retry). Without the
    // status the only hold would be reading the `detail` text, i.e. making the
    // interface's behavior depend on the Italian wording of
    // a server message: it would break at the first rewrite of that
    // sentence, and silently — showing «errore» where the invitation to
    // connect the connector should have been shown.
    //
    // It is additive: whoever reads only `e.message` notices nothing.
    err.status = res.status;
    // The parsed JSON body of the refusal, for answers that carry data (a guarded settings change returns the
    // confirmation token and the word to type there). Additive, like `status`.
    err.body = errBody;
    // The machine-readable error code, when there is one (docs/i18n.md §6).
    //
    // The `detail` of an HTTP exception is diagnostics: it is in English, not
    // translated, and is read by logs, `curl`, MCP clients and whoever pastes a
    // stack trace into an issue. But a handful of those exceptions are
    // *interface* — the response to the form the user has just filled in —
    // and those carry a stable `X-Error-Code` that the dashboard can
    // translate on. Stable is the word: the code doesn't change when the
    // English sentence is reworded, which is exactly what made it impossible to
    // hook onto the text of the `detail`.
    err.code = res.headers.get('X-Error-Code') || '';
    // «Configure as» (SPEC 321): a dead session reloads the page as the
    // administrator; a hard limit says why, in the user's language.
    const kind = errorKind(err.code);
    if (kind === 'expired') {
      location.reload();
    } else if (kind === 'refused' && has(refusalKey(err.code))) {
      err.message = t(refusalKey(err.code));
    }
    throw err;
  }
  return res.status === 204 ? null : res.json();
}

/** Text to show for an `api()` error.
 *
 * Same property as the connectors (§5): an error without a code, or with a
 * code that no translation covers, falls back to the English `detail` — never
 * empty, never a raw key in the user's face. It should be used wherever today
 * `e.message` is written, which remains the fallback and so keeps working.
 */
export function errMessage(e) {
  const msg = (e && e.message) || '';
  return e && e.code ? t(`error.${e.code}`, null, msg) : msg;
}

export const RAG = '/rag';  // nginx proxies /rag/ → the RAG service (RAG_UPSTREAM, default eri-rag-api:8771) (v1 uses same prefix)

export function debounce(fn, ms = 300) {
  // `timer`, not `t`: in this module `t` is now the translation function, and
  // a local variable with that name would silently shadow it.
  let timer; return (...a) => { clearTimeout(timer); timer = setTimeout(() => fn(...a), ms); };
}
