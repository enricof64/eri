// SPDX-License-Identifier: MPL-2.0
/**
 * Sharing with people in ERI Files, pure part: no DOM, no fetch, so `node --test` covers it.
 * Routes (the Files server's, behind `/files-api/`): `GET /v1/files/shared`, `/v1/files/invitations`, `/v1/files/devices`, and the
 * members routes of a space or of one item. The server decides who may do what; this file only shapes what comes back and what is sent.
 * Reference for the wire shapes: docs/dev/eri-files-folder-sharing.md and the handlers in rust/bins/eri-files-server/src/share.rs.
 */
import { BASE } from './model.js';

export const SHARED_URL = `${BASE}/shared`;
export const OFFERS_URL = `${BASE}/invitations`;
export const DEVICES_URL = `${BASE}/devices`;
export const MAX_DEVICE_NAME = 80;

const str = v => (typeof v === 'string' ? v : '');
const list = v => (Array.isArray(v) ? v : []);

/** The roles a person can be given on a target: a space takes read or write, a folder also admin, a single file read or write. */
export function rolesFor(kind) {
  return kind === 'folder' ? ['read', 'write', 'admin'] : ['read', 'write'];
}

/** A person (or group) name as the server accepts it: lower-case letters, digits and `- _ . : +`, up to 128, never `all`. */
export function cleanMember(raw) {
  const s = String(raw ?? '').trim().toLowerCase();
  return s && s.length <= 128 && s !== 'all' && /^[a-z0-9._:+-]+$/.test(s) ? s : null;
}

/** The address of the members of a target: the space (`item` empty) or one item of it. */
export function membersUrl(space, item) {
  const s = encodeURIComponent(space);
  return item ? `${BASE}/${s}/items/${encodeURIComponent(item)}/members` : `${BASE}/${s}/members`;
}
export const memberUrl = (space, item, member) => `${membersUrl(space, item)}/${encodeURIComponent(member)}`;
export const offerCreateUrl = space => `${BASE}/${encodeURIComponent(space)}/invitations`;
export const offerUrl = (id, action = '') => `${OFFERS_URL}/${encodeURIComponent(String(id))}${action ? `/${action}` : ''}`;
export const deviceUrl = id => `${DEVICES_URL}/${encodeURIComponent(String(id))}`;

/** The body of an offer: a space (no item) or one item. */
export function offerBody(member, role, item) {
  const b = { member, role };
  if (item) b.item = item;
  return b;
}

/** What a person typed in the "share with" form, checked before anything is sent: `{ member, role }` or `{ error }`. */
export function checkShare(rawMember, role, kind, ownScope = '') {
  const member = cleanMember(rawMember);
  if (!member) return { error: 'person' };
  if (member === String(ownScope || '').toLowerCase()) return { error: 'self' };
  if (!rolesFor(kind).includes(role)) return { error: 'role' };
  return { member, role };
}

/** `GET /v1/files/shared`, defensively: what others gave me and what I gave. */
export function readShared(body) {
  const withMe = list(body?.with_me).map(x => ({
    kind: str(x?.kind) || 'folder', space: str(x?.space), item: str(x?.item), name: str(x?.name) || str(x?.space),
    role: str(x?.role), owner: str(x?.owner),
  })).filter(x => x.space);
  const byMe = list(body?.by_me).map(x => ({
    kind: str(x?.kind) || 'folder', space: str(x?.space), item: str(x?.item), name: str(x?.name) || str(x?.space),
    members: list(x?.members).map(m => ({ member: str(m?.member), role: str(m?.role) })).filter(m => m.member),
  })).filter(x => x.space);
  return { withMe, byMe };
}

/** `GET /v1/files/invitations`: my inbox (pending only) and what I offered. */
export function readOffers(body, now = Math.floor(Date.now() / 1000)) {
  const one = x => ({
    id: Number(x?.id), kind: str(x?.kind) || 'folder', space: str(x?.space), item: str(x?.item), name: str(x?.name) || str(x?.space),
    role: str(x?.role), status: str(x?.status) || 'pending', from: str(x?.from), member: str(x?.member),
    created: Number(x?.created) || 0, expires: Number(x?.expires) || 0,
  });
  const ok = x => Number.isInteger(x.id) && x.id > 0;
  const received = list(body?.received).map(one).filter(ok).filter(x => x.status === 'pending' && (!x.expires || x.expires > now));
  const sent = list(body?.sent).map(one).filter(ok);
  return { received, sent };
}

/** An offer a person may still withdraw: sent by them and not answered. */
export const canWithdraw = o => o?.status === 'pending';

/** `GET .../members` of a space or an item: direct rows and the inherited ones (an item only). */
export function readMembers(body) {
  const row = m => ({ member: str(m?.member), role: str(m?.role), by: str(m?.granted_by) });
  const direct = list(body?.members).map(row).filter(m => m.member);
  const inherited = list(body?.inherited).map(m => ({
    member: str(m?.member), role: str(m?.role),
    from: m?.from && typeof m.from === 'object' ? str(m.from.name) : str(m?.from) === 'space' ? '' : str(m?.from),
    fromSpace: m?.from === 'space',
  })).filter(m => m.member);
  return { owner: str(body?.owner), direct, inherited };
}

/** `GET /v1/files/devices`. `expires` and `created` are Unix seconds; a revoked device never counts as active. */
export function readDevices(body, now = Math.floor(Date.now() / 1000)) {
  return list(body?.devices).map(d => {
    const expires = Number(d?.expires) || 0;
    const revoked = d?.revoked === true || (Number(d?.revoked) || 0) > 0;
    return {
      id: Number(d?.id), name: str(d?.name), scope: str(d?.scope), owner: str(d?.owner), readonly: d?.readonly === true,
      created: Number(d?.created) || 0, lastUsed: Number(d?.last_used) || 0, expires, revoked,
      state: revoked ? 'revoked' : expires && expires <= now ? 'expired' : 'active',
    };
  }).filter(d => Number.isInteger(d.id) && d.id > 0);
}

/** The scopes a person may mint a device for: the scopes of the spaces they own, first one wins. */
export function deviceScopes(spaces) {
  const out = [];
  for (const s of list(spaces)) if (s?.manage === true && str(s.scope) && !out.includes(s.scope)) out.push(s.scope);
  return out;
}

/** The body of `POST /v1/files/devices`. */
export function deviceBody(name, scope, readonly) {
  return { name: String(name).trim(), scope, readonly: readonly === true };
}

/** A device name the server accepts (non-empty, at most 80 characters, no control characters). */
export function deviceNameOk(name) {
  const n = String(name ?? '').trim();
  return n.length > 0 && [...n].length <= MAX_DEVICE_NAME && !/[\u0000-\u001f\u007f]/.test(n);
}

/**
 * The text key of a failed call. `status` 0 is "no answer". 404 on the folder routes means folder sharing is off or the item is gone;
 * 403 means the person may not change access there (or, for a device, that the session needs a step-up).
 */
export function errorKey(status, code) {
  if (!status) return 'tab.files.sh_err_network';
  if (code === 'already_offered') return 'tab.files.sh_err_already';
  if (status === 401) return 'tab.files.denied';
  if (status === 403) return 'tab.files.sh_err_forbidden';
  if (status === 404) return 'tab.files.sh_err_not_found';
  if (status === 400) return 'tab.files.sh_err_bad';
  if (status === 408 || status === 502 || status === 503 || status === 504) return 'tab.files.sh_err_network';
  return 'tab.files.sh_err_unknown';
}

/** What `open` means for a shared entry: the space (no folder) or a folder of it, as the browser's starting place. */
export function openTarget(entry) {
  return { space: entry.space, start: entry.item ? { id: entry.item, name: entry.name } : null };
}

/** A shared entry that is one file (a grant on a single file): it has no folder to open in Browse, only its content. */
export const isFile = entry => entry?.kind === 'file';

/** Where the content of a shared single file is read: the same-origin, authenticated content route. */
export const contentHref = entry => `${BASE}/${encodeURIComponent(entry.space)}/items/${encodeURIComponent(entry.item)}/content`;
