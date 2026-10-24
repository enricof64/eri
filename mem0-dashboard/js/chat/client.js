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
import { spaceHeaders, helloSpaceId } from '../space-state.js';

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
  // The active work space (SPEC §56): the same selector the apps send.
  // `spaceId`: this call acts in that space whatever is active (Impostazioni
  // → I miei modelli manages a space's keys from the personal Sistema).
  const headers = { ...(spaceId ? { 'X-Brain-Space': spaceId } : space ? spaceHeaders() : {}),
    ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) };
  try {
    res = await fetch(BASE + path, {
      method: method || (body !== undefined ? 'POST' : 'GET'),
      headers: Object.keys(headers).length ? headers : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: 'same-origin', cache: 'no-store', signal,
    });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new AssistError(0, 'network', e.message);
  }
  if (!res.ok) {
    let code = '', msg = '';
    try {
      const d = await res.json();
      code = d?.error?.code || ''; msg = d?.error?.message || d?.detail || '';
    } catch { /* not JSON: an nginx page (502, 404) */ }
    // oauth2-proxy answers an expired session with a redirect to the login
    // page, which fetch follows: the result is HTML with status 200 or a 401/403.
    throw new AssistError(res.status, code || (res.status === 502 || res.status === 504 ? 'unavailable' : ''), msg);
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
  constructor({ onMessage, onState, lang }) {
    this.onMessage = onMessage;
    this.onState = onState || (() => {});
    this.lang = lang || 'en';
    this.ws = null;
    this.ready = null;      // Promise resolved on `ready`
    this.ping = null;
    this.closedByUs = false;
  }

  connect() {
    // A socket opened in another space is closed: the space is fixed at hello.
    if (this.ws && this.ws.readyState <= 1 && this.ready && (this.space || '') !== helloSpaceId()) this.close();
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
          app_version: 'web', audio_format: 'pcm16_16k', device_tools: [],
        };
        // A browser cannot set headers on a WebSocket: the space goes in the
        // hello, as the apps send it (SPEC §53.1). Absent in Personal.
        const space = helloSpaceId();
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
