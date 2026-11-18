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
    try { detail = (await res.json()).detail || detail; } catch {}
    const err = new Error(typeof detail === 'string' ? detail : `HTTP ${res.status}`);
    // Il codice di stato viaggia con l'errore, e non solo il messaggio.
    //
    // Serve perché «non collegato» e «non risponde» sono due esiti diversi che
    // arrivano dalla stessa `throw`: il backend distingue 404 (il profilo non ha
    // quel connettore — nulla è rotto, si va in Impostazioni) da 502 (il
    // servizio a valle è irraggiungibile — è un guasto, si riprova). Senza lo
    // stato l'unico appiglio sarebbe leggere il testo del `detail`, cioè far
    // dipendere il comportamento dell'interfaccia dalla formulazione italiana di
    // un messaggio del server: si romperebbe alla prima riscrittura di quella
    // frase, e in silenzio — mostrando «errore» dove andava mostrato l'invito a
    // collegare il connettore.
    //
    // È additivo: chi legge solo `e.message` non si accorge di nulla.
    err.status = res.status;
    // Il codice d'errore macchina-leggibile, quando c'è (docs/i18n.md §6).
    //
    // Il `detail` di un'eccezione HTTP è diagnostica: sta in inglese, non si
    // traduce, e lo leggono i log, `curl`, i client MCP e chi incolla uno
    // stack trace in una issue. Ma una manciata di quelle eccezioni sono
    // *interfaccia* — la risposta al form che l'utente ha appena compilato —
    // e quelle portano un `X-Error-Code` stabile su cui la dashboard può
    // tradurre. Stabile è la parola: il codice non cambia quando si riformula
    // la frase inglese, che è esattamente ciò che rendeva impossibile
    // agganciarsi al testo del `detail`.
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

/** Testo da mostrare per un errore di `api()`.
 *
 * Stessa proprietà dei connettori (§5): un errore senza codice, o con un
 * codice che nessuna traduzione copre, ripiega sul `detail` inglese — mai
 * vuoto, mai una chiave grezza in faccia all'utente. Va usata ovunque oggi si
 * scriva `e.message`, che resta il ripiego e quindi continua a funzionare.
 */
export function errMessage(e) {
  const msg = (e && e.message) || '';
  return e && e.code ? t(`error.${e.code}`, null, msg) : msg;
}

export const RAG = '/rag';  // nginx proxies /rag/ → the RAG service (RAG_UPSTREAM, default eri-rag-api:8771) (v1 uses same prefix)

export function debounce(fn, ms = 300) {
  // `timer`, non `t`: in questo modulo `t` è ora la funzione di traduzione, e
  // una variabile locale con quel nome la coprirebbe in silenzio.
  let timer; return (...a) => { clearTimeout(timer); timer = setTimeout(() => fn(...a), ms); };
}
