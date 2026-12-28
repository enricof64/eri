// SPDX-License-Identifier: MPL-2.0
/**
 * Minimal Matrix Client-Server API client over fetch (spec v1.12), the same calls the ERI Messaggi phone app makes
 * (core/messaggi MatrixApi.kt): password login, sync with the app's filter, /messages, send, redact, read receipt,
 * authenticated media (v1.11) and upload. No SDK, no crypto: encrypted rooms are shown as "open on your phone".
 *
 * Secrets: the access token lives in the closure of one client object and is only sent as a Bearer header to the
 * configured homeserver origin. Nothing here logs: errors carry status/errcode, never a body or a token.
 * `fetchFn` / `xhrFactory` are injectable so the tests use a fake homeserver.
 */

export class MatrixError extends Error {
  constructor(status, errcode, retryAfterMs) {
    super(`matrix ${status} ${errcode || ''}`.trim());   // never the server's free text: it can echo content
    this.status = status; this.errcode = errcode || ''; this.retryAfterMs = retryAfterMs || 0;
  }
}

/** Same filter as the phone app: lazy-loaded members, nothing else (measured there: a bigger limit made syncs larger). */
export const SYNC_FILTER = '{"room":{"state":{"lazy_load_members":true},"timeline":{"lazy_load_members":true}}}';
export const DEVICE_NAME = 'ERI Messaggi (web)';

/** `https://host[:port]` only (what the CSP allows), no path, no credentials. Anything else -> ''. */
export function normalizeOrigin(s) {
  try {
    const u = new URL(String(s || '').trim());
    if (!/^https?:$/.test(u.protocol) || !u.hostname || u.username || u.password) return '';
    return u.origin;
  } catch { return ''; }
}

export function parseMxc(mxc) {
  const m = /^mxc:\/\/([A-Za-z0-9.:_-]{1,255})\/([A-Za-z0-9_-]{1,255})$/.exec(String(mxc || ''));
  return m ? { server: m[1], id: m[2] } : null;
}

const enc = encodeURIComponent;
export function newTxnId(rand = () => Math.random().toString(36).slice(2)) { return `web${Date.now().toString(36)}${rand()}${rand()}`; }

/** Voice recorder formats the browser may offer, best first for the bridges (mautrix-whatsapp fully supports ogg/opus only). */
export const VOICE_MIMES = ['audio/ogg;codecs=opus', 'audio/webm;codecs=opus', 'audio/mp4'];
export function pickVoiceMime(isSupported) { return VOICE_MIMES.find(m => { try { return !!isSupported(m); } catch { return false; } }) || ''; }
export function voiceFilename(mime) { return /ogg/.test(mime) ? 'voice-message.ogg' : /webm/.test(mime) ? 'voice-message.webm' : 'voice-message.m4a'; }

/** m.room.message content of a media message, as the phone app builds it (mediaMessageContent in MatrixDto.kt). */
export function mediaContent({ msgtype, mxc, filename, mime, size, durationMs, voice, w, h, replyTo }) {
  const c = { msgtype, body: filename, filename, url: mxc, info: { mimetype: mime, size } };
  if (w) c.info.w = w;
  if (h) c.info.h = h;
  if (durationMs) c.info.duration = Math.round(durationMs);
  if (voice) { c['org.matrix.msc3245.voice'] = {}; if (durationMs) c['org.matrix.msc1767.audio'] = { duration: Math.round(durationMs) }; }
  return withReply(c, replyTo);
}
export function msgtypeForMime(mime) {
  const m = String(mime || '').toLowerCase();
  return m.startsWith('image/') ? 'm.image' : m.startsWith('video/') ? 'm.video' : m.startsWith('audio/') ? 'm.audio' : 'm.file';
}
export function textContent(body, replyTo) { return withReply({ msgtype: 'm.text', body: String(body) }, replyTo); }
/** Matrix reply: m.relates_to.m.in_reply_to (bridges turn it into a native quoted reply). No fallback text is added. */
export function withReply(content, replyTo) {
  if (replyTo) content['m.relates_to'] = { 'm.in_reply_to': { event_id: replyTo } };
  return content;
}

export class MatrixClient {
  constructor({ homeserver, token = '', fetchFn, xhrFactory } = {}) {
    this.base = normalizeOrigin(homeserver);
    this._token = token;
    this._fetch = fetchFn || ((...a) => globalThis.fetch(...a));
    this._xhr = xhrFactory || (() => new XMLHttpRequest());
    this._cfg = null;
  }
  get signedIn() { return !!this._token; }
  setToken(t) { this._token = t || ''; }

  _headers(json) {
    const h = {};
    if (this._token) h.Authorization = `Bearer ${this._token}`;
    if (json) h['Content-Type'] = 'application/json';
    return h;
  }

  async _json(method, path, body, { signal } = {}) {
    if (!this.base) throw new MatrixError(0, 'M_NO_HOMESERVER');
    let r;
    try {
      r = await this._fetch(this.base + path, { method, headers: this._headers(body !== undefined), body: body === undefined ? undefined : JSON.stringify(body), signal, credentials: 'omit', referrerPolicy: 'no-referrer' });
    } catch (e) { throw new MatrixError(0, e && e.name === 'AbortError' ? 'ABORTED' : 'NETWORK'); }
    let j = {};
    try { j = await r.json(); } catch { j = {}; }
    if (!r.ok) throw new MatrixError(r.status, j && j.errcode, j && j.retry_after_ms);
    return j;
  }

  async login(username, password) {
    const j = await this._json('POST', '/_matrix/client/v3/login', {
      type: 'm.login.password', identifier: { type: 'm.id.user', user: String(username) }, password: String(password),
      initial_device_display_name: DEVICE_NAME });
    this._token = j.access_token || '';
    return { userId: j.user_id, deviceId: j.device_id, token: this._token };
  }
  /** What the homeserver offers: password and/or single sign-on (with its identity providers). Never throws: a failure means "password only". */
  async loginFlows() {
    try {
      const j = await this._json('GET', '/_matrix/client/v3/login');
      const flows = Array.isArray(j.flows) ? j.flows : [];
      const sso = flows.find(f => f && f.type === 'm.login.sso');
      const providers = sso && Array.isArray(sso.identity_providers)
        ? sso.identity_providers.filter(p => p && typeof p.id === 'string' && p.id).map(p => ({ id: p.id, name: typeof p.name === 'string' && p.name ? p.name : p.id })) : [];
      return { password: flows.some(f => f && f.type === 'm.login.password'), sso: !!sso, providers };
    } catch { return { password: true, sso: false, providers: [] }; }
  }
  /** The address the browser is sent to for the standard SSO redirect; it comes back to `redirectUrl` with ?loginToken=. */
  ssoRedirectUrl(redirectUrl, idpId = '') {
    return `${this.base}/_matrix/client/v3/login/sso/redirect${idpId ? `/${enc(idpId)}` : ''}?redirectUrl=${enc(redirectUrl)}`;
  }
  /** Exchange the one-time login token the homeserver put in the return URL; same result as login(). */
  async loginWithToken(loginToken) {
    const j = await this._json('POST', '/_matrix/client/v3/login', { type: 'm.login.token', token: String(loginToken), initial_device_display_name: DEVICE_NAME });
    this._token = j.access_token || '';
    return { userId: j.user_id, deviceId: j.device_id, token: this._token };
  }
  async logout() { try { await this._json('POST', '/_matrix/client/v3/logout', {}); } finally { this._token = ''; } }
  whoami() { return this._json('GET', '/_matrix/client/v3/account/whoami'); }

  sync({ since, timeoutMs = 25000, signal } = {}) {
    const q = `timeout=${timeoutMs}${since ? `&since=${enc(since)}` : ''}&filter=${enc(SYNC_FILTER)}`;
    return this._json('GET', `/_matrix/client/v3/sync?${q}`, undefined, { signal });
  }
  messages(roomId, from, limit = 30) {
    return this._json('GET', `/_matrix/client/v3/rooms/${enc(roomId)}/messages?dir=b&limit=${limit}&from=${enc(from)}&filter=${enc('{"lazy_load_members":true}')}`);
  }
  send(roomId, content, txnId, type = 'm.room.message') {
    return this._json('PUT', `/_matrix/client/v3/rooms/${enc(roomId)}/send/${enc(type)}/${enc(txnId)}`, content);
  }
  redact(roomId, eventId, txnId) {
    return this._json('PUT', `/_matrix/client/v3/rooms/${enc(roomId)}/redact/${enc(eventId)}/${enc(txnId)}`, {});
  }
  readReceipt(roomId, eventId) {
    return this._json('POST', `/_matrix/client/v3/rooms/${enc(roomId)}/receipt/m.read/${enc(eventId)}`, {});
  }

  /** Upload size cap in bytes (`m.upload.size`), v1.11 route first, legacy second; null when unknown. */
  async uploadLimit() {
    if (this._cfg !== null) return this._cfg;
    for (const p of ['/_matrix/client/v1/media/config', '/_matrix/media/v3/config']) {
      try { const j = await this._json('GET', p); this._cfg = Number(j['m.upload.size']) || 0; return this._cfg || null; } catch { /* try next */ }
    }
    this._cfg = 0; return null;
  }

  /** Authenticated download (v1.11); the legacy unauthenticated route only when the server does not know the new one. */
  async mediaBlob(mxc, { thumb } = {}) {
    const p = parseMxc(mxc);
    if (!p) throw new MatrixError(0, 'BAD_MXC');
    const tail = `${enc(p.server)}/${enc(p.id)}`;
    const q = thumb ? `?width=${thumb.w}&height=${thumb.h}&method=scale` : '';
    const kind = thumb ? 'thumbnail' : 'download';
    for (const path of [`/_matrix/client/v1/media/${kind}/${tail}${q}`, `/_matrix/media/v3/${kind}/${tail}${q}`]) {
      let r;
      try { r = await this._fetch(this.base + path, { headers: this._headers(false), credentials: 'omit', referrerPolicy: 'no-referrer' }); }
      catch { throw new MatrixError(0, 'NETWORK'); }
      if (r.ok) return r.blob();
      if (r.status !== 404 && r.status !== 400 && r.status !== 405) throw new MatrixError(r.status, '');   // only "route unknown" falls back
    }
    throw new MatrixError(404, 'M_NOT_FOUND');
  }

  /** POST /_matrix/media/v3/upload with progress (XHR: fetch has no upload progress). Resolves the mxc:// uri. */
  upload(blob, filename, contentType, { onProgress, signal } = {}) {
    return new Promise((resolve, reject) => {
      const x = this._xhr();
      x.open('POST', `${this.base}/_matrix/media/v3/upload?filename=${enc(filename)}`);
      x.setRequestHeader('Authorization', `Bearer ${this._token}`);
      x.setRequestHeader('Content-Type', contentType || 'application/octet-stream');
      if (x.upload && onProgress) x.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
      x.onerror = () => reject(new MatrixError(0, 'NETWORK'));
      x.onabort = () => reject(new MatrixError(0, 'ABORTED'));
      x.onload = () => {
        let j = {}; try { j = JSON.parse(x.responseText); } catch { j = {}; }
        if (x.status >= 200 && x.status < 300 && parseMxc(j.content_uri)) resolve(j.content_uri);
        else reject(new MatrixError(x.status, j.errcode));
      };
      if (signal) signal.addEventListener('abort', () => x.abort(), { once: true });
      x.send(blob);
    });
  }
}

/** Is this file allowed by the homeserver's cap? `limit` null/0 = unknown (the server then decides). */
export function checkUploadSize(size, limit) { return !(limit && size > limit); }
