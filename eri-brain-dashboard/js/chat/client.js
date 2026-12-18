// SPDX-License-Identifier: MPL-2.0
/**
 * Transport of the chat: REST on `/assist/v1/…` and one WebSocket on
 * `/assist/v1/assist/ws`, both same-origin through the dashboard's nginx.
 *
 * AUTHENTICATION — no token in the browser. nginx forwards `/assist/` to
 * brain-assist and injects the identity the OIDC proxy verified plus a shared
 * secret that only nginx and brain-assist know (nginx.conf, the "chat"
 * location; brain-assist/assist/auth.py, "Trusted-proxy identity"). The page
 * holds nothing that could be stolen and replayed elsewhere: its session is
 * the oauth2-proxy cookie it already had. This is why the chat does not mint
 * an `sbmcp_` token like «Connect the app» does for the phone.
 */
import { wsUrl } from './stream.js';
import { spaceHeader } from '../space-state.js';

export const BASE = '/assist';

export class AssistError extends Error {
  constructor(status, code, message) {
    super(message || code || `HTTP ${status}`);
    this.status = status;
    this.code = code || '';
  }
}

/** JSON request to brain-assist. Errors carry `status` and `code` (SPEC §1.2). */
export async function assist(path, { method, body, signal, raw, space = true, spaceId = '' } = {}) {
  let res;
  // No active space (SPEC §131): a call acts in a work space only when it
  // names one — `spaceId`, the space of what it is about (the open
  // conversation, the project, Impostazioni → I miei modelli's keys) — or the
  // server derives it from the project or conversation (SPEC §128).
  // `space: false` keeps a call personal even when a `spaceId` is passed.
  // a File/Blob goes as it is (the data-export upload, SPEC §234); anything else is JSON
  const blob = typeof Blob !== 'undefined' && body instanceof Blob;
  const headers = { ...(space ? spaceHeader(spaceId) : {}),
    ...(body !== undefined && !blob ? { 'Content-Type': 'application/json' } : {}) };
  try {
    res = await fetch(BASE + path, {
      method: method || (body !== undefined ? 'POST' : 'GET'),
      headers: Object.keys(headers).length ? headers : undefined,
      body: body === undefined ? undefined : (blob ? body : JSON.stringify(body)),
      credentials: 'same-origin', cache: 'no-store', signal,
    });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new AssistError(0, 'network', e.message);
  }
  if (!res.ok) {
    let code = '', msg = '', data = null;
    try {
      const d = await res.json();
      code = d?.error?.code || ''; msg = d?.error?.message || d?.detail || '';
      data = d && typeof d === 'object' ? d : null;      // extra keys of an answer the page needs (a plan to confirm, a job id)
    } catch { /* not JSON: an nginx page (502, 404) */ }
    // oauth2-proxy answers an expired session with a redirect to the login
    // page, which fetch follows: the result is HTML with status 200 or a 401/403.
    throw Object.assign(new AssistError(res.status, code || (res.status === 502 || res.status === 504 ? 'unavailable' : ''), msg), { data });
  }
  if (raw) return res;
  if (res.status === 204) return null;
  const type = res.headers.get('content-type') || '';
  if (!type.includes('json')) throw new AssistError(401, 'auth.session', 'session expired');
  return res.json();
}

/**
 * The chat's WebSocket. Opened lazily, re-opened when needed, one `hello`
 * with `client: "chat"` (SPEC §16.5 — the chat MUST declare it, or its
 * conversations land in the `assistant` category).
 *
 * `onMessage(msg)` receives every JSON message; `onState(state)` gets
 * 'connecting' | 'ready' | 'closed' | 'auth' (authentication refused).
 */
export class ChatSocket {
  constructor({ onMessage, onState, lang, space, hello }) {
    this.helloExtra = hello && typeof hello === 'object' ? hello : null;   // e.g. the Settings chat: {ephemeral, setup, cards}
    this.onMessage = onMessage;
    // The space of the conversation on screen (SPEC §131): a function, read at
    // each connect; '' or absent = personal.
    this.spaceOf = typeof space === 'function' ? space : () => '';
    this.onState = onState || (() => {});
    this.lang = lang || 'en';
    this.ws = null;
    this.ready = null;      // Promise resolved on `ready`
    this.ping = null;
    this.closedByUs = false;
  }

  connect() {
    // A socket opened in another space is closed: the space is fixed at hello.
    if (this.ws && this.ws.readyState <= 1 && this.ready && (this.space || '') !== this.wantSpace()) this.close();
    if (this.ws && this.ws.readyState <= 1 && this.ready) return this.ready;
    this.closedByUs = false;
    this.onState('connecting');
    const ws = new WebSocket(wsUrl(location, BASE));
    this.ws = ws;
    this.ready = new Promise((resolve, reject) => {
      let greeted = false;
      ws.onopen = () => {
        const hello = {
          type: 'hello', client: 'chat', mode: 'app', tts: false, lang: this.lang,
          cards: ['mail', 'secret', 'share'],   // SPEC §263 / §838: this client draws the email composer card and the secure setup card
          app_version: 'web', audio_format: 'pcm16_16k', device_tools: [],
        };
        if (this.helloExtra) Object.assign(hello, this.helloExtra);
        // A browser cannot set headers on a WebSocket: the space goes in the
        // hello, as the apps send it (SPEC §53.1). Absent in Personal.
        const space = this.wantSpace();
        if (space) hello.space_id = space;
        this.space = space;
        ws.send(JSON.stringify(hello));
      };
      ws.onmessage = ev => {
        if (typeof ev.data !== 'string') return;          // no audio: tts is off
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (!greeted) {
          if (msg.type === 'ready') {
            greeted = true;
            this.onState('ready');
            clearInterval(this.ping);
            this.ping = setInterval(() => this.send({ type: 'ping' }), 25000);
            resolve(msg);
            return;
          }
          if (msg.type === 'error') {
            reject(new Error(msg.code || 'ws.error'));
            return;
          }
        }
        if (msg.type === 'pong') return;
        this.onMessage(msg);
      };
      ws.onclose = ev => {
        // a socket replaced by a newer one (space switch) ends in silence
        const stale = this.ws !== null && this.ws !== ws;
        if (!stale) clearInterval(this.ping);
        if (this.ws === ws) { this.ws = null; this.ready = null; }
        if (stale) { if (!greeted) reject(new Error('ws.closed')); return; }
        const auth = ev.code === 4401;
        if (!greeted) reject(new Error(auth ? 'auth' : 'ws.closed'));
        this.onState(auth ? 'auth' : 'closed');
        if (greeted && !this.closedByUs) this.onMessage({ type: 'error', code: 'ws.closed', message: '' });
      };
      ws.onerror = () => { /* onclose follows and decides */ };
    });
    return this.ready;
  }

  /** The space the socket must be opened in: a work id, or '' (personal). */
  wantSpace() {
    const id = this.spaceOf() || '';
    return Object.keys(spaceHeader(id)).length ? id : '';
  }

  send(obj) {
    if (this.ws && this.ws.readyState === 1) {
      this.ws.send(JSON.stringify(obj));
      return true;
    }
    return false;
  }

  /** Send messages in order once the socket is ready. */
  async sendAll(list) {
    await this.connect();
    for (const m of list) if (!this.send(m)) throw new Error('ws.closed');
  }

  close() {
    this.closedByUs = true;
    clearInterval(this.ping);
    try { this.ws?.close(1000); } catch { /* already closed */ }
    this.ws = null; this.ready = null;
  }
}
