// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), the transport: the contract's reads through brain-assist, or the demo data on a development host.
 *
 * No browser global is read at import time and the transport is injected, so the node tests drive it with a fake.
 * In the page `createClient()` is called with no arguments and picks `assist()` of the chat client (same-origin,
 * `/assist/v1/...`, the identity comes from the proxy: no token lives in the browser).
 *
 * DEMO: only on a development host (`localhost`, `127.0.0.1`, `[::1]`) AND when asked (`?finance-demo=1` or
 * `localStorage['eri.finance.demo'] === '1'`). On any other host the demo is never used, even if the flag is set:
 * a production page must not show invented money.
 */
import { viewPath, classifyError } from './contract.js';
import { demoGet, demoPut, demoPost, demoApproval, demoAct } from './demo.js';

const DEV_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);

/** May the demo data be served here? `env` = `{ hostname, search, storage }` (injected in tests; read from the page otherwise). */
export function demoAllowed(env) {
  const e = env || pageEnv();
  if (!e || !DEV_HOSTS.has(String(e.hostname || '').toLowerCase())) return false;
  const asked = /(?:^|[?&])finance-demo=1(?:&|$)/.test(String(e.search || ''));
  let stored = false;
  try { stored = !!e.storage && e.storage.getItem('eri.finance.demo') === '1'; } catch { stored = false; }
  return asked || stored;
}

function pageEnv() {
  if (typeof location === 'undefined') return null;
  let storage = null;
  try { storage = typeof localStorage !== 'undefined' ? localStorage : null; } catch { storage = null; }
  return { hostname: location.hostname, search: location.search, storage };
}

/**
 * `createClient({ transport, demo })`:
 *   transport(path, { signal }) → the JSON of `/v1/finance/view/…` (rejects with an Error that has `status` and `code`);
 *   demo → serve the demo data instead (decided by the caller with `demoAllowed()`).
 * `get(name, params, { signal })` → the response. Errors are passed through, with `.kind` = `classifyError(e)` added.
 */
export function createClient({ transport, demo = false } = {}) {
  let send = transport;
  async function get(name, params = {}, { signal } = {}) {
    try {
      if (demo) {
        if (signal && signal.aborted) throw Object.assign(new Error('aborted'), { name: 'AbortError' });
        return JSON.parse(JSON.stringify(demoGet(name, params)));
      }
      if (!send) {
        const m = await import('../chat/client.js');
        send = (path, opts) => m.assist(path, opts);
      }
      // `space: false`: finance is the person's own, never a work space's archive.
      return await send(viewPath(name, params), { signal, space: false });
    } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      if (e && typeof e === 'object' && !e.kind) e.kind = classifyError(e);
      throw e;
    }
  }
  /** The contract's one write (the household sharing switch): `put('household/consent', { include: true })` → the new `Household`. */
  async function put(name, body, { signal } = {}) {
    try {
      if (demo) return JSON.parse(JSON.stringify(demoPut(name, body)));
      if (!send) {
        const m = await import('../chat/client.js');
        send = (path, opts) => m.assist(path, opts);
      }
      return await send(viewPath(name), { method: 'PUT', body, signal, space: false });
    } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      if (e && typeof e === 'object' && !e.kind) e.kind = classifyError(e);
      throw e;
    }
  }
  async function sender() {
    if (!send) {
      const m = await import('../chat/client.js');
      send = (path, opts) => m.assist(path, opts);
    }
    return send;
  }
  /**
   * The writes of SPEC §919: `post('statement', file, { params: { account, filename } })` (a File goes as the raw body),
   * `post('accounts' | 'link/start' | 'link/complete', object)`. The answer is `{ status: 'approval_pending', approval_id }`:
   * nothing happened yet, the person approves on the phone (`approval(id)` tells when).
   */
  async function post(name, body, { params = {}, signal } = {}) {
    try {
      if (demo) return JSON.parse(JSON.stringify(demoPost(name, body, params)));
      return await (await sender())(viewPath(name, params), { method: 'POST', body, signal, space: false });
    } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      if (e && typeof e === 'object' && !e.kind) e.kind = classifyError(e);
      throw e;
    }
  }
  /** One approval request of the person (`status`, `summary`, `result`): what the page polls while the card waits on the phone. */
  async function approval(id, { signal } = {}) {
    if (!/^[0-9a-f]{32}$/.test(String(id))) throw new Error('finance: not an approval id');
    if (demo) return JSON.parse(JSON.stringify(demoApproval(id)));
    return (await sender())('/v1/app/approvals/' + id, { signal, space: false });
  }
  /** The household's shared-expense writes (SPEC §920): `act('POST', 'household/common', body)` → the new `HouseholdSplit`. Nothing moves money. */
  async function act(method, name, body, { signal } = {}) {
    try {
      if (demo) return JSON.parse(JSON.stringify(demoAct(method, name, body)));
      return await (await sender())(viewPath(name), { method, body, signal, space: false });
    } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      if (e && typeof e === 'object' && !e.kind) e.kind = classifyError(e);
      throw e;
    }
  }
  /**
   * Ask for the investment source switch: `portfolioSource({ source: 'native' | 'wrapper', override_reason? })`. The answer is
   * `{ status: 'approval_pending' }` (a card waits on the phone; nothing changed yet) or `{ status: 'no_change' }`.
   */
  async function portfolioSource(body, { signal } = {}) {
    try {
      if (demo) return { status: 'approval_pending', approval_id: '0'.repeat(32), override: false };
      return await (await sender())('/v1/finance/portfolio/source', { method: 'POST', body, signal, space: false });
    } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      if (e && typeof e === 'object' && !e.kind) e.kind = classifyError(e);
      throw e;
    }
  }
  return { get, put, post, act, approval, portfolioSource, demo };
}
