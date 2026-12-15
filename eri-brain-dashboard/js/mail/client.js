// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (SPEC §941), the transport: the read routes of brain-assist under `/v1/mail/…`, as the person.
 *
 * No browser global is read at import time and the transport is injected, so the node tests drive it with a fake. In the
 * page `createClient()` is called with no arguments and uses `assist()` of the chat client (same-origin, the identity
 * comes from the proxy: no token lives in the browser). Slice 1 is READ ONLY: there is no write call in this file.
 * Every call is `space: false`: mail is the person's own, never a work space's archive.
 */
const enc = encodeURIComponent;
const PREFIX = '/v1/mail';

function qs(params = {}) {
  const p = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '' && v !== false);
  return p.length ? '?' + p.map(([k, v]) => `${enc(k)}=${enc(v === true ? 'true' : v)}`).join('&') : '';
}

/** The URL of an attachment's preview or download (same-origin; the browser sends the session cookie). */
export function attachmentUrl(mailbox, mid, aid, kind, { confirm = false, base = '/assist' } = {}) {
  const k = kind === 'preview' ? 'preview' : 'download';
  return `${base}${PREFIX}/mailboxes/${enc(mailbox)}/messages/${enc(mid)}/attachments/${enc(aid)}/${k}${qs({ confirm })}`;
}

/** The formatted view of a message, as the document an `<iframe sandbox="" src>` loads (never `srcdoc`). */
export function htmlUrl(mailbox, mid, { base = '/assist' } = {}) {
  return `${base}${PREFIX}/mailboxes/${enc(mailbox)}/messages/${enc(mid)}/html`;
}

export function createClient({ transport } = {}) {
  let send = transport;
  async function call(path, opts = {}) {
    if (!send) {
      const m = await import('../chat/client.js');
      send = (p, o) => m.assist(p, o);
    }
    return send(PREFIX + path, { space: false, ...opts });
  }
  const box = id => `/mailboxes/${enc(id)}`;
  return {
    mailboxes: opts => call('/mailboxes', opts),
    folders: (id, opts) => call(`${box(id)}/folders`, opts),
    messages: (id, params, opts) => call(`${box(id)}/messages${qs(params)}`, opts),
    thread: (id, tid, open = [], opts) => call(`${box(id)}/threads/${enc(tid)}${qs({ open: open.join(',') })}`, opts),
    /** `quotes: true` keeps the quoted chain the cleaner folds by default («show quoted text»). */
    message: (id, mid, params, opts) => call(`${box(id)}/messages/${enc(mid)}${qs(params)}`, opts),
    source: (id, mid, opts) => call(`${box(id)}/messages/${enc(mid)}/source`, opts),
    sync: (id, opts) => call(`${box(id)}/sync`, { method: 'POST', body: { force: true }, ...opts }),
    changes: (id, cursor, opts) => call(`${box(id)}/changes${qs({ cursor })}`, opts),
    usage: (id, opts) => call(`${box(id)}/usage`, opts),
    providers: opts => call('/providers', opts),
    discover: (address, opts) => call('/discover', { method: 'POST', body: { address }, ...opts }),
  };
}
